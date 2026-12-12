"""试卷讲评：一份考过的卷子，一道一道讲。

讲哪些题、先讲哪道由代码排；教练可以调换次序，可提了不算数，和清单对不上仍按代码排的来。
讲解以录入时家长核对过的参考解答为准：教练说的最终答案和它对不上，那句话不放出来（见 guards）。
讲完的题在卷子上记成“讲过”。讲评里做的变式题，就是这道错题排着的第一次复习，挪到现在做。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.roles import review_order_request
from app.agents.schemas import ReviewOrder
from app.db.models import (
    ItemSource,
    ItemStatus,
    Paper,
    PaperItem,
    PracticeSession,
    SessionItem,
    SessionStatus,
    Speaker,
    Student,
    TurnKind,
)
from app.grades import grade_label
from app.harness import coach, mistakes, papers, progress
from app.harness.coach import CoachInput, CoachStep
from app.harness.guards import check_review_order
from app.harness.invoke import Fallback, invoke
from app.harness.runtime import Runtime
from app.harness.store import (
    add_item,
    add_turn,
    finish_step,
    items_of,
    list_turns,
    step_outputs,
    turns_of_item,
)
from app.kb import store as kb
from app.packs import load_subject_pack

# 一次讲评的会话类型，和会话里卷面上的题的来源是同一个词。
MODE = str(ItemSource.PAPER)
TITLE = "试卷讲评"
NOTHING_TO_REVIEW = "这份卷子没有要讲的题：都做对了，或者都讲过了"
OPEN_NOTE = "这份卷子上没拿到分的题，一道一道讲。哪道想跳过，跟教练说一声。"
ORDER_NOTE = "今天按这个顺序讲：第 {order} 题。"
MOVED_NOTE = "{coach}把第 {number} 题放到第 {at} 个讲：{reason}"
EXPLAINED_NOTE = "第 {number} 题讲完了。"
SKIPPED_NOTE = "第 {number} 题先跳过。"
DONE_NOTE = "这份卷子讲完了。"
# 讲评里要讲的：卷面上没拿到分的，和没能判断对错的。全对的不讲。
MARKS = ("wrong", "blank", "partial", "none")
# 讲评一道题估几分钟：排进“今日”的量里用。
MINUTES_EACH = 3
OPEN_STEPS = ("order", "greet")
GREET_STEPS = ("greet",)
# 一道题讲到哪了：讲过、跳过，还是讲了一半会话就结束了。
EXPLAINED, SKIPPED, LEFT = "explained", "skipped", "left"


# ---------- 讲评清单（纯计算） ----------


def targets(db: Session, paper: Paper) -> list[PaperItem]:
    """要讲的题，按卷面上的题序。讲过的不再讲。"""
    return [
        item
        for item in papers.items_of_paper(db, paper)
        if item.mark in MARKS and not item.reviewed
    ]


def order_by_code(items: list[PaperItem], taught: set[str] | None) -> list[PaperItem]:
    """系统排的讲评次序：没做和做错的在前，部分对的后，没能判断的最后；
    考到学校还没讲到的知识点的在前；占分多的在前；最后按卷面上的题序。

    taught 是学过的知识点；家长没说过讲到哪了就是 None，这时不区分讲没讲过。
    """
    lost = {"wrong": 0, "blank": 0, "partial": 1}

    def key(item: PaperItem) -> tuple:
        new = bool(item.kp_ids) and taught is not None and not set(item.kp_ids) & taught
        return (lost.get(item.mark, 2), not new, -(item.score_full or 0), item.position)

    return sorted(items, key=key)


def listing(db: Session, items: list[PaperItem], pack) -> str:
    """给教练看的讲评清单：一道题一行。"""
    lines = []
    for at, item in enumerate(items, 1):
        names = "、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids) or "没挂知识点"
        score = f"，满分 {item.score_full:g} 分" if item.score_full else ""
        error = f"，错因{pack.error_type_name(item.error_type)}" if item.error_type else ""
        head = " ".join(item.stem.split())[:40]
        lines.append(
            f"第 {at} 个：第 {item.number} 题（{papers.MARK_WORDS[item.mark]}{score}，"
            f"{names}{error}）{head}"
        )
    return "\n".join(lines)


def by_order(code: list[PaperItem], numbers: list[str]) -> list[PaperItem]:
    """把教练写的题号次序换回卷子上的题。题号有重复时按清单里先出现的算。"""
    left, ordered = list(code), []
    for number in numbers:
        item = next(row for row in left if row.number == number)
        left.remove(item)
        ordered.append(item)
    return ordered


def order_of(db: Session, practice: PracticeSession) -> list[int]:
    """这次讲评的清单：卷面上的题的编号，按讲评的次序。开讲时记在对话里，见 open_paper。"""
    for turn in list_turns(db, practice):
        order = (turn.meta or {}).get("order")
        if order:
            return list(order)
    return []


def outcome(db: Session, item: SessionItem) -> str:
    """卷子上的一道题讲到哪了：讲过、跳过，还是讲了一半会话就结束了。"""
    for turn in reversed(turns_of_item(db, item.id)):
        if turn.speaker == Speaker.SYSTEM and (turn.meta or {}).get("outcome"):
            return turn.meta["outcome"]
    return LEFT


def state_of(db: Session, item: SessionItem) -> str:
    """讲完之后的一道题算什么：讲完了、跳过了、讲了一半，还是等于没讲。"""
    result = outcome(db, item)
    # 会话半路结束时刚翻到、他还没开口的题：等于没讲。
    if result == LEFT and not coach.talked(db, item):
        return "pending"
    return result


def progress_of(db: Session, practice: PracticeSession) -> dict:
    """这次讲评进行到哪了：清单、每道题的状态，给界面看。"""
    current = items_of(db, practice)[-1] if items_of(db, practice) else None
    states = {item.paper_item_id: item for item in items_of(db, practice) if item.paper_item_id}
    paper = papers.get_paper(db, practice.paper_id)
    rows = []
    for paper_item_id in order_of(db, practice):
        session_item = states.get(paper_item_id)
        if session_item is None:
            state = "pending"
        elif session_item is current and practice.status != SessionStatus.ENDED:
            state = "current"
        else:
            state = state_of(db, session_item)
        rows.append({"paper_item_id": paper_item_id, "state": state})
    numbers = {item.id: item.number for item in papers.items_of_paper(db, paper)}
    for row in rows:
        row["number"] = numbers.get(row["paper_item_id"], "")
    finished = sum(1 for row in rows if row["state"] in (EXPLAINED, SKIPPED))
    return {
        "paper_id": practice.paper_id,
        "title": practice.title,
        # 讲到第几道：讲完的道数，加上正讲着的这一道。
        "index": finished + int(any(row["state"] == "current" for row in rows)),
        "left": sum(1 for row in rows if row["state"] == "pending"),
        "list": rows,
    }


# ---------- 会话里的一步 ----------


def add_paper_item(db: Session, practice: PracticeSession, paper_item: PaperItem) -> SessionItem:
    """把卷子上的一道题放进会话。题目和参考解答是现成的，不用出，放进来就能讲。"""
    item = add_item(
        db,
        practice,
        source=MODE,
        kp_ids=list(paper_item.kp_ids),
        tier=paper_item.tier,
        stem=papers.question_text(
            {
                "stem": paper_item.stem,
                "options": list(paper_item.options),
                "figure_note": paper_item.figure_note,
            }
        ),
        figure_note=paper_item.figure_note,
        solution_steps=list(paper_item.solution_steps),
        final_answer=paper_item.final_answer,
        key_idea=paper_item.key_idea,
        paper_item_id=paper_item.id,
        status=ItemStatus.READY,
    )
    return item


async def open_paper(
    runtime: Runtime, db: Session, practice: PracticeSession, run
) -> CoachStep | None:
    """开始讲评一份卷子：定清单、记进对话，请教练开讲第一道。

    清单先由代码排，再请教练调换。教练调换得了次序，调换不了有哪些题；对不上就按代码排的讲。
    """
    done = step_outputs(db, run)
    paper = papers.get_paper(db, practice.paper_id)
    assert paper is not None
    student = db.get(Student, practice.student_id)
    if "order" not in done:
        if not order_of(db, practice):
            code = order_by_code(
                targets(db, paper), progress.taught_kps(db, student, subject=paper.subject)
            )
            pack = load_subject_pack(practice.subject)
            outcome_ = await invoke(
                runtime.provider,
                review_order_request(
                    pack,
                    coach_name=student.coach_name,
                    student_name=student.nickname or student.name,
                    grade_label=grade_label(student.grade),
                    listing=listing(db, code, pack),
                ),
                student_id=practice.student_id,
                session_id=practice.id,
                log=runtime.log,
                fallback=Fallback(ReviewOrder(order=[]), "教练没有定讲评次序，按系统排的讲"),
                sleep=runtime.sleep,
            )
            numbers, reasons, changes = check_review_order(
                outcome_.value, numbers=[item.number for item in code]
            )
            ordered = by_order(code, numbers)
            outcome_.finalise(ReviewOrder(order=numbers), changes)
            ids = [item.id for item in ordered]
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=ORDER_NOTE.format(order="、".join(numbers)),
                meta={"order": ids},
            )
            for item in code:
                if item.number in reasons:
                    add_turn(
                        db,
                        practice,
                        speaker=Speaker.SYSTEM,
                        kind=TurnKind.NOTE,
                        text=MOVED_NOTE.format(
                            coach=student.coach_name,
                            number=item.number,
                            at=numbers.index(item.number) + 1,
                            reason=reasons[item.number],
                        ),
                    )
            add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=OPEN_NOTE)
        finish_step(db, run, "order", {"order": order_of(db, practice)})
        done["order"] = {"order": order_of(db, practice)}
    items = items_of(db, practice)
    if not items:
        first = db.get(PaperItem, order_of(db, practice)[0])
        add_paper_item(db, practice, first)
    if "greet" not in done:
        step = await greet(runtime, db, practice)
        finish_step(db, run, "greet", {})
        return step
    return None


async def greet(runtime: Runtime, db: Session, practice: PracticeSession) -> CoachStep:
    """换到卷子上的下一道题：请教练开讲。"""
    return await coach.turn(
        runtime,
        db,
        practice,
        item=items_of(db, practice)[-1],
        coaching=CoachInput(default_next="continue_problem", just_started=True),
    )


async def next_paper(
    runtime: Runtime, db: Session, practice: PracticeSession, run
) -> CoachStep | None:
    """换到卷子上的下一道题以后：请教练开讲。"""
    step = await greet(runtime, db, practice)
    finish_step(db, run, "greet", {})
    return step


def settle(db: Session, practice: PracticeSession) -> dict:
    """讲评收尾：讲过的、跳过的题在卷子上记成“讲过”；讲了一半会话就结束的那道不算，下次接着讲。

    讲评时他说过的思路记在这道错题上，以后出变式题、再讲到它时用得上。
    """
    explained = skipped = left = 0
    for item in items_of(db, practice):
        if item.paper_item_id is None:
            continue
        paper_item = db.get(PaperItem, item.paper_item_id)
        if paper_item is None:
            continue
        result = outcome(db, item)
        explained += int(result == EXPLAINED)
        skipped += int(result == SKIPPED)
        # 讲了一半：他说过思路、教练讲了一半会话就结束了。刚翻到、他还没开口的不算。
        left += int(result == LEFT and coach.talked(db, item))
        # 讲过的、跳过的都记成讲过；没讲完的（刚翻到的、讲了一半的），下次接着讲。
        paper_item.reviewed = result in (EXPLAINED, SKIPPED)
        mistake = mistakes.of_paper_item(db, paper_item.id)
        said = next(
            (
                turn.text
                for turn in turns_of_item(db, item.id)
                if turn.speaker == Speaker.STUDENT and turn.kind == TurnKind.MESSAGE
            ),
            "",
        )
        if mistake is not None and said:
            mistake.note = f"讲评时他说：{said[:200]}"
    db.commit()
    return {"explained": explained, "skipped": skipped, "left": left}
