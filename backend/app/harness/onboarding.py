# 作者: Niles Yang，商用必究
"""初始化：一个孩子从建档到拿到起点报告，走到了哪一步。

四步：建档 → 学校讲到哪了 → 录一份做过的卷子 → 起点报告。每一步都能单独做，这里只把它们串起来看。
进度和能力都是从记录里算出来的，不另存一份。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Paper, PaperStatus, Report, ReportKind, Student, StudentKpState
from app.harness import progress
from app.harness import subjects as subject_book
from app.harness.papers import items_of_paper, papers_of
from app.kb import store as kb

# 四步的次序和名字。界面的进度条照这个画。
STEPS = (
    ("profile", "建档"),
    ("progress", "学校讲到哪了"),
    ("paper", "录一份做过的卷子"),
    ("report", "起点报告"),
)


def answered_paper(db: Session, student: Student, *, subject: str = "") -> Paper | None:
    """录进来的卷子里最新的一份有作答的。空白卷（只有题、没人做过）不算。
    说了 subject 就只看这一科的。"""
    for paper in papers_of(db, student.id):
        if subject and paper.subject != subject:
            continue
        if paper.status != PaperStatus.READY:
            continue
        if any(item.mark != "blank" for item in items_of_paper(db, paper)):
            return paper
    return None


def baseline_report(db: Session, student: Student, *, subject: str = "") -> Report | None:
    """这个孩子最早的起点报告。说了 subject 就只看这一科的。"""
    query = select(Report).where(
        Report.student_id == student.id, Report.kind == ReportKind.BASELINE
    )
    if subject:
        query = query.where(Report.subject == subject)
    return db.scalars(query.order_by(Report.id)).first()


def ability(db: Session, student: Student, *, subject: str = "") -> list[dict]:
    """有作答记录的知识点：现在练第几档、掌握得怎么样。练得好的排在前面。
    说了 subject 就只列这一科的知识点。档位的名字照这个知识点所属的学科说。"""
    rows = db.scalars(
        select(StudentKpState)
        .where(StudentKpState.student_id == student.id, StudentKpState.attempts > 0)
        .order_by(StudentKpState.tier.desc(), StudentKpState.kp_id)
    ).all()
    found = []
    for row in rows:
        owner = subject_book.of_kp(db, row.kp_id)
        if subject and owner != subject:
            continue
        found.append(
            {
                "kp_id": row.kp_id,
                "kp_name": kb.kp_name(db, row.kp_id),
                "subject": owner,
                "subject_name": subject_book.name(owner),
                "tier": row.tier,
                "tier_name": subject_book.pack(owner).tier_name(row.tier),
                "rating": round(row.rating, 2),
                "attempts": row.attempts,
                "correct": row.correct,
            }
        )
    return found


def subject_steps(db: Session, student: Student) -> list[dict]:
    """这个孩子学的每一科，初始化的后三步各自做没做（建档哪一科都一样，不列）。"""
    return [
        {
            "id": subject,
            "name": subject_book.name(subject),
            "progress": progress.load(db, student, subject=subject) is not None,
            "paper": answered_paper(db, student, subject=subject) is not None,
            "report": baseline_report(db, student, subject=subject) is not None,
        }
        for subject in subject_book.of_student(db, student)
    ]


def summary(db: Session, student: Student) -> dict:
    """初始化一共做到哪了：各科的后三步加在一起，建档只算一次。给家长总览用。"""
    each = subject_steps(db, student)
    steps = [key for key, _ in STEPS if key != "profile"]
    titles = dict(STEPS)
    done = 1 + sum(1 for row in each for key in steps if row[key])
    next_step, next_subject = "", ""
    for row in each:
        missing = [key for key in steps if not row[key]]
        if missing:
            lead = f"{row['name']}：" if len(each) > 1 else ""
            next_step = lead + titles[missing[0]]
            next_subject = row["id"]
            break
    # next_subject：下一步是哪一科的，界面好直接带着学科去初始化页。
    return {"done": done, "next": next_step, "next_subject": next_subject}


def view(db: Session, student: Student, *, subject: str = "") -> dict:
    """初始化做到哪一步了，每一步现在是什么样。

    一科一份：说了 subject 就是这一科的，不说就是孩子学的第一科。
    subjects 里是每一科各自做到哪了。
    """
    learned = subject_book.of_student(db, student)
    if not subject:
        subject = learned[0]
    if subject not in learned:
        raise ValueError("这个孩子不学这一科")
    where = progress.view(db, student, subject=subject)
    answered = answered_paper(db, student, subject=subject)
    report = baseline_report(db, student, subject=subject)
    mine = [paper for paper in papers_of(db, student.id) if paper.subject == subject]
    latest = mine[0] if mine else None
    done = {
        "profile": True,
        "progress": where["set"],
        "paper": answered is not None,
        "report": report is not None,
    }
    # 第一个没做完的步骤就是接下来要做的；都做完了就停在最后一步。
    current = next((key for key, _ in STEPS if not done[key]), STEPS[-1][0])
    # 起点报告那一步只列这一科有记录的知识点。
    skills = ability(db, student, subject=subject)
    return {
        "student_id": student.id,
        "state": student.onboarding_state,
        "subject": subject,
        "subject_name": subject_book.name(subject),
        "steps": [
            {"key": key, "title": title, "done": done[key], "current": key == current}
            for key, title in STEPS
        ],
        "subjects": subject_steps(db, student),
        "progress": where,
        "paper": (
            {"id": latest.id, "title": latest.title, "status": latest.status} if latest else None
        ),
        "answered": answered is not None,
        "report": {"id": report.id, "title": report.title} if report else None,
        # 推断出来的进度和能力：讲过多少、眼下在学什么、每个有记录的知识点从第几档练。
        "inference": {
            "grade_kps": where["grade_kps"],
            "grade_taught_kps": where["grade_taught_kps"],
            "taught_kps": where["taught_kps"],
            "current": [
                chapter["name"]
                for chapter in where["chapters"]
                if chapter["state"] == progress.CURRENT
            ],
            "ability": skills,
            "top_tier": max((entry["tier"] for entry in skills), default=0),
            "focus": [
                conclusion["kp_id"]
                for conclusion in (report.conclusions if report else [])
                if conclusion.get("focus")
            ],
        }
        if report is not None
        else None,
    }


def finish(db: Session, student: Student) -> None:
    """家长说初始化做完了。起点定位过的才算正常在用。"""
    if student.onboarding_state == "calibrated":
        student.onboarding_state = "active"
        db.commit()
