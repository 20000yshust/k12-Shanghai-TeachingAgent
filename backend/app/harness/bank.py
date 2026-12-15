# 作者: Niles Yang，商用必究
"""题库：一道题哪个孩子能用。

题库里的题分三种来路：公共的（谁都能用）；为一个孩子录进来、给他出的，他开着“题目贡献到公共库”，
别的孩子也能练到；开关关着，只留在他自己的题库里。
开关是当场看的，所以家长把开关关上，以前贡献出去的题立刻就只剩他自己能用。
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.db.models import Question, Student

MAX_TAGS = 8  # 一道题最多挂几个标签
TAG_LENGTH = 20  # 一个标签最长几个字


def _sharing():
    return select(Student.id).where(Student.share_questions.is_(True))


def visible(student_id: int):
    """这个孩子能用的题：公共的、他自己的、别的开着开关的孩子贡献的。用在查询的条件里。"""
    return or_(
        Question.owner_id.is_(None),
        Question.owner_id == student_id,
        Question.owner_id.in_(_sharing()),
    )


def public():
    """谁都能用的题：公共的，和开着开关的孩子贡献的。"""
    return or_(Question.owner_id.is_(None), Question.owner_id.in_(_sharing()))


def private():
    """只留在某个孩子自己题库里的题：有主人，而且主人没开开关。"""
    return and_(Question.owner_id.is_not(None), Question.owner_id.not_in(_sharing()))


def usable(question: Question, db: Session, student_id: int) -> bool:
    """题库里已经有的一道题，这个孩子能不能用。"""
    if question.owner_id is None or question.owner_id == student_id:
        return True
    owner = db.get(Student, question.owner_id)
    return owner is not None and owner.share_questions


def shared_by(question: Question, db: Session) -> bool:
    """这道题是不是除了主人谁都能用。"""
    owner = db.get(Student, question.owner_id) if question.owner_id is not None else None
    return question.owner_id is None or bool(owner is not None and owner.share_questions)


def clean_tags(tags: list[str]) -> list[str]:
    """标签去掉首尾的空白，空的不要，重复的只留一个，先后照写的来。"""
    kept: list[str] = []
    for tag in tags:
        text = tag.strip()
        if text and text not in kept:
            kept.append(text)
    return kept


def tally(db: Session) -> dict:
    """题库总览，只数在用的题：公共的、贡献出来的、只留在自己题库里的各有多少，标签各有多少道。"""
    owners = {student.id: student for student in db.scalars(select(Student)).all()}
    counts: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    tags: Counter[str] = Counter()
    mine: dict[int, Counter[str]] = {}
    for question in db.scalars(select(Question).where(Question.status == "active")).all():
        owner = owners.get(question.owner_id) if question.owner_id is not None else None
        if owner is None:
            kind = "public"
        elif owner.share_questions:
            kind = "shared"
        else:
            kind = "private"
        counts[kind] += 1
        sources[question.source] += 1
        if owner is not None:
            mine.setdefault(question.owner_id, Counter())[kind] += 1
        for tag in question.tags or []:
            tags[tag] += 1
    return {
        "public": counts["public"],
        "shared": counts["shared"],
        "private": counts["private"],
        "sources": dict(sorted(sources.items())),
        "owners": [
            {
                "id": owner_id,
                "name": owners[owner_id].name,
                "share_questions": owners[owner_id].share_questions,
                "shared": mine[owner_id]["shared"],
                "private": mine[owner_id]["private"],
            }
            for owner_id in sorted(mine)
        ],
        "tags": [{"tag": tag, "count": count} for tag, count in tags.most_common()],
    }
