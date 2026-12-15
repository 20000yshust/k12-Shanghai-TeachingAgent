# 作者: Niles Yang，商用必究
"""学校讲到哪了：家长说本年级哪几章学过了、哪一章正在学。

选题和排计划只在这里面挑知识点；起点报告里“学过多少”也从这里算。
以前各年级的知识点都算学过，不用家长标。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KnowledgePoint, KpGradeRequirement, Student, StudentKpState, StudyProgress
from app.grades import grade_label
from app.harness import mistakes
from app.harness import subjects as subject_book
from app.kb import store as kb

TAUGHT = "taught"
CURRENT = "current"
STATES = (TAUGHT, CURRENT)
STATE_WORDS = {TAUGHT: "学过了", CURRENT: "正在学"}


class ProgressError(Exception):
    """这个“讲到哪了”存不了。话是给家长看的。"""


def load(db: Session, student: Student, *, subject: str = "math") -> StudyProgress | None:
    """这个孩子这个年级这一科的进度。没说过就是 None。"""
    return db.scalars(
        select(StudyProgress).where(
            StudyProgress.student_id == student.id,
            StudyProgress.subject == subject,
            StudyProgress.grade == student.grade,
        )
    ).first()


def chapters(db: Session, student: Student, *, subject: str = "math") -> list[dict]:
    """本年级的章，按课本顺序，每一章带着它现在的状态。没标过的章状态是空串。"""
    row = load(db, student, subject=subject)
    states = dict(row.chapter_states) if row is not None else {}
    return [
        {**chapter, "state": states.get(chapter["key"], "")}
        for chapter in kb.chapters_for_grade(db, student.grade, subject=subject)
    ]


def set_progress(
    db: Session,
    student: Student,
    *,
    subject: str = "math",
    states: dict[str, str],
    note: str = "",
) -> StudyProgress:
    """家长说了讲到哪了。认不出的章、同时有两章“正在学”都不收。"""
    known = kb.chapters_for_grade(db, student.grade, subject=subject)
    if not known:
        raise ProgressError("知识地图里还没有这个年级的章，先去“知识地图”载入")
    keys = {chapter["key"] for chapter in known}
    clean = {key: state for key, state in states.items() if state in STATES}
    unknown = [key for key in clean if key not in keys]
    if unknown:
        raise ProgressError(f"“{unknown[0]}”不是这个年级的章")
    if sum(1 for state in clean.values() if state == CURRENT) > 1:
        raise ProgressError("只能有一章是“正在学”，另一章改成“学过了”")
    row = load(db, student, subject=subject)
    if row is None:
        row = StudyProgress(student_id=student.id, subject=subject, grade=student.grade)
    row.chapter_states = clean
    row.note = note.strip()[:300]
    marked = [chapter for chapter in known if chapter["key"] in clean]
    row.upto_kp_id = marked[-1]["kps"][-1].id if marked else ""
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def taught_kps(db: Session, student: Student, *, subject: str = "math") -> set[str] | None:
    """学过的知识点编号。以前各年级的都算；本年级只算标成“学过了”“正在学”的章。

    家长还没说过讲到哪了：返回 None。调用方自己决定是当作都可能学过，还是先去问。
    """
    row = load(db, student, subject=subject)
    if row is None:
        return None
    return _taught(db, student, row=row, subject=subject)


def _taught(db: Session, student: Student, *, row: StudyProgress, subject: str) -> set[str]:
    mine = {
        kp.id
        for chapter in kb.chapters_for_grade(db, student.grade, subject=subject)
        if chapter["key"] in row.chapter_states
        for kp in chapter["kps"]
    }
    earlier = db.scalars(
        select(KnowledgePoint.id).where(
            KnowledgePoint.subject == subject, KnowledgePoint.grade < student.grade
        )
    ).all()
    return mine | set(earlier)


def current_kps(db: Session, student: Student, *, subject: str = "math") -> list[str]:
    """正在学的那一章里的知识点：眼下的重点。"""
    row = load(db, student, subject=subject)
    if row is None:
        return []
    return [
        kp.id
        for chapter in kb.chapters_for_grade(db, student.grade, subject=subject)
        if row.chapter_states.get(chapter["key"]) == CURRENT
        for kp in chapter["kps"]
    ]


def view(db: Session, student: Student, *, subject: str = "math") -> dict:
    """给界面看的进度：每一章的状态，本年级学过了多少个知识点。"""
    row = load(db, student, subject=subject)
    listed = chapters(db, student, subject=subject)
    grade_taught = sum(len(chapter["kps"]) for chapter in listed if chapter["state"] in STATES)
    return {
        "subject": subject,
        "grade": student.grade,
        "set": row is not None,
        "note": row.note if row is not None else "",
        "upto_kp_id": row.upto_kp_id if row is not None else "",
        "upto_name": kb.kp_name(db, row.upto_kp_id) if row is not None and row.upto_kp_id else "",
        "chapters": [
            {
                "key": chapter["key"],
                "label": chapter["label"],
                "number": chapter["number"],
                "name": chapter["name"],
                "state": chapter["state"],
                "state_word": STATE_WORDS.get(chapter["state"], ""),
                "kp_count": len(chapter["kps"]),
            }
            for chapter in listed
        ],
        # 本年级一共多少个知识点，其中学校讲到过多少个。
        "grade_kps": sum(len(chapter["kps"]) for chapter in listed),
        "grade_taught_kps": grade_taught,
        # 连以前各年级一起算，学过多少个。
        "taught_kps": len(_taught(db, student, row=row, subject=subject)) if row is not None else 0,
    }


# 成长路线图上，一个知识点现在到哪一步了。
ROAD_WORDS = {
    "untaught": "还没学到",
    "gap": "学过，还没练过",
    "solid": "稳",
    "working": "在练",
    "weak": "上次没做出来",
    "unknown": "没说过讲到哪",
}
CHAPTER_WORDS = {"taught": "学过了", "current": "正在学"}


def _road_status(state: StudentKpState | None) -> str:
    if state is None or state.attempts == 0:
        return "gap"
    if state.streak >= 2:
        return "solid"
    return "working" if state.streak == 1 else "weak"


def roadmap(db: Session, student: Student, *, subject: str = "math") -> dict:
    """成长路线图：本年级每一章、每个知识点现在到哪一步了。全由代码按记录标。

    稳不稳看练习记录（连着做对两回是稳），学校讲没讲看家长标的进度。以前各年级的只给几个数。
    """
    states = {
        row.kp_id: row
        for row in db.scalars(
            select(StudentKpState).where(StudentKpState.student_id == student.id)
        ).all()
    }
    open_mistakes: dict[str, int] = {}
    for mistake in mistakes.open_of(db, student.id):
        for kp_id in mistake.kp_ids:
            open_mistakes[kp_id] = open_mistakes.get(kp_id, 0) + 1
    taught = taught_kps(db, student, subject=subject)
    requirements = {
        row.kp_id: row
        for row in db.scalars(
            select(KpGradeRequirement).where(KpGradeRequirement.grade == student.grade)
        ).all()
    }
    chapters_out = []
    counts: dict[str, int] = {}
    for chapter in chapters(db, student, subject=subject):
        points = []
        for kp in chapter["kps"]:
            state = states.get(kp.id)
            if taught is None and (state is None or state.attempts == 0):
                status = "unknown"
            elif taught is not None and kp.id not in taught:
                status = "untaught"
            else:
                status = _road_status(state)
            counts[status] = counts.get(status, 0) + 1
            required = requirements.get(kp.id)
            points.append(
                {
                    "id": kp.id,
                    "name": kp.name,
                    "level": required.requirement if required else "",
                    "tier_cap": required.tier_cap if required else None,
                    "status": status,
                    "status_word": ROAD_WORDS[status],
                    # 练过的才说档位；没练过的不编一个。
                    "tier": state.tier if state is not None and state.attempts else None,
                    "attempts": state.attempts if state is not None else 0,
                    "correct": state.correct if state is not None else 0,
                    "mistakes": open_mistakes.get(kp.id, 0),
                }
            )
        chapters_out.append(
            {
                "key": chapter["key"],
                "label": chapter["label"],
                "number": chapter["number"],
                "name": chapter["name"],
                "state": chapter["state"],
                "state_word": CHAPTER_WORDS.get(chapter["state"], "还没讲"),
                "points": points,
            }
        )
    earlier = []
    # 这一科以前各年级里有知识点的：物理八年级才有，六年级就不列了。
    opened = sorted(subject_book.grades(db).get(subject, set()))
    for grade in (grade for grade in opened if grade < student.grade):
        ids = [kp.id for kp in kb.kps_for_grade(db, grade, subject=subject)]
        earlier.append(
            {
                "grade": grade,
                "grade_label": grade_label(grade),
                "kps": len(ids),
                "practised": sum(1 for kp_id in ids if kp_id in states and states[kp_id].attempts),
                "solid": sum(1 for kp_id in ids if kp_id in states and states[kp_id].streak >= 2),
            }
        )
    return {
        "subject": subject,
        "grade": student.grade,
        "grade_label": grade_label(student.grade),
        "progress_set": taught is not None,
        "words": ROAD_WORDS,
        "counts": counts,
        "chapters": chapters_out,
        "earlier_grades": earlier,
    }
