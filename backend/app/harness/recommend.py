"""推荐员：从拓展库里给孩子挑课外内容。

探索时为一个话题挑；一周挑一次。每条都带推荐理由、知识点和授权标签，链接只能出自家长的白名单。
库里没有合适的就直说，不硬凑。代码先按知识点筛出候选，模型只在候选里挑。
"""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.roles import recommendation_request
from app.agents.schemas import Recommendation as Proposal
from app.db.models import (
    ExploreTopic,
    ExtensionItem,
    MemoryItem,
    MemoryKind,
    Recommendation,
    Student,
)
from app.grades import grade_label
from app.harness import extensions, guards, progress
from app.harness import subjects as subject_book
from app.harness.invoke import Fallback, invoke
from app.harness.runtime import Runtime
from app.harness.text import bigrams
from app.kb import store as kb

SHORTLIST = 6  # 代码先筛出这么多候选给模型
NEAR = 0.15  # 标题和摘要跟话题有多像才进候选
STATUS_WORDS = {"pending": "还没看", "opened": "点开过", "dismissed": "不感兴趣"}


def interests(db: Session, student_id: int) -> list[str]:
    """兴趣画像里记下的：他在探索里对什么着迷。新的在前。"""
    rows = db.scalars(
        select(MemoryItem)
        .where(
            MemoryItem.student_id == student_id,
            MemoryItem.kind == MemoryKind.INTEREST,
            MemoryItem.hidden_at.is_(None),
        )
        .order_by(MemoryItem.id.desc())
    ).all()
    return [row.text for row in rows][:8]


def notes(db: Session, student: Student, *, topic: str = "", subject: str = "") -> str:
    """推荐员知道的学生情况：年级、正在学什么、对什么着迷、这次想知道什么。

    说了 subject（为探索里的一个话题挑）就只说这一科正在学什么；不说就这个孩子学的每一科都说。
    """
    lines = [f"{grade_label(student.grade)}的学生。"]
    learned = [subject] if subject else subject_book.of_student(db, student)
    current = []
    for subject_id in learned:
        learning = progress.current_kps(db, student, subject=subject_id)
        names = [kb.kp_name(db, kp_id) for kp_id in learning]
        if names:
            where = f"{subject_book.name(subject_id)}：" if len(learned) > 1 else ""
            current.append(f"{where}{'、'.join(names[:6])}")
    if current:
        lines.append("正在学：" + "；".join(current))
    liked = interests(db, student.id)
    if liked:
        lines.append("他最近的兴趣：" + "；".join(liked))
    elif topic:
        lines.append("以前没有记下过他的兴趣，这可能是他第一次来探索。")
    if topic:
        lines.append(f"这次他想知道：{topic}")
    return "\n".join(lines)


def _likeness(row: ExtensionItem, words: set[str]) -> float:
    """一条材料的标题和摘要，盖住了这个话题的多少成分。"""
    if not words:
        return 0.0
    return len(bigrams(f"{row.title} {row.summary}") & words) / len(words)


# 问句里的套话，不算“讲的是同一件事”的证据：“为什么”“什么”哪个问题里都有。
# 实测“为什么 0 的阶乘等于 1”就是这样和《圆周率为什么算不尽》对上了。
QUESTION_WORDS = re.compile(
    r"为什么|是什么|是多少|什么|怎么|怎样|如何|到底|是否|请问|能不能|会不会|有没有|[的吗呢啊吧把是的了]"
)


def topic_words(hint: str) -> set[str]:
    """一个话题里实打实的成分：去掉问句的套话以后的二元组。"""
    return bigrams(QUESTION_WORDS.sub(" ", hint.lower())) if hint else set()


