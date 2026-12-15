# 作者: Niles Yang，商用必究
"""读知识库。载入和校验见 loader。"""

from __future__ import annotations

import re
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KnowledgePoint, KpGradeRequirement, KpPrerequisite
from app.grades import grade_name


def get_kp(db: Session, kp_id: str) -> KnowledgePoint | None:
    return db.get(KnowledgePoint, kp_id) if kp_id else None


def kp_name(db: Session, kp_id: str) -> str:
    kp = get_kp(db, kp_id)
    return kp.name if kp else kp_id


# 课本顺序就是编号顺序：编号里章的那一段是这一章在年级里排第几（不是课本上的章号），
# 英语每册都从 Unit 1 开始、语文两册的单元号也一样，按章号排会把两册穿插起来。
# position 只是章内顺序，按它排会把各章的第一个知识点排到一起。


def by_textbook(kps: Iterable[KnowledgePoint]) -> list[KnowledgePoint]:
    """按年级、再按课本顺序排好。"""
    return sorted(kps, key=lambda kp: (kp.grade, kp.id))


def kps_for_grade(db: Session, grade: int, *, subject: str = "math") -> list[KnowledgePoint]:
    """某个年级的全部知识点，按课本顺序。"""
    return by_textbook(
        db.scalars(
            select(KnowledgePoint).where(
                KnowledgePoint.subject == subject, KnowledgePoint.grade == grade
            )
        ).all()
    )


def catalogue(db: Session, grade: int, *, subject: str = "math") -> list[tuple[str, str]]:
    """给标注员看的清单：本年级和上一个年级的知识点，(编号, 名称)。"""
    rows = db.scalars(
        select(KnowledgePoint).where(
            KnowledgePoint.subject == subject, KnowledgePoint.grade.in_([grade, grade - 1])
        )
    ).all()
    return [(kp.id, kp.name) for kp in by_textbook(rows)]


def requirement(db: Session, kp_id: str, grade: int) -> KpGradeRequirement | None:
    return db.get(KpGradeRequirement, (kp_id, grade))


def tier_cap(db: Session, kp_id: str, grade: int) -> int | None:
    row = requirement(db, kp_id, grade)
    return row.tier_cap if row else None


def prerequisites(db: Session, kp_id: str) -> list[KnowledgePoint]:
    """学 kp_id 之前该先会的知识点。"""
    rows = db.scalars(
        select(KnowledgePoint)
        .join(KpPrerequisite, KpPrerequisite.prerequisite_id == KnowledgePoint.id)
        .where(KpPrerequisite.kp_id == kp_id)
    ).all()
    return list(rows)


def follows(db: Session, kp_id: str) -> list[KnowledgePoint]:
    """学完 kp_id 才往下学的知识点：把它列成先修的那些，按课本顺序。"""
    rows = db.scalars(
        select(KnowledgePoint)
        .join(KpPrerequisite, KpPrerequisite.kp_id == KnowledgePoint.id)
        .where(KpPrerequisite.prerequisite_id == kp_id)
    ).all()
    return by_textbook(rows)


def next_in_chapter(db: Session, kp_id: str) -> KnowledgePoint | None:
    """同一章里，课本顺序上紧接着的那一个。已经是这一章的最后一个就是 None。"""
    kp = get_kp(db, kp_id)
    if kp is None:
        return None
    points = [
        point
        for point in kps_for_grade(db, kp.grade, subject=kp.subject)
        if point.chapter == kp.chapter
    ]
    ids = [point.id for point in points]
    return points[ids.index(kp_id) + 1] if kp_id in ids and kp_id != ids[-1] else None


def catalogue_upto(db: Session, grade: int, *, subject: str = "math") -> list[tuple[str, str]]:
    """给标注员读卷时用的清单：这个年级和它之前各年级的知识点，(编号, 名称)。

    试卷常常考到以前学的内容，所以比 catalogue 宽。本年级的排在前面；以前年级的名称后面带上年级。
    """
    rows = db.scalars(
        select(KnowledgePoint).where(
            KnowledgePoint.subject == subject, KnowledgePoint.grade <= grade
        )
    ).all()
    # 年级从近到远，同一年级里照课本顺序。
    rows = sorted(by_textbook(rows), key=lambda kp: -kp.grade)
    return [
        (kp.id, kp.name if kp.grade == grade else f"{kp.name}（{grade_name(kp.grade)}）")
        for kp in rows
    ]


def kps_in_order(db: Session, grade: int, *, subject: str = "math") -> list[KnowledgePoint]:
    """某个年级的全部知识点，按课本顺序。"""
    return kps_for_grade(db, grade, subject=subject)


# 章名：“第 3 章 …”或者（语文、英语）“第 3 单元 …”。
# 一个年级里章号没接着排的（英语每册都从 Unit 1 开始），前面还有册名：“八年级上册 第 1 单元 …”。
CHAPTER_LABEL = re.compile(r"^(?P<volume>.+ )?第 (?P<number>\d+) (?:章|单元) (?P<name>.+)$")


def _chapter(chapter: str) -> re.Match | None:
    return CHAPTER_LABEL.match(chapter.strip()) if "第 " in chapter else None


def chapter_number(chapter: str) -> int:
    found = _chapter(chapter)
    return int(found["number"]) if found else 0


def chapter_name(chapter: str) -> str:
    """章名本身：去掉“第 3 章”“第 3 单元”，也去掉前面的册名。"""
    found = _chapter(chapter)
    return found["name"] if found else chapter


def chapter_volume(chapter: str) -> str:
    """这一章在哪一册。章名里没写的（数学）是空串。"""
    found = _chapter(chapter)
    return found["volume"].strip() if found and found["volume"] else ""


def chapters_for_grade(db: Session, grade: int, *, subject: str = "math") -> list[dict]:
    """某个年级的章，按课本顺序。每一章带着它的知识点（章内顺序）。

    key 是知识点上记的章名（“第 3 章 …”“第 3 单元 …”），家长标“讲到哪了”时用它指哪一章。
    次序照编号排：一个年级里章号会重新从一开始（英语每册都从 Unit 1 开始），按章号排会两册穿插；
    物理高二的章号还会回头（第 12 章后面是第 1 章）。
    """
    found: dict[str, dict] = {}
    for kp in kps_in_order(db, grade, subject=subject):
        chapter = found.get(kp.chapter)
        if chapter is None:
            chapter = {
                "key": kp.chapter,
                "label": kp.chapter,
                "number": chapter_number(kp.chapter),
                "name": chapter_name(kp.chapter),
                "volume": chapter_volume(kp.chapter),
                "kps": [],
            }
            found[kp.chapter] = chapter
        chapter["kps"].append(kp)
    return list(found.values())
