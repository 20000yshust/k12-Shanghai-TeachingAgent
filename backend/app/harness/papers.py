# 作者: Niles Yang，商用必究
"""试卷：导入 → 录入员读卷 → 备题 → 家长左右对照确认 → 入库 → 诊断。

流程可续跑：每读出一页、备好一道题都落库；停下来等人确认时卷子标成"等确认"。
卷面上的文字可以信（实验二），但有三样要人来看：题目框的位置、老师的记号和得分、录入员看不清的地方。
作答是学生私有的，只在这个学生的卷子里；题目本身（家长核过的）可以进公共题库。
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.agents.roles import (
    diagnosis_request,
    paper_insight_request,
    paper_locating_request,
    paper_reading_request,
    rubric_request,
    solving_request,
    tagging_request,
    text_grading_request,
)
from app.agents.schemas import (
    Diagnosis,
    DiagnosisFinding,
    PaperBox,
    PaperPage,
    SessionSummary,
)
from app.db.models import (
    Artifact,
    ArtifactKind,
    Confirmation,
    ConfirmationKind,
    ConfirmationStatus,
    DiagnosisKind,
    Paper,
    PaperItem,
    PaperStatus,
    PipelineRun,
    Question,
    Report,
    ReportKind,
    RunStatus,
    StepStatus,
    Student,
    WorksheetItem,
)
from app.db.models import Diagnosis as DiagnosisRow
from app.grades import grade_label
from app.harness import bank, crops, memory, mistakes, qtypes, student_model
from app.harness import progress as progress_book
from app.harness.guards import (
    UNCLEAR_MARK,
    check_diagnosis,
    check_grading,
    check_rubric,
    check_summary,
    check_tagging,
    choice_verdict,
    grading_fallback,
    paper_reading_fallback,
    rubric_fallback,
    tagging_fallback,
    teacher_mark,
    valid_box,
    verification_fallback,
)
from app.harness.invoke import Fallback, Runtime, invoke
from app.harness.store import (
    add_artifact,
    fail_run,
    finish_step,
    open_confirmation,
    resolve_confirmation,
    set_run_status,
    step_outputs,
)
from app.harness.text import answers_agree
from app.kb import store as kb
from app.llm.images import grid_image_part, image_part, load_page
from app.llm.types import ContentPart
from app.llm.usage import utcnow
from app.packs import load_subject_pack
from app.uploads import save as save_upload

log = logging.getLogger(__name__)

INTAKE_STEPS = ("read", "prepare", "confirm", "store", "diagnose", "insight")
# 自己出的练习卷做完、一键回填：按采分点批主观题、入库、写报告。不用读卷面、不用核对。
FILL_STEPS = ("grade", "store", "diagnose", "insight")
# 回填时没说满分的：主观题按这个算，别的按 5 分。
SUBJECTIVE_FULL = 10
OBJECTIVE_FULL = 5
# 一份卷子同时备几道题。验题员每道题要想一会儿，并发着来整份卷子才不用等太久。
PREPARE_CONCURRENCY = 6
# 家长一次最多传几页。
MAX_PAGES = 16

READ_FAILED = "没能读出这份卷子"
REJECTED_NOTE = "读得不对，没有入库"
UNCHECKED = "老师批改过的题要对一下对错，还有 {count} 道没核对"
NEED_ITEMS = "至少留一道题"
# 卷子上没有作答（比如一份空白的电子版卷子）：只记题目，不记错题，也不写报告。
BLANK_NOTE = (
    "这份卷子上没有作答，只把题目记了下来（{shared} 道进了题库）：没有记错题，也没有写报告。"
)
UNREAD_NOTE = "第 {numbers} 题的笔迹没读出来，按没做算了。"
BAD_ITEM = "第 {number} 题有地方填得不对"

MARK_WORDS = {
    "correct": "做对",
    "wrong": "做错",
    "partial": "部分做对",
    "blank": "没做",
    "none": "没能判断",
}
STATUS_WORDS = {"mastered": "稳", "shaky": "不稳", "missing": "不会"}
KIND_NAMES = {"choice": "选择题", "fill": "填空题", "solve": "解答题"}
# 卷面上的题记进学生模型时的得分：部分对的记一半。
SCORES = {"correct": 1.0, "partial": 0.5, "wrong": 0.0, "blank": 0.0}
LETTERS = "ABCDEFGH"
# 学生写的一整行不超过这么长时，直接拿它和参考答案比。
SHORT_ANSWER = 120
# 稿子里每道题都有的字段。备题时哪一步没成，那一步的字段就不在题里，看稿子前补齐。
DRAFT_DEFAULTS = {
    "stem": "",
    "options": [],
    "kind": "solve",
    "figure_note": "",
    "student_answer": "",
    "teacher_mark": "",
    "score_full": None,
    "score_got": None,
    "unclear": [],
    "kp_ids": [],
    "solution_steps": [],
    "final_answer": "",
    "key_idea": "",
    "tier": student_model.START_TIER,
    "solution_deferred": False,
}

PageImages = Callable[[int], crops.Page]
# 参考解答的几个字段；解不出来时是 solution_missing 这一句原因。
SOLUTION_FIELDS = ("solution_steps", "final_answer", "key_idea", "verification", "solution_missing")
# 家长在确认卡上能改的、解一道题要用到的。
EDITABLE = ("stem", "options", "figure_note", "boxes")


# ---------- 读写 ----------


def create_paper(
    db: Session,
    *,
    student_id: int,
    subject: str,
    artifact_ids: list[int],
    title: str = "",
    exam_date: str = "",
) -> Paper:
    student = db.get(Student, student_id)
    paper = Paper(
        student_id=student_id,
        subject=subject,
        title=title.strip(),
        exam_date=exam_date,
        grade=student.grade if student else 0,
        pages=list(artifact_ids),
        status=PaperStatus.IMPORTING,
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)
    return paper


def get_paper(db: Session, paper_id: int, *, student_id: int | None = None) -> Paper | None:
    """取一份卷子。给了 student_id 就只认这个学生的。"""
    paper = db.get(Paper, paper_id)
    if paper is None or (student_id is not None and paper.student_id != student_id):
        return None
    return paper


def papers_of(db: Session, student_id: int) -> list[Paper]:
    return list(
        db.scalars(
            select(Paper).where(Paper.student_id == student_id).order_by(Paper.id.desc())
        ).all()
    )


def pages_of(db: Session, paper: Paper) -> list[Artifact]:
    """卷子的每一页照片，按页序。不是这个学生的照片等于不存在。"""
    rows = db.scalars(
        select(Artifact).where(
            Artifact.student_id == paper.student_id, Artifact.id.in_(paper.pages)
        )
    ).all()
    by_id = {row.id: row for row in rows}
    return [by_id[number] for number in paper.pages if number in by_id]


def items_of_paper(db: Session, paper: Paper) -> list[PaperItem]:
    return list(
        db.scalars(
            select(PaperItem).where(PaperItem.paper_id == paper.id).order_by(PaperItem.position)
        ).all()
    )


def latest_run(db: Session, paper: Paper) -> PipelineRun | None:
    return db.scalars(
        select(PipelineRun)
        .where(PipelineRun.paper_id == paper.id)
        .order_by(PipelineRun.id.desc())
        .limit(1)
    ).first()


def pending_confirmation(db: Session, paper: Paper) -> Confirmation | None:
    return db.scalars(
        select(Confirmation)
        .where(Confirmation.paper_id == paper.id, Confirmation.status == ConfirmationStatus.PENDING)
        .order_by(Confirmation.id.desc())
        .limit(1)
    ).first()


def report_of(db: Session, paper: Paper) -> Report | None:
    return db.scalars(
        select(Report).where(Report.source_id == paper.id).order_by(Report.id.desc()).limit(1)
    ).first()


# ---------- 流水线 ----------


async def intake_paper(runtime: Runtime, db: Session, paper: Paper, run: PipelineRun) -> None:
    """录入一份卷子。每一步做完记一笔，续跑时从没做完的那一步接着来。"""
    done = step_outputs(db, run)
    student = db.get(Student, paper.student_id)
    pack = load_subject_pack(paper.subject)
    if "read" not in done:
        await _read(runtime, db, paper, run, pack)
        if paper.status == PaperStatus.FAILED:
            return
        done = step_outputs(db, run)
    if "prepare" not in done:
        await _prepare(runtime, db, paper, run, student, pack)
    if "confirm" not in done:
        _wait(db, paper, run)
        return
    stored = done.get("store")
    if stored is None:
        stored = await solve_changed(runtime, db, paper, run, done["confirm"], pack)
        stored = store_paper(db, paper, stored, data_dir=Path(runtime.data_dir))
        finish_step(db, run, "store", stored)
        if paper.status == PaperStatus.FAILED:
            return
    if "diagnose" not in done:
        if stored.get("blank"):
            finish_step(db, run, "diagnose", {"skipped": True}, status=StepStatus.SKIPPED)
        else:
            finish_step(db, run, "diagnose", await _diagnose(runtime, db, paper, student, pack))
    if "insight" not in done:
        finish_step(db, run, "insight", await _insight(runtime, db, paper, pack, stored))


def _keep(db: Session, run: PipelineRun, **fields: object) -> None:
    """把中间结果记在这条流水线上。context 是整列一起存的，要整个换掉才算改过。"""
    run.context = {**run.context, **fields}
    db.commit()


def _progress(db: Session, run: PipelineRun, stage: str, done: int, total: int) -> None:
    _keep(db, run, progress={"stage": stage, "done": done, "total": total})


async def _read(runtime: Runtime, db: Session, paper: Paper, run: PipelineRun, pack) -> None:
    """录入员一页一页读卷子。读完一页记一页，中途中断再来时不用重读。"""
    pages = pages_of(db, paper)
    readings: dict = {str(key): value for key, value in (run.context.get("pages") or {}).items()}
    _progress(db, run, "read", len(readings), len(pages))
    pending = [
        (number, artifact)
        for number, artifact in enumerate(pages, 1)
        if str(number) not in readings
    ]
    results = await asyncio.gather(
        *(_read_page(runtime, paper, number, artifact, pack) for number, artifact in pending),
        return_exceptions=True,
    )
    for (number, _), result in zip(pending, results, strict=True):
        readings[str(number)] = result if isinstance(result, dict) else {"failed": True}
        _keep(db, run, pages=readings)
    _progress(db, run, "read", len(pages), len(pages))
    title, items, notes = assemble(readings)
    if not paper.title and title:
        paper.title = title
    _keep(db, run, items=items, notes=notes)
    if not any(item["stem"] or item["student_answer"] for item in items):
        finish_step(db, run, "read", {"items": 0, "pages": len(pages)}, status=StepStatus.FAILED)
        fail_run(db, run, READ_FAILED)
        paper.status = PaperStatus.FAILED
        paper.note = READ_FAILED
        db.commit()
        return
    failed = [
        int(number)
        for number, page in readings.items()
        if page.get("failed") or page.get("read_failed")
    ]
    finish_step(db, run, "read", {"items": len(items), "pages": len(pages), "failed_pages": failed})


async def _read_page(runtime: Runtime, paper: Paper, number: int, artifact: Artifact, pack) -> dict:
    """录入员读一页。发出去的图上画了方格和刻度，模型照着刻度估每道题的位置。"""
    outcome = await invoke(
        runtime.provider,
        paper_reading_request(
            pack,
            page_number=number,
            image=grid_image_part(Path(runtime.data_dir) / artifact.path),
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=paper_reading_fallback(),
        sleep=runtime.sleep,
    )
    page: PaperPage = outcome.finalise()
    return {
        "title": page.title.strip(),
        "unclear": list(page.unclear),
        "questions": [question.model_dump() for question in page.questions],
        "read_failed": outcome.used_fallback,
    }


def assemble(readings: dict[str, dict]) -> tuple[str, list[dict], list[str]]:
    """把各页读出的题排成一份：按页序，页内按先后。跨页的题并回上一页那道。

    这里的每道题只是一个读数：知识点、参考解答、对错都还没定，备题时再补。
    """
    items: list[dict] = []
    title, notes = "", []
    for number in sorted(readings, key=int):
        page = readings[number]
        if page.get("failed") or page.get("read_failed"):
            notes.append(f"第 {number} 页没能读出来")
        notes.extend(f"第 {number} 页：{note}" for note in page.get("unclear") or [])
        if not title:
            title = str(page.get("title") or "").strip()
        for index, question in enumerate(page.get("questions") or []):
            entry = _entry(int(number), index, question)
            earlier = None
            if question.get("continued") and entry["number"]:
                earlier = next(
                    (item for item in reversed(items) if item["number"] == entry["number"]), None
                )
            if earlier is None:
                items.append(entry)
                continue
            earlier["student_answer"] = "\n".join(
                part for part in (earlier["student_answer"], entry["student_answer"]) if part
            )
            earlier["boxes"].extend(entry["boxes"])
    return title, items, notes


def _entry(page: int, index: int, question: dict) -> dict:
    box = question.get("box")
    stem = str(question.get("stem") or "").strip()
    options = [
        str(option).strip() for option in question.get("options") or [] if str(option).strip()
    ]
    kind = question.get("kind") if question.get("kind") in KIND_NAMES else "solve"
    if not options and "____" in stem:
        # 没有选项、题干里留了横线，就是填空题。录入员会把这类题报成选择题。
        kind = "fill"
    return {
        "key": f"{page}-{index}",
        "page": page,
        "boxes": [[page, list(box)]] if valid_box(box) else [],
        "number": str(question.get("number") or "").strip()[:20],
        "stem": stem,
        "options": options,
        "kind": kind,
        "figure_note": str(question.get("figure_note") or "").strip(),
        "student_answer": str(question.get("student_answer") or "").strip(),
        "teacher_mark": str(question.get("teacher_mark") or "").strip()[:80],
        "score_full": _number(question.get("score_full")),
        "score_got": _number(question.get("score_got")),
        "unclear": [str(note) for note in question.get("unclear") or []],
    }


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


async def _prepare(
    runtime: Runtime, db: Session, paper: Paper, run: PipelineRun, student: Student, pack
) -> None:
    """给每道读出来的题挂知识点、解出参考解答、定对错，并把题目框改准。备好一道记一道。"""
    items = [dict(item) for item in run.context.get("items") or []]
    catalogue = kb.catalogue_upto(db, paper.grade or student.grade, subject=paper.subject)
    label = grade_label(paper.grade or student.grade)
    page_image = _page_images(runtime, db, paper)
    ready = [index for index, item in enumerate(items) if item.get("prepared")]
    _progress(db, run, "prepare", len(ready), len(items))
    todo = [index for index, item in enumerate(items) if not item.get("prepared")]
    gate = asyncio.Semaphore(PREPARE_CONCURRENCY)

    async def one(index: int) -> None:
        async with gate:
            item = items[index]
            try:
                item = await _prepare_item(runtime, paper, item, pack, catalogue, label, page_image)
            except Exception as error:  # noqa: BLE001  单道题出错不拖累整份卷子
                log.warning(
                    "卷子 %s 的一道题备题出错（题号 %s）",
                    paper.id,
                    item.get("number") or "?",
                    exc_info=True,
                )
                item = {**item, "prepare_failed": type(error).__name__}
            items[index] = {**item, "prepared": True}
            finished = sum(1 for entry in items if entry.get("prepared"))
            _keep(
                db,
                run,
                items=list(items),
                progress={"stage": "prepare", "done": finished, "total": len(items)},
            )

    await asyncio.gather(*(one(index) for index in todo))
    finish_step(db, run, "prepare", {"items": len(items)})


async def _prepare_item(
    runtime: Runtime,
    paper: Paper,
    item: dict,
    pack,
    catalogue: list[tuple[str, str]],
    label: str,
    page_image: PageImages,
) -> dict:
    """备一道题：先把题目框改准，再让标注员挂知识点、验题员解出来，最后定对错。"""
    item = dict(item)
    text = question_text(item)
    item["kp_ids"], item["tier"] = [], student_model.START_TIER
    if item["boxes"] and item["stem"]:
        await _locate(runtime, paper, item, page_image, pack)
    if text:
        tagged = await invoke(
            runtime.provider,
            tagging_request(pack, question_text=text, knowledge_points=catalogue),
            student_id=paper.student_id,
            log=runtime.log,
            fallback=tagging_fallback(student_model.START_TIER),
            sleep=runtime.sleep,
        )
        tag, changes = check_tagging(tagged.value, {kp_id for kp_id, _ in catalogue})
        tag = tagged.finalise(tag, changes)
        item.update(
            kp_ids=list(tag.kp_ids), tier=tag.difficulty_tier, question_type=tag.question_type
        )
        if teacher_says_correct(item):
            # 老师判对的题用不到参考解答：讲评只讲没拿到分的，也不进错题本。先不解：这一步占录卷
            # 开销的四成。家长核对时改成了没做对，入库前补解（见 solve_changed）；以后想看解答，
            # 卷子页上点“解出来”（见 solve_item）。
            item["solution_deferred"] = True
        else:
            await _solve(runtime, paper, item, pack, label, page_image)
    else:
        item["solution_missing"] = "题干没读出来，没有参考解答"
    await _judge(runtime, paper, item, pack)
    return item


def teacher_says_correct(item: dict) -> bool:
    """老师批改过，而且判的是全对。"""
    marked = bool(item["teacher_mark"]) or item["score_got"] is not None
    return marked and (
        teacher_mark(
            item["teacher_mark"], score_full=item["score_full"], score_got=item["score_got"]
        )
        == "correct"
    )


async def _solve(
    runtime: Runtime, paper: Paper, item: dict, pack, label: str, page_image: PageImages
) -> None:
    """让验题员解出这道题：参考解答记在 item 上，解不出来写明原因。

    卷子上的题不问能不能进题库，只问怎么解；把这道题在卷面上的样子（连同配图）一起给它。
    """
    picture = question_image(item, page_image)
    solved = await invoke(
        runtime.provider,
        solving_request(
            pack,
            stem=question_text(item),
            grade_label=label,
            figure_note=item["figure_note"],
            images=[picture] if picture is not None else None,
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=verification_fallback(),
        # 压轴题一次要想一分多钟。重试一次就够，别让整份卷子卡在一道题上。
        retries=1,
        sleep=runtime.sleep,
    )
    solution = solved.finalise()
    if solution.verdict == "pass" and solution.solution_steps:
        item.update(
            solution_steps=list(solution.solution_steps),
            final_answer=solution.final_answer or solution.solution_steps[-1],
            key_idea=solution.key_idea,
            verification=solution.model_dump(),
        )
    else:
        item["solution_missing"] = "；".join(solution.reasons) or "验题员没能解出这道题"


def _page_images(runtime: Runtime, db: Session, paper: Paper) -> PageImages:
    """按页号取这一页的图，裁题目、看配图用。同一页只载入一次。"""
    pages = pages_of(db, paper)
    images: dict[int, crops.Page] = {}

    def page_image(number: int) -> crops.Page:
        if number not in images:
            artifact = pages[number - 1]
            images[number] = crops.Page(load_page(Path(runtime.data_dir) / artifact.path))
        return images[number]

    return page_image


async def solve_changed(
    runtime: Runtime, db: Session, paper: Paper, run: PipelineRun, stored: dict, pack
) -> dict:
    """家长核对时，把“老师判对、先没解”的题改成了没做对：参考解答这时候用得上了（讲评、错题本、
    题库），入库前把这几道补解了。解出来的写回家长交回来的那几道题上。"""
    items = stored.get("items")
    if stored.get("status") == "rejected" or not isinstance(items, list):
        return stored
    deferred = {
        str(item.get("key")): item
        for item in run.context.get("items") or []
        if item.get("solution_deferred")
    }
    todo = [
        (entry, deferred[str(entry.get("key"))])
        for entry in items
        if isinstance(entry, dict)
        and str(entry.get("key")) in deferred
        and str(entry.get("mark") or "none") != "correct"
    ]
    if not todo:
        return stored
    student = db.get(Student, paper.student_id)
    label = grade_label(paper.grade or student.grade)
    page_image = _page_images(runtime, db, paper)
    gate = asyncio.Semaphore(PREPARE_CONCURRENCY)

    async def one(entry: dict, original: dict) -> None:
        async with gate:
            # 题干、配图这些以家长核对以后交回来的为准。
            view = {**original, **{name: entry[name] for name in EDITABLE if name in entry}}
            try:
                await _solve(runtime, paper, view, pack, label, page_image)
            except Exception:  # noqa: BLE001  解不出来就不带参考解答入库，和验题员没解出来一样
                log.warning(
                    "卷子 %s 的一道题补解出错（题号 %s）",
                    paper.id,
                    entry.get("number"),
                    exc_info=True,
                )
                view["solution_missing"] = "验题员没能解出这道题"
            for name in SOLUTION_FIELDS:
                if name in view:
                    entry[name] = view[name]
                else:
                    entry.pop(name, None)

    await asyncio.gather(*(one(entry, original) for entry, original in todo))
    return stored


async def solve_item(
    runtime: Runtime, db: Session, paper: Paper, item: PaperItem, pack
) -> PaperItem:
    """入库以后补解一道题的参考解答（老师判对、录卷时先没解的）。解出来的记在这道题上，也放进题库。

    解不出来抛 ValueError，话是给家长看的。
    """
    if item.solution_steps:
        return item
    student = db.get(Student, paper.student_id)
    view = {
        "stem": item.stem,
        "options": list(item.options),
        "figure_note": item.figure_note,
        "boxes": [[item.page, list(item.box)]] if item.box else [],
    }
    await _solve(
        runtime,
        paper,
        view,
        pack,
        grade_label(paper.grade or student.grade),
        _page_images(runtime, db, paper),
    )
    if not view.get("solution_steps"):
        raise ValueError(view.get("solution_missing") or "验题员没能解出这道题")
    item.solution_steps = view["solution_steps"]
    item.final_answer = view["final_answer"]
    item.key_idea = view["key_idea"]
    known = {
        kp_id
        for kp_id, _ in kb.catalogue_upto(db, paper.grade or student.grade, subject=paper.subject)
    }
    entry = {
        "number": item.number,
        "stem": item.stem,
        "kind": item.kind,
        "kp_ids": [kp_id for kp_id in item.kp_ids if kp_id in known],
        "tier": item.tier,
        "question_type": "",
        "solution_steps": item.solution_steps,
        "final_answer": item.final_answer,
        "key_idea": item.key_idea,
        "verification": view.get("verification"),
    }
    if entry["stem"] and entry["kp_ids"]:
        item.question_id, _ = _bank_question(db, paper, student, entry, question_text(view))
    db.commit()
    return item


def question_image(item: dict, page_image: PageImages) -> ContentPart | None:
    """这道题在卷面上的样子（连同配图），给验题员看。裁不出来就不给。"""
    pieces = []
    for page_number, box in item.get("boxes") or []:
        piece = page_image(page_number).crop(box)
        if piece is not None:
            pieces.append(piece)
    return image_part(crops.jpeg_bytes(crops.stack(pieces))) if pieces else None


async def locate_box(
    runtime: Runtime,
    *,
    student_id: int,
    number: str,
    head: str,
    box: list[int],
    page_image: crops.Page,
    pack,
) -> tuple[list[int], bool]:
    """把整页估的一道题的上下沿改准：把那一带放大，让录入员照着刻度重新读。

    整页估的上下沿偏出一整道题的有 15%；放大后重新读降到 3%（实验二的补测）。
    左右沿不用它给的，裁图时按整栏宽裁。只信落在放大图范围内的读数。
    返回（框, 有没有改准）。没改准时框就是传进来的那个。
    """
    data, top, bottom = page_image.strip(box)
    outcome = await invoke(
        runtime.provider,
        paper_locating_request(
            pack, number=number, head=head, top=top, bottom=bottom, image=image_part(data)
        ),
        student_id=student_id,
        log=runtime.log,
        fallback=Fallback(
            PaperBox(top=box[1], bottom=box[3]), "录入员没能细定位，沿用整页估的位置"
        ),
        sleep=runtime.sleep,
    )
    located = outcome.finalise()
    if (
        located.found != "yes"
        or not 0 <= located.top < located.bottom <= 1000
        or not top <= located.top <= bottom
        or not top <= located.bottom <= bottom
        or outcome.used_fallback
    ):
        return list(box), False
    return [box[0], located.top, box[2], located.bottom], True


async def _locate(runtime: Runtime, paper: Paper, item: dict, page_image: PageImages, pack) -> None:
    """备题前把这道题的题目框改准，见 locate_box。"""
    page_number, box = item["boxes"][0]
    refined, located = await locate_box(
        runtime,
        student_id=paper.student_id,
        number=item["number"],
        head=" ".join(item["stem"].split())[:70],
        box=box,
        page_image=page_image(page_number),
        pack=pack,
    )
    if located:
        item["boxes"][0] = [page_number, refined]
        item["located"] = True


async def _judge(runtime: Runtime, paper: Paper, item: dict, pack) -> None:
    """这道题的对错。

    老师批改过的以卷面为准，等人核对（记号读不准）。没有老师记号的：选择题的字母、一行就写完的答案
    由代码直接比；答案不唯一的题（作文、阅读、简答）按采分点批；其余交给批改员按文字判。
    判不了的标成"没能判断"，不猜。
    """
    answer = item["student_answer"]
    final = item.get("final_answer", "")
    # 老师留了记号或写了得分才算老师批过。题号旁边印着的满分（"16.（15 分）"）不算。
    if item["teacher_mark"] or item["score_got"] is not None:
        item["mark"] = teacher_mark(
            item["teacher_mark"], score_full=item["score_full"], score_got=item["score_got"]
        )
        item["mark_source"] = "teacher"
        # 老师扣了分的：答案不唯一的题再按采分点说一遍分丢在哪、先改哪一处。分照老师给的记。
        if item["mark"] != "correct" and open_ended(item, paper):
            await _rubric(runtime, paper, item, pack)
        return
    if not answer:
        item["mark"], item["mark_source"] = "blank", "code"
        return
    if item["kind"] == "choice" and final and (verdict := choice_verdict(answer, final)):
        item["mark"], item["mark_source"] = verdict, "code"
        return
    if (
        final
        and "\n" not in answer
        and len(answer) <= SHORT_ANSWER
        and answers_agree(answer, final)
    ):
        item["mark"], item["mark_source"] = "correct", "code"
        return
    if not item.get("solution_steps"):
        item["mark"], item["mark_source"] = "none", "none"
        item["mark_note"] = "没有参考解答，没能判断对错"
        return
    if open_ended(item, paper):
        # 老师没给分的答案不唯一的题：分和对错都由采分点来。
        await _rubric(runtime, paper, item, pack)
        return
    graded = await invoke(
        runtime.provider,
        text_grading_request(
            pack,
            question=question_text(item),
            reference_solution=reference_text(item),
            steps_text=answer,
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=grading_fallback(),
        sleep=runtime.sleep,
    )
    verdict = check_grading(graded.value, pack)
    result = graded.finalise(verdict.result, verdict.changes)
    if verdict.needs_confirmation:
        # 有看不清的字，或者一个步骤都没读出来：不猜，请人来判。
        item["mark"], item["mark_source"] = "none", "none"
        item["mark_note"] = "作答里有看不清的地方，没能判断对错"
        return
    item["mark"] = "correct" if result.final_correct else "wrong"
    item["mark_source"] = "system"
    item["grading"] = result.model_dump()
    if not result.final_correct:
        item["error_type"] = result.error_type
        item["first_error_step"] = result.first_error_step


def open_ended(item: dict, paper: Paper) -> bool:
    """卷子上这道题要不要按采分点批：题型是答案不唯一的那一种（标注员照学科包的名单挑的，
    见 qtypes.subjective_names），写了一句能批的作答，又有参考解答。老师判了全对的用不着。"""
    return (
        item.get("student_answer", "").strip() not in ("", UNCLEAR_MARK)
        and bool(item.get("solution_steps"))
        and item.get("question_type", "")
        in qtypes.subjective_names(paper.subject, qtypes.stage_of(paper.grade or 9))
    )


RUBRIC_UNDONE_NOTE = "按采分点没能批出来，请家长看着给分"


async def _rubric(runtime: Runtime, paper: Paper, item: dict, pack) -> None:
    """拍来的卷子上答案不唯一的题，按采分点批一遍（和回填的练习卷同一种批法，见 _grade_fill）。

    老师给了分的：分照老师给的记，采分点只说分丢在哪、先改哪一处，升格也不动卷面上的分。
    老师没给的：分和对错由采分点来。批不出来的，老师给过分的照旧；没给过的记成“没能判断”，
    请家长给分。
    """
    scored = bool(item["teacher_mark"]) or item["score_got"] is not None
    printed = item["score_full"]
    # 卷面上没印满分：按 10 分算，只用来定对错，这个分不往卷子上记。
    full = printed if printed is not None else SUBJECTIVE_FULL
    answer = item["student_answer"]
    outcome = await invoke(
        runtime.provider,
        rubric_request(
            pack,
            question=question_text(item),
            reference_solution=reference_text(item),
            answer=answer,
            full_score=full,
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=rubric_fallback(),
        sleep=runtime.sleep,
    )
    if outcome.used_fallback:
        if not scored:
            item["mark"], item["mark_source"] = "none", "none"
            item["mark_note"] = RUBRIC_UNDONE_NOTE
        return
    verdict = check_rubric(outcome.value, full)
    final = outcome.finalise(verdict.result, verdict.changes)
    points = [point.model_dump() for point in final.points]
    item["grading"] = {
        **(item.get("grading") or {}),
        "rubric": {
            "score_full": full,
            "points": points,
            "score_got": final.score_got,
            "advice": final.advice,
            # 升格：以后每改一稿都接在后面（见 revise_item）。
            "drafts": [
                {
                    "text": answer,
                    "points": points,
                    "score_got": final.score_got,
                    "advice": final.advice,
                }
            ],
            # 分是谁给的：老师给过的，升格也不动卷面上的分。
            "score_source": "teacher" if scored else "rubric",
            # 卷面上没印满分：满分是按 10 分假设的。
            "full_assumed": printed is None,
        },
    }
    if not scored:
        item["mark"] = (
            "correct"
            if final.score_got >= full * 0.85
            else "partial"
            if final.score_got > 0
            else "wrong"
        )
        item["mark_source"] = "system"
        if printed is not None:
            item["score_got"] = final.score_got


def question_text(item: dict) -> str:
    """给标注员、验题员、批改员看的题目：题干、选项，配图用一句话代过去。"""
    text = item["stem"]
    if item.get("options"):
        text += "\n" + "\n".join(
            f"{letter}. {option}" for letter, option in zip(LETTERS, item["options"], strict=False)
        )
    if item.get("figure_note"):
        text += f"\n（题目配图：{item['figure_note']}）"
    return text


def reference_text(item: dict) -> str:
    steps = "\n".join(f"{number}. {step}" for number, step in enumerate(item["solution_steps"], 1))
    return f"{steps}\n最终答案：{item['final_answer']}" if item.get("final_answer") else steps


def _wait(db: Session, paper: Paper, run: PipelineRun) -> None:
    """停下来等家长对照确认：开一张确认卡，卷子和流水线都标成等待。"""
    items = run.context.get("items") or []
    paper.status = PaperStatus.CONFIRMING
    db.commit()
    open_confirmation(
        db,
        kind=ConfirmationKind.PAPER_READ,
        payload={"paper_id": paper.id, "items": len(items), "title": paper.title},
        student_id=paper.student_id,
        paper_id=paper.id,
        run_id=run.id,
    )
    finish_step(db, run, "confirm", {"waiting": "paper_read"}, status=StepStatus.WAITING)
    set_run_status(db, run, RunStatus.WAITING)


def resolve(
    db: Session, paper: Paper, run: PipelineRun, confirmation: Confirmation, resolution: dict
) -> None:
    """家长交回了确认卡。流程从入库那一步接着跑。"""
    resolve_confirmation(db, confirmation, status=resolution["status"], resolution=resolution)
    finish_step(db, run, "confirm", resolution)
    set_run_status(db, run, RunStatus.RUNNING)
    paper.status = PaperStatus.IMPORTING
    db.commit()


# ---------- 入库 ----------


def clean_items(entries: object, known: set[str]) -> list[dict]:
    """家长确认后交回来的题：只留说得过去的字段，超出范围的收进来。删掉的题、空题不在里面。

    字段的值不对时抛 ValueError，话是给家长看的。
    """
    cleaned = []
    for position, entry in enumerate(entries or [], start=1):
        if not isinstance(entry, dict):
            continue
        stem = str(entry.get("stem") or "").strip()
        answer = str(entry.get("student_answer") or "").strip()
        if not stem and not answer:
            continue
        number = str(entry.get("number") or "").strip()[:20] or str(position)
        try:
            boxes = [
                [int(page), list(box)]
                for page, box in (entry.get("boxes") or [])
                if isinstance(page, int) and valid_box(box)
            ]
            mark = str(entry.get("mark") or "none")
            if mark not in MARK_WORDS:
                raise ValueError("对错填得不对")
            tier = min(6, max(1, int(entry.get("tier") or student_model.START_TIER)))
            score_full = _number(entry.get("score_full"))
            score_got = _number(entry.get("score_got"))
            if score_full is not None and score_full <= 0:
                raise ValueError("满分要大于 0")
        except (TypeError, ValueError) as error:
            raise ValueError(f"{BAD_ITEM.format(number=number)}：{error}") from error
        first_error = entry.get("first_error_step")
        steps = [str(step).strip() for step in (entry.get("solution_steps") or [])][:40]
        grading = _kept_grading(entry, answer)
        cleaned.append(
            {
                "number": number,
                # 稿子里这道题的编号：入库前补解“先没解”的题时，靠它找回读出来的原样
                # （见 solve_changed）。
                "key": str(entry.get("key") or "").strip()[:40],
                "boxes": boxes,
                "stem": stem,
                "options": [
                    str(option).strip()[:300]
                    for option in (entry.get("options") or [])[:8]
                    if str(option).strip()
                ],
                "kind": entry.get("kind") if entry.get("kind") in KIND_NAMES else "solve",
                "figure_note": str(entry.get("figure_note") or "").strip()[:500],
                "student_answer": answer,
                "teacher_mark": str(entry.get("teacher_mark") or "").strip()[:80],
                "score_full": score_full,
                "score_got": score_got,
                "mark": mark,
                "kp_ids": [
                    kp_id for kp_id in dict.fromkeys(entry.get("kp_ids") or []) if kp_id in known
                ][:3],
                "tier": tier,
                "question_type": str(entry.get("question_type") or "").strip()[:20],
                "solution_steps": [step for step in steps if step],
                "final_answer": str(entry.get("final_answer") or "").strip()[:500],
                "key_idea": str(entry.get("key_idea") or "").strip()[:500],
                "grading": grading,
                "error_type": str(entry.get("error_type") or ""),
                "first_error_step": first_error
                if isinstance(first_error, int) and first_error > 0
                else None,
                "verification": (
                    entry.get("verification")
                    if isinstance(entry.get("verification"), dict)
                    else None
                ),
            }
        )
    return cleaned


def _kept_grading(entry: dict, answer: str) -> dict | None:
    """这道题的批改结果。家长核对时改了作答的，按采分点批的是原来那一份，不跟着入库。"""
    grading = entry.get("grading") if isinstance(entry.get("grading"), dict) else None
    if grading is None:
        return None
    rubric = grading.get("rubric")
    drafts = rubric.get("drafts") if isinstance(rubric, dict) else None
    if drafts and str((drafts[0] or {}).get("text") or "").strip() != answer:
        return {key: value for key, value in grading.items() if key != "rubric"} or None
    return grading


def unchecked(draft: list[dict], submitted: object) -> list[str]:
    """老师批改过、家长还没核对对错的题号。被删掉的题不用核对。"""
    kept = {str(entry.get("key")): entry for entry in (submitted or []) if isinstance(entry, dict)}
    return [
        item["number"]
        for item in draft
        if item.get("mark_source") == "teacher"
        and str(item.get("key")) in kept
        and not kept[str(item["key"])].get("mark_checked")
    ]


def store_paper(db: Session, paper: Paper, resolution: dict, *, data_dir: Path) -> dict:
    """把家长核过的卷子入库。重复调用不会入两遍。

    - 卷面上的题连同作答、对错、参考解答记进这个学生的卷子；
    - 这个孩子开着"卷子上的题进公共题库"，题目（不含作答）就放进题库；
    - 做错、部分对、没做的题记进错题本，排好五次复习；每一题记进学生模型。
    """
    if resolution.get("status") == "rejected":
        paper.status = PaperStatus.FAILED
        paper.note = REJECTED_NOTE
        db.commit()
        return {"stored": False, "reason": "rejected"}
    if paper.status == PaperStatus.READY:
        return {"stored": True, "items": len(items_of_paper(db, paper))}
    student = db.get(Student, paper.student_id)
    known = {
        kp_id
        for kp_id, _ in kb.catalogue_upto(db, paper.grade or student.grade, subject=paper.subject)
    }
    entries = clean_items(resolution.get("items"), known)
    if not entries:
        raise ValueError(NEED_ITEMS)
    paper.title = str(resolution.get("title") or "").strip()[:120] or paper.title
    # 核对时提了考试日期就以它为准（空的也算提了）；没提，留着建档那天填的。
    if "exam_date" in resolution:
        paper.exam_date = str(resolution.get("exam_date") or "").strip()[:20]
    paper.total_score = _number(resolution.get("total_score"))
    paper.score = _number(resolution.get("score"))
    paper.note = ""
    return _store_entries(db, paper, student, entries, data_dir=data_dir)


def _store_entries(
    db: Session, paper: Paper, student: Student, entries: list[dict], *, data_dir: Path
) -> dict:
    """核过的题入库（拍来的卷子和回填的练习卷走的都是这一段）：记题、记错题、记进学生模型。"""
    pages = {index: artifact for index, artifact in enumerate(pages_of(db, paper), 1)}
    images: dict[int, crops.Page] = {}
    shared = mistake_count = 0
    # 整份卷子一处作答都没有、老师也没批过：是一份空白的卷子（多半是电子版）。只收题目。
    # 录入员写了“[看不清]”的不算作答：空白卷上印着的横线、括号常被当成笔迹，判不了对错。
    # 不这么算的话，一份没做过的卷子会记成“全都没做”的考试：三十道错题、掌握度全跌。
    unread = [
        entry["number"]
        for entry in entries
        if entry["student_answer"].strip() == UNCLEAR_MARK or entry["mark"] == "none"
    ]
    blank = not any(
        entry["teacher_mark"]
        or entry["score_got"] is not None
        or entry["student_answer"].strip() not in ("", UNCLEAR_MARK)
        or entry["mark"] in ("correct", "partial", "wrong")
        for entry in entries
    )
    for position, entry in enumerate(entries, start=1):
        page = entry["boxes"][0][0] if entry["boxes"] else 1
        box = entry["boxes"][0][1] if entry["boxes"] else []
        item = PaperItem(
            student_id=paper.student_id,
            paper_id=paper.id,
            position=position,
            number=entry["number"],
            page=page,
            box=box,
            stem=entry["stem"],
            options=entry["options"],
            kind=entry["kind"],
            figure_note=entry["figure_note"],
            # 空白卷上“看不清”的那几道也记成没做：这份卷子不算考试成绩，前后要一致。
            student_answer="" if blank else entry["student_answer"],
            mark="blank" if blank else entry["mark"],
            score_full=entry["score_full"],
            score_got=entry["score_got"],
            teacher_comment=entry["teacher_mark"],
            kp_ids=entry["kp_ids"],
            tier=entry["tier"],
            solution_steps=entry["solution_steps"],
            final_answer=entry["final_answer"],
            key_idea=entry["key_idea"],
            grading=entry["grading"],
            error_type=entry["error_type"],
            first_error_step=entry["first_error_step"],
        )
        db.add(item)
        db.flush()
        text = question_text(entry)
        if entry["boxes"]:
            item.answer_artifact_id = _crop(db, paper, entry["boxes"], pages, images, data_dir)
        if entry["stem"] and entry["kp_ids"] and entry["solution_steps"]:
            # 有题干、挂了知识点、有参考解答的才进题库。进的是这个孩子自己的题库；
            # 他开着“题目贡献到公共库”，另一个孩子也能练到（见 harness/bank.py）。
            item.question_id, created = _bank_question(db, paper, student, entry, text)
            shared += int(created)
        # 空白卷子上"没做"的题不算错题：孩子根本没做过这份卷子。
        if entry["mark"] in ("wrong", "partial", "blank") and not blank:
            mistake_count += (
                mistakes.add(
                    db,
                    student_id=paper.student_id,
                    subject=paper.subject,
                    source="paper_item",
                    source_id=item.id,
                    origin=f"卷子《{paper.title}》第 {item.number} 题",
                    stem=text,
                    kp_ids=entry["kp_ids"],
                    error_type=entry["error_type"],
                    tier=entry["tier"],
                    student_answer=entry["student_answer"],
                    first_error_step=entry["first_error_step"],
                    solution_steps=entry["solution_steps"],
                    final_answer=entry["final_answer"],
                    photo_artifact_id=item.answer_artifact_id,
                )
                is not None
            )
    paper.status = PaperStatus.READY
    paper.confirmed_at = utcnow()
    if blank:
        # 没做过就不动学生模型，也不算"录过卷子"。
        paper.note = BLANK_NOTE.format(shared=shared)
        if unread:
            paper.note += UNREAD_NOTE.format(numbers="、".join(unread))
        db.commit()
        return {
            "stored": True,
            "items": len(entries),
            "mistakes": 0,
            "shared": shared,
            "blank": True,
        }
    if student.onboarding_state == "created":
        student.onboarding_state = "papers_entered"
    kp_ids = list(dict.fromkeys(kp_id for entry in entries for kp_id in entry["kp_ids"]))
    student_model.apply_session(
        db,
        student_id=paper.student_id,
        attempts=[
            student_model.Attempt(
                kp_ids=tuple(entry["kp_ids"]), tier=entry["tier"], score=SCORES[entry["mark"]]
            )
            for entry in entries
            if entry["mark"] in SCORES and entry["kp_ids"]
        ],
        tier_caps={kp_id: kb.tier_cap(db, kp_id, student.grade) for kp_id in kp_ids},
    )
    db.commit()
    return {"stored": True, "items": len(entries), "mistakes": mistake_count, "shared": shared}


# ---------- 自己出的卷子：一键回填、按采分点批、升格 ----------


def sheet_items(db: Session, sheet_id: int) -> list[WorksheetItem]:
    return list(
        db.scalars(
            select(WorksheetItem)
            .where(WorksheetItem.worksheet_id == sheet_id)
            .order_by(WorksheetItem.at)
        ).all()
    )


def is_subjective(subject: str, stage: str, qtype: str) -> bool:
    """这个题型的答案不唯一（作文、阅读、简答）：对不上最终答案，按采分点批。"""
    spec = qtypes.get(qtype, subject, stage)
    return spec is not None and spec.check == qtypes.REVIEW


def _fill_rows(payload: dict) -> dict[int, dict]:
    rows: dict[int, dict] = {}
    for row in payload.get("items") or []:
        if isinstance(row, dict) and isinstance(row.get("at"), int):
            rows[row["at"]] = row
    return rows


def create_fill_paper(db: Session, *, sheet, payload: dict) -> Paper:
    """给一张做完的练习卷立一份卷子的档：来源记着这张练习卷，用时、考试日期记家长给的。"""
    student = db.get(Student, sheet.student_id)
    paper = Paper(
        student_id=sheet.student_id,
        subject=sheet.subject,
        title=sheet.title,
        exam_date=str(payload.get("exam_date") or "").strip()[:20],
        grade=student.grade if student is not None else 0,
        pages=[],
        status=PaperStatus.IMPORTING,
        worksheet_id=sheet.id,
        minutes_taken=_number(payload.get("minutes")),
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)
    return paper


async def _grade_fill(runtime: Runtime, db: Session, paper: Paper, payload: dict) -> dict:
    """回填里带了作答、没给分的主观题：批改员按采分点批。批不出来的记成 None，请家长给分。"""
    student = db.get(Student, paper.student_id)
    stage = qtypes.stage_of(student.grade if student is not None else 12)
    pack = load_subject_pack(paper.subject)
    rows = _fill_rows(payload)
    graded: dict[str, dict | None] = {}
    for row in sheet_items(db, paper.worksheet_id or 0):
        given = rows.get(row.at)
        if given is None or given.get("score_got") is not None or row.question_id is None:
            continue
        answer = str(given.get("answer_text") or "").strip()
        question = db.get(Question, row.question_id)
        if not answer or question is None or not is_subjective(paper.subject, stage, row.qtype):
            continue
        full = _number(given.get("score_full")) or SUBJECTIVE_FULL
        outcome = await invoke(
            runtime.provider,
            rubric_request(
                pack,
                question=question.stem,
                reference_solution=reference_text(
                    {
                        "solution_steps": list(question.solution_steps),
                        "final_answer": question.final_answer,
                    }
                ),
                answer=answer,
                full_score=full,
            ),
            student_id=paper.student_id,
            log=runtime.log,
            fallback=rubric_fallback(),
            sleep=runtime.sleep,
        )
        if outcome.used_fallback:
            graded[str(row.at)] = None
            continue
        verdict = check_rubric(outcome.value, full)
        final = outcome.finalise(verdict.result, verdict.changes)
        graded[str(row.at)] = {
            "score_full": full,
            "points": [point.model_dump() for point in final.points],
            "score_got": final.score_got,
            "advice": final.advice,
            # 升格：以后每改一稿都接在后面（见 revise_item）。
            "drafts": [
                {
                    "text": answer,
                    "points": [point.model_dump() for point in final.points],
                    "score_got": final.score_got,
                    "advice": final.advice,
                }
            ],
        }
    return {"graded": graded}


def fill_entries(db: Session, paper: Paper, payload: dict, graded: dict) -> list[dict]:
    """回填的内容变成入库要的题：题干、参考解答来自练习卷出好的那道题；对错、得分、作答来自家长
    （主观题没给分的，来自按采分点批的结果）。"""
    student = db.get(Student, paper.student_id)
    stage = qtypes.stage_of(student.grade if student is not None else 12)
    rows = _fill_rows(payload)
    entries: list[dict] = []
    printed = 0
    for row in sheet_items(db, paper.worksheet_id or 0):
        given = rows.get(row.at) or {}
        if row.status != "ok" or row.question_id is None:
            continue
        question = db.get(Question, row.question_id)
        if question is None:
            continue
        # 卷面上的题号：没出出来的不印、后面的往前排，和印出来的卷子对得上。
        printed += 1
        answer = str(given.get("answer_text") or "").strip()
        rubric = graded.get(str(row.at)) or None
        subjective = is_subjective(paper.subject, stage, row.qtype)
        full = (
            _number(given.get("score_full"))
            or (rubric or {}).get("score_full")
            or (SUBJECTIVE_FULL if subjective else OBJECTIVE_FULL)
        )
        got = _number(given.get("score_got"))
        if got is None and rubric is not None:
            got = rubric["score_got"]
        mark = str(given.get("mark") or "")
        if mark not in MARK_WORDS:
            if got is None:
                # 没作答也没给分：没做；作了答可批不出来（多半是主观题没批出来）：没能判断。
                mark = "blank" if not answer else "none"
            else:
                mark = "correct" if got >= full * 0.85 else "partial" if got > 0 else "wrong"
        entries.append(
            {
                "number": str(printed),
                "key": "",
                "boxes": [],
                "stem": question.stem,
                "options": [],
                "kind": "solve",
                "figure_note": "",
                "student_answer": answer,
                "teacher_mark": "",
                "score_full": full,
                "score_got": got,
                "mark": mark,
                "kp_ids": list(question.kp_ids or ([row.kp_id] if row.kp_id else [])),
                "tier": row.tier,
                "question_type": row.qtype,
                "solution_steps": list(question.solution_steps),
                "final_answer": question.final_answer,
                "key_idea": question.key_idea,
                "grading": {"rubric": rubric} if rubric is not None else None,
                "error_type": str(given.get("error_type") or ""),
                "first_error_step": None,
                "verification": question.verification,
            }
        )
    return entries


async def fill_paper(runtime: Runtime, db: Session, paper: Paper, run: PipelineRun) -> None:
    """练习卷回填的流水线：批主观题、入库、写报告。每一步做完记一笔，续跑时从没做完的接着来。"""
    done = step_outputs(db, run)
    student = db.get(Student, paper.student_id)
    pack = load_subject_pack(paper.subject)
    payload = dict(run.context.get("fill") or {})
    if "grade" not in done:
        finish_step(db, run, "grade", await _grade_fill(runtime, db, paper, payload))
        done = step_outputs(db, run)
    stored = done.get("store")
    if stored is None:
        known = {
            kp_id
            for kp_id, _ in kb.catalogue_upto(
                db, paper.grade or student.grade, subject=paper.subject
            )
        }
        entries = clean_items(
            fill_entries(db, paper, payload, done["grade"].get("graded") or {}), known
        )
        if not entries:
            raise ValueError(NEED_ITEMS)
        scored = [entry for entry in entries if entry["score_full"] is not None]
        paper.total_score = _number(payload.get("total_score")) or (
            sum(entry["score_full"] for entry in scored) if scored else None
        )
        got = [entry for entry in entries if entry["score_got"] is not None]
        paper.score = _number(payload.get("score")) or (
            sum(entry["score_got"] for entry in got) if got else None
        )
        stored = _store_entries(db, paper, student, entries, data_dir=Path(runtime.data_dir))
        finish_step(db, run, "store", stored)
    if "diagnose" not in done:
        if stored.get("blank"):
            finish_step(db, run, "diagnose", {"skipped": True}, status=StepStatus.SKIPPED)
        else:
            finish_step(db, run, "diagnose", await _diagnose(runtime, db, paper, student, pack))
    if "insight" not in done:
        finish_step(db, run, "insight", await _insight(runtime, db, paper, pack, stored))


async def revise_item(
    runtime: Runtime, db: Session, paper: Paper, item: PaperItem, text: str
) -> dict:
    """升格：第二稿按采分点再批一遍，两稿都留着；卷面上记的分取高的那次。

    只有按采分点批过的题（回填时带了作答的主观题，或者拍来的卷子上答案不唯一的题）才改得了。
    老师给过分的（拍来的卷子）：分是卷面上的事实，升格只记每一稿得了几分，不动卷面。
    批不出来就明说，不动原来那份。
    """
    rubric = (item.grading or {}).get("rubric") if item.grading else None
    if not rubric:
        raise ValueError("这道题不是按采分点批的，做不了升格")
    text = text.strip()
    if not text:
        raise ValueError("改过的稿子是空的")
    pack = load_subject_pack(paper.subject)
    full = float(rubric.get("score_full") or item.score_full or SUBJECTIVE_FULL)
    outcome = await invoke(
        runtime.provider,
        rubric_request(
            pack,
            question=question_text({"stem": item.stem, "options": list(item.options)}),
            reference_solution=reference_text(
                {
                    "solution_steps": list(item.solution_steps),
                    "final_answer": item.final_answer,
                }
            ),
            answer=text,
            full_score=full,
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=rubric_fallback(),
        sleep=runtime.sleep,
    )
    if outcome.used_fallback:
        return {"ok": False, "reason": RUBRIC_FAILED_NOTE, "rubric": rubric}
    verdict = check_rubric(outcome.value, full)
    final = outcome.finalise(verdict.result, verdict.changes)
    points = [point.model_dump() for point in final.points]
    drafts = [
        *(rubric.get("drafts") or []),
        {"text": text, "points": points, "score_got": final.score_got, "advice": final.advice},
    ]
    best = max(draft["score_got"] for draft in drafts)
    before = item.score_got if item.score_got is not None else 0.0
    # 老师给的分不因为改了一稿就变：那是学校卷面上的分数，报告、曲线都照它算。
    lifts = rubric.get("score_source") != "teacher" and best > before
    item.grading = {
        **(item.grading or {}),
        "rubric": {
            **rubric,
            "points": points,
            "score_got": final.score_got,
            "advice": final.advice,
            "drafts": drafts,
            "best": best,
        },
    }
    item.student_answer = text
    if lifts:
        # 卷面上的分记高的那次；总分跟着涨。
        item.score_got = best
        if paper.score is not None:
            paper.score = round(paper.score + best - before, 1)
        if item.mark in ("partial", "wrong") and best >= full * 0.85:
            item.mark = "correct"
    db.commit()
    return {"ok": True, "rubric": item.grading["rubric"], "score_got": item.score_got}


RUBRIC_FAILED_NOTE = "这一稿没能按采分点批出来，原来那份没动"


def _crop(
    db: Session,
    paper: Paper,
    boxes: list[list],
    pages: dict[int, Artifact],
    images: dict[int, crops.Page],
    data_dir: Path,
) -> int | None:
    """把这道题从页面上裁下来（跨页的上下拼成一张），存成文件。讲评时给孩子看的就是它。"""
    pieces = []
    for page_number, box in boxes:
        if page_number not in pages:
            continue
        if page_number not in images:
            images[page_number] = crops.Page(load_page(data_dir / pages[page_number].path))
        if (piece := images[page_number].crop(box)) is not None:
            pieces.append(piece)
    if not pieces:
        return None
    relative, media_type = save_upload(crops.jpeg_bytes(crops.stack(pieces)), data_dir)
    return add_artifact(
        db,
        kind=ArtifactKind.PAPER_ITEM,
        student_id=paper.student_id,
        path=relative,
        media_type=media_type,
    ).id


def _tags(title: str) -> list[str]:
    """从卷子标题里认出几个标签，公共题库里筛选用。"""
    words = ("期中", "期末", "月考", "单元", "模拟", "中考", "高考", "一模", "二模")
    return [word for word in words if word in title] + re.findall(r"20\d{2}", title)[:1]


def _bank_question(
    db: Session, paper: Paper, student: Student, entry: dict, text: str
) -> tuple[int, bool]:
    """把这道题放进题库，返回（题库里的编号, 是不是新放的）。

    同一道题这个孩子已经能用的（公共的，或者另一个开着开关的孩子录过）就直接用那一条。
    别的孩子没贡献出来的题，各放各的。题目里不带任何孩子的作答。
    """
    for existing in db.scalars(
        select(Question).where(
            Question.source == "paper",
            Question.subject == paper.subject,
            Question.stem == entry["stem"],
        )
    ).all():
        if bank.usable(existing, db, student.id):
            return existing.id, False
    question = Question(
        subject=paper.subject,
        source="paper",
        origin=f"卷子《{paper.title}》第 {entry['number']} 题",
        owner_id=student.id,
        tags=_tags(paper.title),
        kp_ids=entry["kp_ids"],
        grade=paper.grade or student.grade,
        difficulty_tier=entry["tier"],
        question_type=entry["question_type"] or KIND_NAMES[entry["kind"]],
        stem=entry["stem"],
        solution_steps=entry["solution_steps"],
        final_answer=entry["final_answer"],
        key_idea=entry["key_idea"],
        verification=entry["verification"],
    )
    db.add(question)
    db.flush()
    return question.id, True


# ---------- 诊断和报告 ----------


async def _diagnose(runtime: Runtime, db: Session, paper: Paper, student: Student, pack) -> dict:
    """诊断员看这份卷子，判断各知识点稳不稳；数字由代码算，写成一份报告。

    第一份卷子写起点报告，之后的写考后复盘。每一条结论都指向卷子上的原题。
    """
    items = items_of_paper(db, paper)
    covered = list(dict.fromkeys(kp_id for item in items for kp_id in item.kp_ids))
    if not covered:
        return {"report": None, "reason": "卷子上的题没有挂知识点"}
    old = report_of(db, paper)
    if old is not None:
        return {"report": old.id}
    # 起点报告一科一份：这一科的第一份卷子写起点报告，之后的写考后复盘。
    baseline = not _has_report(db, paper.student_id, ReportKind.BASELINE, subject=paper.subject)
    outcome = await invoke(
        runtime.provider,
        diagnosis_request(
            pack,
            answer_log=answer_log(db, items, pack),
            knowledge_points=[(kp_id, kb.kp_name(db, kp_id)) for kp_id in covered],
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=Fallback(code_diagnosis(items, covered), "诊断员没有给出判断，用卷面上的对错顶上"),
        sleep=runtime.sleep,
    )
    if outcome.used_fallback:
        diagnosis = outcome.finalise()
    else:
        checked, changes = check_diagnosis(outcome.value, covered=covered)
        diagnosis = outcome.finalise(checked, changes)
    db.add(
        DiagnosisRow(
            student_id=paper.student_id,
            kind=DiagnosisKind.BASELINE if baseline else DiagnosisKind.EXAM,
            paper_id=paper.id,
            findings=[finding.model_dump() for finding in diagnosis.findings],
            focus=list(diagnosis.focus),
        )
    )
    start, progress = {}, None
    if baseline:
        # 起点：卷子上全对的知识点，从做对过的最高一档再往上练；其余从起步档练起。
        start = student_model.calibrate(
            db,
            student_id=paper.student_id,
            attempts=[
                student_model.Attempt(
                    kp_ids=tuple(item.kp_ids), tier=item.tier, score=SCORES[item.mark]
                )
                for item in items
                if item.mark in SCORES and item.kp_ids
            ],
            tier_caps={kp_id: kb.tier_cap(db, kp_id, student.grade) for kp_id in covered},
        )
        taught = progress_book.taught_kps(db, student, subject=paper.subject)
        if taught is not None:
            grade_kps = kb.kps_for_grade(db, student.grade, subject=paper.subject)
            progress = {
                # 家长说过讲到哪了才写得出来：本年级讲过多少、一共多少。
                "grade_taught_kps": len(set(taught) & {kp.id for kp in grade_kps}),
                "grade_kps": len(grade_kps),
            }
    report = build_report(
        db, paper, items, diagnosis, baseline=baseline, start=start, progress=progress
    )
    db.add(report)
    if baseline and student.onboarding_state == "papers_entered":
        student.onboarding_state = "calibrated"
    db.commit()
    return {"report": report.id, "focus": list(diagnosis.focus)}


async def _insight(runtime: Runtime, db: Session, paper: Paper, pack, stored: dict) -> dict:
    """记忆管理员看一份刚录进来的卷子：从整份卷子看得出来的一两条观察，记进这一科的记忆。

    一场练习的小结记的是那一场；卷子看得出来的是跨题的习惯（书写跳步、哪类题总丢分）。
    练的时候教练就知道了，不用等下一次练习自己发现。看不出就不记；模型没回话也不记，
    卷子本身已经入库了。全对的卷子不记。
    """
    items = items_of_paper(db, paper)
    if stored.get("blank") or len(items) < 2 or all(item.mark == "correct" for item in items):
        return {"notes": 0, "skipped": True}
    covered = list(dict.fromkeys(kp_id for item in items for kp_id in item.kp_ids))
    shown, known_ids = memory.known(
        db, student_id=paper.student_id, subject=paper.subject, kp_ids=covered
    )
    outcome = await invoke(
        runtime.provider,
        paper_insight_request(
            pack,
            paper_log=paper_log(db, items, pack) + shown,
            knowledge_points=[(kp_id, kb.kp_name(db, kp_id)) for kp_id in covered],
        ),
        student_id=paper.student_id,
        log=runtime.log,
        fallback=Fallback(SessionSummary(), "记忆管理员没有回话，这份卷子不记观察"),
        sleep=runtime.sleep,
    )
    if outcome.used_fallback:
        outcome.finalise()
        return {"notes": 0}
    checked, changes = check_summary(
        outcome.value,
        kp_ids=set(covered),
        error_types=set(pack.error_type_ids()),
        known=known_ids,
    )
    final = outcome.finalise(checked, changes)
    written = memory.add_notes(
        db,
        student_id=paper.student_id,
        notes=final.memory_notes,
        kp_ids=covered,
        subject=paper.subject,
        resolved=final.resolved_memory_ids,
    )
    return {"notes": len(written)}


def paper_log(db: Session, items: list[PaperItem], pack) -> str:
    """给记忆管理员看的卷面：每道题考了什么、对错、错在第几步、他写了什么。

    和给诊断员的作答记录不一样：这里做对的题也带上他写的，跨题的书写习惯要从全部作答里看。
    """
    lines = []
    for item in items:
        names = "、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids) or "没有标知识点"
        detail = ""
        if item.mark == "wrong" and item.error_type:
            detail = f"，错因是{pack.error_type_name(item.error_type)}"
            if item.first_error_step:
                detail += f"，第 {item.first_error_step} 步出错"
        lines.append(
            f"- 第 {item.number} 题（{names}，第 {item.tier} 档）：{MARK_WORDS[item.mark]}{detail}"
        )
        written = " ".join(item.student_answer.split())
        if written:
            lines.append(f"  他写的：{written[:240]}")
    return "\n".join(lines)


def _has_report(db: Session, student_id: int, kind: str, *, subject: str = "") -> bool:
    query = select(Report.id).where(Report.student_id == student_id, Report.kind == kind)
    if subject:
        query = query.where(Report.subject == subject)
    return db.scalars(query.limit(1)).first() is not None


def code_diagnosis(items: list[PaperItem], covered: list[str]) -> Diagnosis:
    """不靠模型，只按卷面上的对错下结论：全对是稳，全错（或没做）是不会，其余不稳。"""
    findings = []
    for kp_id in covered:
        mine = [item for item in items if kp_id in item.kp_ids and item.mark != "none"]
        if not mine:
            continue
        good = [item for item in mine if item.mark == "correct"]
        bad = [item for item in mine if item.mark in ("wrong", "blank")]
        status = (
            "mastered"
            if len(good) == len(mine)
            else ("missing" if len(bad) == len(mine) else "shaky")
        )
        findings.append(
            DiagnosisFinding(
                kp_id=kp_id,
                status=status,
                evidence="、".join(f"第 {item.number} 题{MARK_WORDS[item.mark]}" for item in mine),
            )
        )
    weak = sorted(
        (finding for finding in findings if finding.status != "mastered"),
        key=lambda finding: finding.status != "missing",
    )
    return Diagnosis(findings=findings, focus=[finding.kp_id for finding in weak][:3])


def answer_log(db: Session, items: list[PaperItem], pack) -> str:
    """给诊断员看的作答记录：每道题考了什么、对错、错因、学生写了什么。"""
    lines = ["### 每道题的情况（由系统按家长核过的结果记录，数字以此为准）"]
    for item in items:
        names = "、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids) or "没有标知识点"
        detail = ""
        if item.mark == "wrong" and item.error_type:
            detail = f"，错因是{pack.error_type_name(item.error_type)}"
            if item.first_error_step:
                detail += f"，第 {item.first_error_step} 步出错"
        lines.append(
            f"- 第 {item.number} 题（{names}，第 {item.tier} 档）：{MARK_WORDS[item.mark]}{detail}"
        )
        if item.student_answer and item.mark != "correct":
            lines.append(f"  学生写的：{' '.join(item.student_answer.split())[:200]}")
    return "\n".join(lines)


def build_report(
    db: Session,
    paper: Paper,
    items: list[PaperItem],
    diagnosis: Diagnosis,
    *,
    baseline: bool,
    start: dict[str, int] | None = None,
    progress: dict | None = None,
) -> Report:
    """一份报告。数字全部由代码从卷子上的题算出来；结论来自诊断，每一条都指向原题。

    起点报告多两样：每个知识点从第几档练起（start），学校讲到过本年级多少知识点（progress）。
    """
    counts = Counter(item.mark for item in items)
    judged = sum(counts[mark] for mark in SCORES)
    numbers = {
        "items": len(items),
        "correct": counts["correct"],
        "partial": counts["partial"],
        "wrong": counts["wrong"],
        "blank": counts["blank"],
        "unknown": counts["none"],
        "judged": judged,
        "rate": round((counts["correct"] + 0.5 * counts["partial"]) / judged, 3)
        if judged
        else None,
        "score": paper.score,
        "total_score": paper.total_score,
        "top_correct_tier": max((item.tier for item in items if item.mark == "correct"), default=0),
    }
    numbers.update(progress or {})
    conclusions = []
    for finding in diagnosis.findings:
        good = finding.status == "mastered"
        proof = [
            item
            for item in items
            if finding.kp_id in item.kp_ids
            and (item.mark == "correct" if good else item.mark in ("wrong", "partial", "blank"))
        ]
        conclusions.append(
            {
                "text": (
                    f"{kb.kp_name(db, finding.kp_id)}：{STATUS_WORDS[finding.status]}。"
                    f"{finding.evidence}"
                ),
                "kp_id": finding.kp_id,
                "status": finding.status,
                "focus": finding.kp_id in diagnosis.focus,
                "start_tier": (start or {}).get(finding.kp_id),
                "evidence": [
                    {"kind": "paper_item", "id": item.id, "label": f"第 {item.number} 题"}
                    for item in proof
                ],
            }
        )
    day = paper.exam_date or dates.today().isoformat()
    return Report(
        student_id=paper.student_id,
        subject=paper.subject,
        kind=ReportKind.BASELINE if baseline else ReportKind.EXAM,
        title="起点报告" if baseline else "考后复盘",
        period_start=day,
        period_end=day,
        numbers=numbers,
        conclusions=conclusions,
        narrative=_narrative(numbers),
        source_id=paper.id,
    )


def _narrative(numbers: dict) -> str:
    if not numbers["judged"]:
        return "这份卷子上的题还没有判对错，暂时算不出什么。"
    text = (
        f"这份卷子共 {numbers['items']} 道题：做对 {numbers['correct']} 道，"
        f"部分做对 {numbers['partial']} 道，做错 {numbers['wrong']} 道，没做 {numbers['blank']} 道"
    )
    if numbers["unknown"]:
        text += f"，还有 {numbers['unknown']} 道没判"
    text += "。"
    if numbers.get("grade_kps"):
        text += (
            f"本年级 {numbers['grade_kps']} 个知识点，学校讲到过 {numbers['grade_taught_kps']} 个。"
        )
    return text


@lru_cache(maxsize=256)
def _guides(path: str) -> tuple[tuple, ...]:
    """一页上每一栏里行与行之间的空白。上传的图存好就不再变，按路径缓存。"""
    return tuple(
        (column["x0"], column["x1"], tuple(column["gaps"]))
        for column in crops.Page(load_page(Path(path))).guides()
    )


def page_guides(path: Path) -> list[dict]:
    """界面拖题目框时照它吸附：每栏的左右沿和行间空白的位置，都是千分比。"""
    return [{"x0": x0, "x1": x1, "gaps": list(gaps)} for x0, x1, gaps in _guides(str(path))]


# ---------- 给界面看的 ----------


def item_view(item: PaperItem, db: Session, pack) -> dict:
    """卷子上的一道题（已经入库的）。"""
    return {
        "id": item.id,
        "position": item.position,
        "number": item.number,
        "page": item.page,
        "box": list(item.box),
        "stem": item.stem,
        "options": list(item.options),
        "kind": item.kind,
        "figure_note": item.figure_note,
        "student_answer": item.student_answer,
        "mark": item.mark,
        "mark_word": MARK_WORDS[item.mark] if item.mark in MARK_WORDS else item.mark,
        "score_full": item.score_full,
        "score_got": item.score_got,
        "teacher_comment": item.teacher_comment,
        "kp_ids": list(item.kp_ids),
        "kp_names": [kb.kp_name(db, kp_id) for kp_id in item.kp_ids],
        "tier": item.tier,
        "tier_name": pack.tier_name(item.tier),
        "solution_steps": list(item.solution_steps),
        "final_answer": item.final_answer,
        "key_idea": item.key_idea,
        "crop_url": f"/api/files/{item.answer_artifact_id}" if item.answer_artifact_id else "",
        "question_id": item.question_id,
        "reviewed": item.reviewed,
        "error_type": item.error_type,
        "error_name": pack.error_type_name(item.error_type) if item.error_type else "",
        "first_error_step": item.first_error_step,
        "graded_correct": (item.grading or {}).get("final_correct"),
        # 按采分点批过的（作文、阅读、简答）：采分点、每一稿、先改哪一处。
        "rubric": (item.grading or {}).get("rubric") if item.grading else None,
    }


def draft_view(run: PipelineRun, db: Session, pack) -> dict:
    """等家长确认时的稿子：每道题读出了什么、系统建议了什么。

    验题员没解出来的题没有参考解答，填空题没有选项：这些字段一律补成空值，界面不用判空。
    """
    items = []
    for raw in run.context.get("items") or []:
        item = {**DRAFT_DEFAULTS, **raw}
        view = dict(item)
        view["boxes"] = [[page, list(box)] for page, box in item.get("boxes") or []]
        view["mark"] = item.get("mark") or "none"
        view["mark_source"] = item.get("mark_source") or "none"
        view["mark_word"] = MARK_WORDS[view["mark"]]
        view["must_check"] = view["mark_source"] == "teacher"
        view["kp_names"] = [kb.kp_name(db, kp_id) for kp_id in item.get("kp_ids") or []]
        view["tier_name"] = pack.tier_name(item.get("tier") or student_model.START_TIER)
        view["error_name"] = (
            pack.error_type_name(item["error_type"]) if item.get("error_type") else ""
        )
        items.append(view)
    return {"items": items, "notes": list(run.context.get("notes") or [])}


def summary(db: Session, paper: Paper) -> dict:
    """列表里一行：卷子叫什么、到哪一步了、几道题。"""
    items = items_of_paper(db, paper)
    counts = Counter(item.mark for item in items)
    report = report_of(db, paper)
    pages = pages_of(db, paper)
    return {
        "id": paper.id,
        "student_id": paper.student_id,
        "subject": paper.subject,
        "title": paper.title,
        "status": paper.status,
        "note": paper.note,
        "exam_date": paper.exam_date,
        "total_score": paper.total_score,
        "score": paper.score,
        "worksheet_id": paper.worksheet_id,
        "minutes_taken": paper.minutes_taken,
        "pages": len(pages),
        "first_page_url": f"/api/files/{pages[0].id}" if pages else "",
        "items": len(items),
        "counts": {mark: counts[mark] for mark in MARK_WORDS},
        "report_id": report.id if report else None,
        "report_kind": report.kind if report else "",
        "created_at": paper.created_at,
        "confirmed_at": paper.confirmed_at,
    }