def shortlist(
    db: Session,
    *,
    kp_ids: list[str] = (),
    hint: str = "",
    exclude: tuple[int, ...] = (),
    strict: bool = False,
) -> list[ExtensionItem]:
    """代码先筛候选：挂的知识点对得上的；不够的话，再看标题和摘要像不像这个话题。

    strict 是为一个具体的问题挑（探索的时候）：光挂同一个知识点不算，
    标题和摘要还得和这个问题沾得上。“实数的概念”这样的知识点太大，
    只凭它推荐，会把不相干的材料硬塞给孩子。
    """
    rows = [row for row in extensions.approved(db) if row.id not in exclude]
    wanted = set(kp_ids)
    hit = [row for row in rows if wanted & set(row.kp_ids)]
    words = topic_words(hint)
    if strict:
        hit = [row for row in hit if _likeness(row, words) >= NEAR]
    if len(hit) < SHORTLIST and words:
        near = sorted(
            (row for row in rows if row not in hit), key=lambda row: -_likeness(row, words)
        )
        hit += [row for row in near if _likeness(row, words) >= NEAR]
    return hit[:SHORTLIST]


def listing(db: Session, rows: list[ExtensionItem]) -> str:
    """给推荐员看的候选：一条一行，前面是库里的编号。"""
    lines = []
    for row in rows:
        names = "、".join(kb.kp_name(db, kp_id) for kp_id in row.kp_ids) or "没挂知识点"
        lines.append(
            f"{row.id}：{row.title}（{extensions.KIND_WORDS.get(row.kind, row.kind)}，{names}，"
            f"授权：{row.license_tag or '没登记'}）{row.summary or '（还没写摘要）'}"
        )
    return "\n".join(lines)


def _pick(db: Session, row: ExtensionItem, reason: str) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "url": row.url,
        "reason": reason,
        "kp_ids": list(row.kp_ids),
        "license_tag": row.license_tag,
        "opened": False,
    }


async def pick(
    runtime: Runtime,
    db: Session,
    *,
    student: Student,
    session_id: int | None,
    hint: str,
    kp_ids: list[str] = (),
    exclude: tuple[int, ...] = (),
    rows: list[ExtensionItem] | None = None,
    strict: bool = False,
    subject: str = "",
) -> list[dict]:
    """请推荐员在候选里挑。候选是空的就不叫模型：库里没有合适的，直说。

    rows 是调用方已经筛好的候选；不给就按知识点和话题现筛（strict 见 shortlist）。
    subject 是这次为哪一科挑：提示词照这一科的学科包取。
    """
    rows = (
        rows
        if rows is not None
        else shortlist(db, kp_ids=kp_ids, hint=hint, exclude=exclude, strict=strict)
    )
    if not rows:
        return []
    outcome = await invoke(
        runtime.provider,
        recommendation_request(
            subject_book.pack(subject or subject_book.of_student(db, student)[0]),
            student_notes=notes(db, student, topic=hint, subject=subject),
            catalogue=listing(db, rows),
        ),
        student_id=student.id,
        session_id=session_id,
        log=runtime.log,
        fallback=Fallback(
            Proposal(items=[], note="推荐员没回上来，这次不推荐"), "推荐员没回上来，这次不推荐"
        ),
        sleep=runtime.sleep,
    )
    final, changes = guards.check_recommendation(outcome.value, library=rows)
    outcome.finalise(final, changes)
    by_id = {row.id: row for row in rows}
    # 链接再验一遍：给孩子的只能出自白名单。
    return [
        _pick(db, by_id[item.id], item.reason)
        for item in final.items
        if extensions.allowed(db, by_id[item.id].url)
    ]


async def for_topic(
    runtime: Runtime, db: Session, *, student: Student, topic: ExploreTopic
) -> list[dict]:
    return await pick(
        runtime,
        db,
        student=student,
        session_id=topic.session_id,
        hint=topic.question,
        kp_ids=list(topic.kp_ids),
        subject=topic.subject,
        # 为一个具体的问题挑：只凭同一个知识点不够。
        strict=True,
    )


def week_row(db: Session, student_id: int, week_start: date) -> Recommendation | None:
    return db.scalars(
        select(Recommendation).where(
            Recommendation.student_id == student_id,
            Recommendation.week_start == week_start.isoformat(),
        )
    ).first()


