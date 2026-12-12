"""家长出题：针对孩子的薄弱点出一张练习卷，打印出来在纸上做，导出成 PDF。

薄弱点从记录里来，不问模型：成长路线上“上次没做出来”“在练”的和学过还没练过的，
起点、考后报告点名不稳、不会的，错题本里还开着的题。
每一道题走的都是练习里那条路：题库里先找他没见过的，没有就请出题员出、验题员独立解，对上了才进卷子。
所以出一套卷子要几分钟：后台出，页面上看进度，关掉应用再打开能接着出。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Diagnosis,
    Paper,
    Question,
    SessionItem,
    Student,
    Worksheet,
    WorksheetItem,
)
from app.harness import bank, mistakes, pipelines, progress, qtypes, student_model
from app.harness import subjects as subject_book
from app.harness.runtime import Runtime
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack
from app.schemas import iso_z

DRAFTING, READY, INTERRUPTED = "drafting", "ready", "interrupted"
PENDING, OK, FAILED = "pending", "ok", "failed"
NOW, UP = "now", "up"
PARALLEL = 3  # 同时出几道：模型接口等得起，一道一道出太慢
ROUNDS = 2  # 打回两回就跳过这一道，卷子上写明没出出来
PER_KP_MOST = 3  # 每个知识点最多出几道
KPS_MOST = 15  # 一张卷子最多针对几个知识点
WEAK_DEFAULT = 6  # 页面上默认先勾上几个
TITLE = "薄弱点练习卷：{names}"
TITLE_TYPES = "{subject}{stage}题型练习卷：{names}"
TITLE_MOST = 3  # 标题里最多写几个知识点，多了写“等 N 个”
ORIGIN = "家长出题"
# 路线上这几种状态算薄弱点，数字小的先练。
RANK = {"weak": 0, "working": 1, "gap": 2}

log = logging.getLogger(__name__)


class SheetError(Exception):
    """这张练习卷开不了。话是给家长听的，界面直接显示。"""


# ---------- 薄弱点 ----------


def _paper_findings(db: Session, student: Student, subject: str) -> dict[str, str]:
    """最近一份卷子（起点、考后）诊断员下的结论：哪些知识点不稳、哪些不会。说稳了的不算。"""
    row = db.scalars(
        select(Diagnosis)
        .join(Paper, Paper.id == Diagnosis.paper_id)
        .where(Diagnosis.student_id == student.id, Paper.subject == subject)
        .order_by(Diagnosis.id.desc())
    ).first()
    return {
        item["kp_id"]: item["status"]
        for item in (row.findings if row else [])
        if item["status"] in ("shaky", "missing")
    }


def _reason(point: dict, judged: str | None, open_mistakes: int) -> str:
    said = []
    if judged in ("shaky", "missing"):
        said.append("卷子上不稳" if judged == "shaky" else "卷子上没做出来")
    if point["attempts"]:
        if point["status"] == "weak":
            said.append("练习里上次没做出来")
        elif point["status"] == "working":
            said.append(f"做过 {point['attempts']} 次，还没连着做对")
    elif not said:
        said.append("学过，还没练过")
    if open_mistakes:
        said.append(f"错题本里还有 {open_mistakes} 道")
    return "；".join(said)


def weak_points(db: Session, student: Student, subject: str) -> list[dict]:
    """这一科的薄弱点，最该先练的排在前面。只按记录说，不问模型。"""
    open_counts: dict[str, int] = {}
    for mistake in mistakes.open_of(db, student.id):
        for kp_id in mistake.kp_ids:
            point = kb.get_kp(db, kp_id)
            if point is not None and point.subject == subject:
                open_counts[kp_id] = open_counts.get(kp_id, 0) + 1
    judged = _paper_findings(db, student, subject)
    rows: list[dict] = []
    for chapter in progress.roadmap(db, student, subject=subject)["chapters"]:
        for point in chapter["points"]:
            counted = open_counts.get(point["id"], 0)
            if point["status"] not in RANK and point["id"] not in judged and not counted:
                continue
            # 卷子上点过名、错题本里还开着的，都算薄弱；路线上稳的只因为这两样才列进来。
            state = point["status"] if point["status"] in RANK else "weak"
            if point["id"] in judged and judged[point["id"]] != "mastered":
                state = "weak"
            rows.append(
                {
                    "kp_id": point["id"],
                    "name": point["name"],
                    "chapter": chapter["name"],
                    "status": state,
                    "status_word": progress.ROAD_WORDS.get(state, "薄弱"),
                    "mistakes": counted,
                    "attempts": point["attempts"],
                    "correct": point["correct"],
                    "tier": point["tier"],
                    "reason": _reason(point, judged.get(point["id"]), counted),
                }
            )
    # 以前年级的知识点，错题本里还开着的也该再练：它们不在本年级的路线上。
    listed = {row["kp_id"] for row in rows}
    for kp_id, counted in open_counts.items():
        if kp_id in listed:
            continue
        point = kb.get_kp(db, kp_id)
        if point is None:
            continue
        rows.append(
            {
                "kp_id": kp_id,
                "name": point.name,
                "chapter": point.chapter,
                "status": "weak",
                "status_word": progress.ROAD_WORDS["weak"],
                "mistakes": counted,
                "attempts": 0,
                "correct": 0,
                "tier": None,
                "reason": f"以前年级的，错题本里还有 {counted} 道",
            }
        )
    rows.sort(key=lambda row: (RANK[row["status"]], -row["mistakes"]))
    return rows


# ---------- 开一张 ----------


def plan_tier(db: Session, student: Student, kp_id: str, subject: str, mode: str) -> int:
    """这一题出第几档。now 是他现在练到的档，up 是高一档，别的就是直接说的第几档。

    练习卷不受“这个年级只要求到第几档”的限制：给学有余力的孩子出的，想出多难就出多难。
    """
    top = load_subject_pack(subject).top_tier
    if mode in (NOW, UP):
        now = student_model.tier_for(db, student_id=student.id, kp_id=kp_id, tier_cap=top)
        return min(now + 1, top) if mode == UP else now
    return min(top, max(1, int(mode)))


def _tier_modes(subject: str) -> list[str]:
    top = load_subject_pack(subject).top_tier
    return [NOW, UP, *(str(tier) for tier in range(1, top + 1))]


def title_of(names_: Sequence[str]) -> str:
    shown = list(names_)
    if len(shown) > TITLE_MOST:
        shown = [*shown[:TITLE_MOST], f"等 {len(shown)} 个"]
    return TITLE.format(names="、".join(shown))


def types_title(subject: str, stage: str, wanted: Sequence[tuple[qtypes.QType, int]]) -> str:
    """只勾了题型、没挑知识点的卷子叫什么。"""
    shown = [item.name for item, _ in wanted]
    if len(shown) > TITLE_MOST:
        shown = [*shown[:TITLE_MOST], f"等 {len(shown)} 种题型"]
    return TITLE_TYPES.format(
        subject=subject_book.name(subject), stage=stage, names="、".join(shown)
    )


def types_of(student: Student, subject: str) -> dict:
    """这一科、这个学段能勾的题型，照卷面上的先后排。预备班到初三是中考的题型，高一以上是高考的。"""
    stage = qtypes.stage_of(student.grade)
    return {"stage": stage, "types": [item.shown() for item in qtypes.types_of(subject, stage)]}


def _spec(code: str, subject: str, stage: str) -> qtypes.QType | None:
    """卷子上的一道题是照哪种题型出的。没勾题型的、或者孩子升了学段以后对不上号的，返回空。"""
    if not code:
        return None
    found = qtypes.get(code, subject, stage)
    if found is None:
        # 开卷的时候是初三，现在升高一了：题型还是那种题型，照另一个学段的目录找。
        other = qtypes.SENIOR if stage == qtypes.JUNIOR else qtypes.JUNIOR
        found = qtypes.get(code, subject, other)
    return found


def _plan(
    names: Sequence[str], per_kp: int, wanted: Sequence[tuple[qtypes.QType, int]]
) -> list[tuple[qtypes.QType | None, str]]:
    """卷子上的题怎么排：照卷面上的先后，同一种题型挨着，一种里的几道按先后。

    每一项是 (题型, 知识点)，知识点是名字。单题的知识点是它考的那一个；成套的题型（阅读、作文）
    是这一篇优先围绕的那一个，挑了几个就轮着来，没挑就是空的。一种题型都没勾，题型是空的。
    """
    singles = [item for item, _ in wanted if item.single]
    order = {item.code: at for at, (item, _) in enumerate(wanted)}
    rows: list[tuple[tuple[int, int, int, int], tuple[qtypes.QType | None, str]]] = []
    for at, (item, count) in enumerate(wanted):
        for serial in range(count if item.group else 0):
            focus = names[serial % len(names)] if names else ""
            rows.append(((at, 0, serial, 0), (item, focus)))
    # 勾的题型里一种单题都没有（只有阅读、作文这类整篇的），知识点就只当选材的范围，不单独出题。
    for round_ in range(per_kp if singles or not wanted else 0):
        for at, name in enumerate(names):
            item = qtypes.pick(singles, name, round_, at) if singles else None
            rows.append(
                (
                    (order.get(item.code if item is not None else "", len(wanted)), 1, round_, at),
                    (item, name),
                )
            )
    return [row[1] for row in sorted(rows, key=lambda row: row[0])]


def create(
    db: Session,
    student: Student,
    *,
    subject: str,
    kp_ids: Iterable[str],
    per_kp: int,
    tier_mode: str,
    qtype_counts: dict[str, int] | None = None,
) -> Worksheet:
    """开一张练习卷：针对这几个知识点，每个出几道，照勾的题型出。题目后台出，见 Maker。

    qtype_counts 是勾上的题型和各出几道（{"reading": 2}）。一种都没勾，就照老样子出解答题。
    """
    picked = list(dict.fromkeys(kp_ids))
    stage = qtypes.stage_of(student.grade)
    wanted = qtypes.resolve(qtype_counts or {}, subject, stage)
    if not picked and not any(item.group for item, _ in wanted):
        raise SheetError("先挑至少一个知识点，或者勾上一种整篇的题型")
    if len(picked) > KPS_MOST:
        raise SheetError(f"一张卷子最多针对 {KPS_MOST} 个知识点")
    if any(kb.get_kp(db, kp_id) is None for kp_id in picked):
        raise SheetError("有知识点不在知识库里，换一个试试")
    if {kb.get_kp(db, kp_id).subject for kp_id in picked} - {subject}:
        raise SheetError("挑的知识点里有不是这一科的")
    if tier_mode not in _tier_modes(subject):
        raise SheetError("档位没选对")
    if not 1 <= per_kp <= PER_KP_MOST:
        raise SheetError(f"每个知识点出 1 到 {PER_KP_MOST} 道")
    names = [kb.kp_name(db, kp_id) for kp_id in picked]
    sheet = Worksheet(
        student_id=student.id,
        subject=subject,
        title=title_of(names) if picked else types_title(subject, stage, wanted),
        tier_mode=tier_mode,
        kp_ids=picked,
        qtypes={item.code: count for item, count in wanted},
    )
    db.add(sheet)
    db.flush()
    # 一轮一轮地排：先给每个知识点各出一道，再出第二道。出到一半停下来，每个知识点也都有题。
    for at, (item, name) in enumerate(_plan(names, per_kp, wanted), 1):
        kp_id = picked[names.index(name)] if name else ""
        db.add(
            WorksheetItem(
                student_id=student.id,
                worksheet_id=sheet.id,
                at=at,
                kp_id=kp_id,
                qtype=item.code if item is not None else "",
                tier=plan_tier(db, student, kp_id, subject, tier_mode),
            )
        )
    db.commit()
    db.refresh(sheet)
    return sheet


def items_of(db: Session, sheet_id: int) -> list[WorksheetItem]:
    return list(
        db.scalars(
            select(WorksheetItem)
            .where(WorksheetItem.worksheet_id == sheet_id)
            .order_by(WorksheetItem.at)
        ).all()
    )


def get(db: Session, sheet_id: int, *, student_id: int | None = None) -> Worksheet | None:
    sheet = db.get(Worksheet, sheet_id)
    if sheet is None or (student_id is not None and sheet.student_id != student_id):
        return None
    return sheet


def _question(question: Question | None) -> dict | None:
    if question is None:
        return None
    return {
        "id": question.id,
        "stem": question.stem,
        "solution_steps": list(question.solution_steps),
        "final_answer": question.final_answer,
        "key_idea": question.key_idea,
    }


def _picked(db: Session, sheet: Worksheet, items: Sequence[WorksheetItem]) -> list[str]:
    """这张卷子针对哪些知识点。v12 以前开的卷子没记：从题目上倒推。"""
    return list(sheet.kp_ids) or list(dict.fromkeys(item.kp_id for item in items if item.kp_id))


def view(db: Session, sheet: Worksheet) -> dict:
    """一张练习卷现在的样子：出好了几道、每一道是什么。"""
    items = items_of(db, sheet.id)
    pack = load_subject_pack(sheet.subject)
    student = db.get(Student, sheet.student_id)
    stage = qtypes.stage_of(student.grade if student is not None else 12)
    questions = {
        row.id: row
        for row in db.scalars(
            select(Question).where(
                Question.id.in_([item.question_id for item in items if item.question_id])
            )
        ).all()
    }
    picked = _picked(db, sheet, items)
    tiers = {item.kp_id: item.tier for item in items if item.kp_id}
    kps = [
        {
            "kp_id": kp_id,
            "name": kb.kp_name(db, kp_id),
            "tier": tiers.get(kp_id)
            or plan_tier(db, student, kp_id, sheet.subject, sheet.tier_mode),
        }
        for kp_id in picked
    ]
    sections: dict[str, dict] = {}
    rows = []
    for item in items:
        spec = _spec(item.qtype, sheet.subject, stage)
        tied = spec is None or spec.single
        work, lines = qtypes.work_of(spec)
        if spec is not None:
            sections.setdefault(spec.code, {"code": spec.code, "name": spec.name, "numbers": []})
            sections[spec.code]["numbers"].append(item.at)
        rows.append(
            {
                "at": item.at,
                "kp_id": item.kp_id if tied else "",
                "kp_name": kb.kp_name(db, item.kp_id) if tied else "",
                "focus": kb.kp_name(db, item.kp_id) if not tied and item.kp_id else "",
                "tier": item.tier,
                "tier_word": pack.tier_name(item.tier),
                "qtype": spec.code if spec is not None else "",
                "qtype_name": spec.name if spec is not None else "",
                "work": work,
                "lines": lines,
                "status": item.status,
                "note": item.note,
                "question": _question(questions.get(item.question_id)),
            }
        )
    return {
        "id": sheet.id,
        "student_id": sheet.student_id,
        "subject": sheet.subject,
        "subject_name": subject_book.name(sheet.subject),
        "title": sheet.title,
        "status": sheet.status,
        "tier_mode": sheet.tier_mode,
        "created_at": iso_z(sheet.created_at),
        "finished_at": iso_z(sheet.finished_at) if sheet.finished_at else None,
        "total": len(items),
        "done": sum(1 for item in items if item.status != PENDING),
        "ok": sum(1 for item in items if item.status == OK),
        "failed": sum(1 for item in items if item.status == FAILED),
        "kps": kps,
        "types": list(sections.values()),
        "items": rows,
    }


def remove(db: Session, sheet: Worksheet) -> None:
    # 先把卷子上的题删干净再删卷子：题还指着卷子的时候，卷子删不掉。
    db.execute(delete(WorksheetItem).where(WorksheetItem.worksheet_id == sheet.id))
    db.flush()
    db.delete(sheet)
    db.commit()


# ---------- 出题 ----------


def _from_bank(
    db: Session, sheet: Worksheet, kp_id: str | None, tier: int, names: set[str] | None
) -> Question | None:
    """题库里先找一道：他没见过、以前的练习卷上也没用过。找不到才请出题员出。

    kp_id 给了，只用只挂这一个知识点的题。names 给了，只找这种题型的题（练习卷上勾了题型的）；
    成套的题型不绑知识点，只看题型。都没给的是没勾题型的老卷子，什么题型都行。
    只用教练出的题：卷子上录进来的题他在卷面上已经做过一遍了。
    """
    used = set(
        db.scalars(
            select(WorksheetItem.question_id)
            .join(Worksheet, Worksheet.id == WorksheetItem.worksheet_id)
            .where(Worksheet.student_id == sheet.student_id, WorksheetItem.question_id.is_not(None))
        ).all()
    )
    seen = set(
        db.scalars(
            select(SessionItem.question_id).where(
                SessionItem.student_id == sheet.student_id, SessionItem.question_id.is_not(None)
            )
        ).all()
    )
    candidates = db.scalars(
        select(Question)
        .where(
            Question.status == "active",
            Question.source == "coach",
            Question.difficulty_tier == tier,
            bank.visible(sheet.student_id),
            *([Question.question_type.in_(names)] if names is not None else []),
        )
        .order_by(Question.times_used, Question.id)
    ).all()
    return next(
        (
            question
            for question in candidates
            if question.id not in seen
            and question.id not in used
            and (kp_id is None or list(question.kp_ids) == [kp_id])
        ),
        None,
    )


def _used_stems(db: Session, sheet: Worksheet, name: str) -> list[str]:
    """这个孩子以前的练习卷上，同一种题型出过什么题：出一模一样的没有意义。"""
    rows = db.scalars(
        select(Question.stem)
        .join(WorksheetItem, WorksheetItem.question_id == Question.id)
        .join(Worksheet, Worksheet.id == WorksheetItem.worksheet_id)
        .where(
            Worksheet.student_id == sheet.student_id,
            Worksheet.id != sheet.id,
            Question.question_type == name,
        )
        .order_by(WorksheetItem.id.desc())
        .limit(3)
    ).all()
    return [row[:300] for row in rows]


def _form(
    db: Session, sheet: Worksheet, item: WorksheetItem, spec: qtypes.QType | None
) -> qtypes.Form | None:
    """这一道题按什么题型出、围绕什么选材。没勾题型的老卷子没有。"""
    if spec is None:
        return None
    if spec.single:
        return qtypes.Form(spec)
    items = items_of(db, sheet.id)
    same = [row for row in items if row.qtype == spec.code]
    return qtypes.Form(
        spec,
        focus=kb.kp_name(db, item.kp_id) if item.kp_id else "",
        pool=[kb.kp_name(db, kp_id) for kp_id in _picked(db, sheet, items)],
        serial=next(at for at, row in enumerate(same, 1) if row.id == item.id),
        of=len(same),
    )


@dataclass(frozen=True)
class _StandIn:
    """出题和验题要的“这次练习”。练习卷不是练习：拿它顶上，出题只知道是哪个孩子的、哪一科的。"""

    id: int
    subject: str
    student_id: int


def recover(session_factory: sessionmaker[Session]) -> list[int]:
    """上次关应用时还没出完的卷子：标成出到一半停了，家长想出就接着出。"""
    with session_factory() as db:
        sheets = db.scalars(select(Worksheet).where(Worksheet.status == DRAFTING)).all()
        for sheet in sheets:
            sheet.status = INTERRUPTED
        db.commit()
        return [sheet.id for sheet in sheets]


class Maker:
    """给练习卷出题。整个进程只有一个：记着哪几张卷子正在出，不重复起。"""

    def __init__(self) -> None:
        self._tasks: dict[int, asyncio.Task] = {}

    def running(self, sheet_id: int) -> bool:
        task = self._tasks.get(sheet_id)
        return task is not None and not task.done()

    def start(self, runtime: Runtime, sheet_id: int) -> bool:
        """后台给一张卷子出剩下的题。已经在出就不重复起。"""
        if self.running(sheet_id):
            return False
        self._tasks[sheet_id] = asyncio.create_task(self._run(runtime, sheet_id))
        return True

    async def cancel(self, sheet_id: int) -> None:
        task = self._tasks.pop(sheet_id, None)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        for sheet_id in list(self._tasks):
            await self.cancel(sheet_id)

    async def wait(self, sheet_id: int) -> None:
        """等一张卷子出完。测试和脚本用。"""
        task = self._tasks.get(sheet_id)
        if task is not None:
            await task

    async def _run(self, runtime: Runtime, sheet_id: int) -> None:
        try:
            await self._make(runtime, sheet_id)
        except asyncio.CancelledError:
            # 应用关了：这张卷子下次启动时标成“出到一半停了”。
            raise
        except Exception:
            # 一张卷子出坏了不该拖垮别的：记下日志，这张卷子标成停了，家长能接着出。
            log.exception("练习卷 %s 出题中断", sheet_id)
            with runtime.db() as db:
                sheet = db.get(Worksheet, sheet_id)
                if sheet is not None:
                    sheet.status = INTERRUPTED
                    db.commit()

    async def _make(self, runtime: Runtime, sheet_id: int) -> None:
        with runtime.db() as db:
            sheet = db.get(Worksheet, sheet_id)
            if sheet is None:
                return
            sheet.status = DRAFTING
            db.commit()
            todo = [row.id for row in items_of(db, sheet_id) if row.status == PENDING]
        gate = asyncio.Semaphore(PARALLEL)

        async def one(item_id: int) -> None:
            async with gate:
                await self._one(runtime, sheet_id, item_id)

        await asyncio.gather(*(one(item_id) for item_id in todo))
        with runtime.db() as db:
            sheet = db.get(Worksheet, sheet_id)
            if sheet is None:
                return
            left = sum(1 for row in items_of(db, sheet_id) if row.status == PENDING)
            sheet.status = READY if not left else INTERRUPTED
            if not left:
                sheet.finished_at = utcnow()
            db.commit()

    async def _one(self, runtime: Runtime, sheet_id: int, item_id: int) -> None:
        """出一道：题库里先找，没有就请出题员出、验题员验。"""
        with runtime.db() as db:
            item = db.get(WorksheetItem, item_id)
            sheet = db.get(Worksheet, sheet_id)
            if item is None or sheet is None:
                return
            student = db.get(Student, sheet.student_id)
            assert student is not None
            spec = _spec(item.qtype, sheet.subject, qtypes.stage_of(student.grade))
            # 单题围着知识点出；成套的题型（阅读、作文）不绑知识点，只把挑的薄弱点当选材范围。
            tied = spec is None or spec.single
            names = None
            if spec is not None:
                # 练习里出的解答题有写成“证明题”的，也算解答题。
                names = {spec.name, *(("证明题",) if spec.code == "solve" else ())}
            question = _from_bank(db, sheet, item.kp_id if tied else None, item.tier, names)
            note = ""
            if question is None:
                form = _form(db, sheet, item, spec)
                question, note = await pipelines.draft_and_verify(
                    runtime,
                    db,
                    practice=_StandIn(sheet.id, sheet.subject, sheet.student_id),  # type: ignore[arg-type]
                    kp_ids=[item.kp_id] if tied else [],
                    tier=item.tier,
                    grade=student.grade,
                    rounds=ROUNDS,
                    seen=_used_stems(db, sheet, spec.name) if spec is not None else None,
                    origin=ORIGIN,
                    standalone=True,
                    stretch=True,
                    form=form,
                )
            if question is None:
                item.status, item.note = FAILED, note or "没出出来"
            else:
                question.times_used += 1
                question.last_used_at = utcnow()
                item.status, item.question_id = OK, question.id
            db.commit()


def resume(db: Session, sheet: Worksheet) -> bool:
    """接着出：没出出来的、还没轮到的都重新排队。返回有没有东西可出。"""
    if sheet.status == DRAFTING:
        return False
    todo = [row for row in items_of(db, sheet.id) if row.status != OK]
    for row in todo:
        row.status, row.note = PENDING, ""
    if todo:
        sheet.status = DRAFTING
        db.commit()
    return bool(todo)


def sheet_ids_of(db: Session, student_id: int) -> list[Worksheet]:
    return list(
        db.scalars(
            select(Worksheet)
            .where(Worksheet.student_id == student_id)
            .order_by(Worksheet.id.desc())
        ).all()
    )