def recommended_before(db: Session, student_id: int) -> tuple[int, ...]:
    """以前推荐过的材料的编号：挑过的不再挑。"""
    ids: set[int] = set()
    for row in db.scalars(
        select(Recommendation).where(Recommendation.student_id == student_id)
    ).all():
        ids.update(item.get("id") for item in row.items or [] if item.get("id"))
    return tuple(ids)


def week_candidates(db: Session, student: Student) -> list[ExtensionItem]:
    """这一周可以给他挑的候选：学校讲过的知识点对得上的（这个孩子学的每一科），或者和他记下的
    兴趣像的；挑过的不再挑。"""
    taught: set[str] = set()
    for subject in subject_book.of_student(db, student):
        taught |= progress.taught_kps(db, student, subject=subject) or set()
    return shortlist(
        db,
        kp_ids=sorted(taught),
        hint=" ".join(interests(db, student.id)),
        exclude=recommended_before(db, student.id),
    )


async def for_week(runtime: Runtime, db: Session, *, student_id: int, week_start: date) -> None:
    """这一周的课外推荐。一周只挑一次，挑过的材料不再挑；库里实在没有合适的，也记一笔，不反复问。"""
    student = db.get(Student, student_id)
    if student is None or week_row(db, student_id, week_start) is not None:
        return
    picks = await pick(
        runtime,
        db,
        student=student,
        session_id=None,
        hint=" ".join(interests(db, student_id)),
        rows=week_candidates(db, student),
    )
    note = (
        "" if picks else "拓展库里暂时没有和你的学习、兴趣对得上的材料。让家长在“拓展库”里加一些。"
    )
    db.add(
        Recommendation(
            student_id=student_id,
            week_start=week_start.isoformat(),
            items=picks,
            status="pending" if picks else "dismissed",
            feedback=note,
        )
    )
    db.commit()


def _shown(db: Session, row: Recommendation) -> dict:
    return {
        "id": row.id,
        "week_start": row.week_start,
        "status": row.status,
        "status_word": STATUS_WORDS.get(row.status, row.status),
        "feedback": row.feedback,
        # 站点被移出白名单的，这一条不再给孩子看。
        "items": [item for item in row.items or [] if extensions.allowed(db, item.get("url", ""))],
    }


def week_view(db: Session, student_id: int, week_start: date) -> dict | None:
    row = week_row(db, student_id, week_start)
    return _shown(db, row) if row is not None else None


def open_item(db: Session, row: Recommendation, index: int) -> str:
    """孩子点开一条：记一笔，给出链接。链接不在白名单里的给不出去。"""
    items = [item for item in row.items or [] if extensions.allowed(db, item.get("url", ""))]
    if not 0 <= index < len(items):
        raise extensions.ExtensionError("没有这一条推荐")
    item = items[index]
    fresh = [dict(entry) for entry in row.items or []]
    for entry in fresh:
        if entry.get("id") == item.get("id"):
            entry["opened"] = True
    row.items = fresh
    row.status = "opened"
    library = db.get(ExtensionItem, item.get("id") or 0)
    if library is not None:
        library.times_opened += 1
    db.commit()
    return item["url"]


def dismiss(db: Session, row: Recommendation, *, note: str = "") -> None:
    row.status = "dismissed"
    row.feedback = note.strip()[:200]
    db.commit()


# 正在为哪些孩子挑这一周的推荐。一个孩子一周只挑一次，别重复叫模型。
_in_flight: set[tuple[int, str]] = set()


def in_flight(student_id: int, week_start: date) -> bool:
    return (student_id, week_start.isoformat()) in _in_flight


async def ensure_week(runtime: Runtime, db: Session, *, student_id: int, week_start: date) -> None:
    key = (student_id, week_start.isoformat())
    if key in _in_flight:
        return
    _in_flight.add(key)
    try:
        await for_week(runtime, db, student_id=student_id, week_start=week_start)
    finally:
        _in_flight.discard(key)
