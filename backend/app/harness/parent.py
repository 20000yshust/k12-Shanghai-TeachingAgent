"""家长总览：两个孩子各自练得怎么样、有什么在等着家长。

都是现成函数的汇总，数字从记录里数出来，不调模型。和“今日”“周计划”取数是同一套，数对得上。
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    PaperStatus,
    PracticeSession,
    Report,
    ReportKind,
    SessionStatus,
    Student,
    WeeklyPlanStatus,
)
from app.grades import grade_label, grade_name
from app.harness import (
    bank,
    mistakes,
    onboarding,
    paper_review,
    papers,
    planning,
    promotion,
    store,
    weekly,
)
from app.harness import subjects as subject_book
from app.schemas import iso_z

CONFIRM_WORDS = {
    "work_read": "有一张作答的确认卡，等你或孩子看一眼",
    "question_read": "有一道题读出来等孩子确认",
    "grading": "有一道题要人判断对错",
}


def waiting_on(db: Session, student: Student, day: date) -> list[dict]:
    """等着家长的事。卷子和确认卡卡着孩子的流程，排在前面；周计划的草案不卡谁，排在后面。"""
    todo = []
    for paper in papers.papers_of(db, student.id):
        if paper.status == PaperStatus.CONFIRMING:
            title = paper.title or "这份卷子"
            todo.append(
                {
                    "kind": "paper",
                    "id": paper.id,
                    "text": f"《{title}》读好了，等你对着卷面核对",
                    # 哪一科的卷子：五科的卷子混在一起，话前面带上。
                    "subject_name": subject_book.name(paper.subject),
                    "to": f"/papers/{paper.id}",
                }
            )
    for card in store.list_confirmations(db, student_id=student.id, status="pending"):
        if card.session_id is None:
            continue  # 卷子的确认卡：上面“等你核对”那一条说的就是它
        todo.append(
            {
                "kind": "confirmation",
                "id": card.id,
                "text": CONFIRM_WORDS.get(card.kind, "有一张确认卡等着处理"),
                "to": f"/practice/{card.session_id}",
            }
        )
    week = planning.weekly_of(db, student.id, dates.week_start(day))
    if week is not None and week.status == WeeklyPlanStatus.DRAFT:
        todo.append(
            {
                "kind": "week",
                "id": week.id,
                "text": "这一周的计划还是草案，等你定了才算数",
                "to": "/week",
            }
        )
    # 新学年：期末考完到开学以后一阵，提醒家长升年级。不卡谁，排在最后。
    if promotion.reminding(student, today=day):
        todo.append(
            {
                "kind": "promotion",
                "id": student.id,
                "text": f"新学年到了，可以升到{grade_name(student.grade + 1)}了",
                "to": "/students",
            }
        )
    return todo


def child_view(db: Session, student: Student, day: date, owned: dict) -> dict:
    """一个孩子的一栏。owned 是题库总览里属于他的那一行。"""
    # 初始化做到哪了：这个孩子学的每一科合在一起。
    setup = onboarding.summary(db, student)
    limit = planning.daily_limit(student)
    used = planning.used_on(db, student, day)
    plan = planning.plan_of(db, student.id, day)
    today = {
        "planned": plan is not None,
        "done": 0,
        "total": 0,
        "status_word": "",
        "used": used,
        "left": max(limit - used, 0),
        "limit": limit,
    }
    if plan is not None:
        shown = planning.day_view(db, student, plan)
        today.update(done=shown["done"], total=shown["total"], status_word=shown["status_word"])

    monday = dates.week_start(day)
    facts = weekly.week_facts(db, student, monday)
    week = planning.weekly_of(db, student.id, monday)
    report = db.scalars(
        select(Report)
        .where(Report.student_id == student.id, Report.kind == ReportKind.WEEKLY)
        .order_by(Report.period_start.desc(), Report.id.desc())
    ).first()
    to_review = []
    for paper in papers.papers_of(db, student.id):
        if paper.status == PaperStatus.READY:
            left = len(paper_review.targets(db, paper))
            if left:
                to_review.append(
                    {
                        "paper_id": paper.id,
                        "title": paper.title,
                        "subject_name": subject_book.name(paper.subject),
                        "left": left,
                    }
                )
    running = db.scalars(
        select(PracticeSession)
        .where(
            PracticeSession.student_id == student.id,
            PracticeSession.status != SessionStatus.ENDED,
        )
        .order_by(PracticeSession.id.desc())
    ).first()
    last = db.scalars(
        select(PracticeSession)
        .where(
            PracticeSession.student_id == student.id,
            PracticeSession.status == SessionStatus.ENDED,
            PracticeSession.ended_at.is_not(None),
        )
        .order_by(PracticeSession.ended_at.desc())
    ).first()
    return {
        "id": student.id,
        "name": student.name,
        "nickname": student.nickname,
        "grade": student.grade,
        "grade_label": grade_label(student.grade),
        "coach_name": student.coach_name,
        "avatar": student.avatar,
        "theme_color": student.theme_color,
        "onboarding_state": student.onboarding_state,
        # 要不要提醒家长升年级：升到几年级、现在是不是提醒的时候。
        "promotion": {
            "to_grade": student.grade + 1 if promotion.can_promote(student) else None,
            "due": promotion.reminding(student, today=day),
        },
        # 练哪几科，照名字说。
        "subjects": [subject_book.name(item) for item in subject_book.of_student(db, student)],
        # 每一科都做完了（next 是空的）就不提初始化。
        "setup": None if not setup["next"] else setup,
        "todo": waiting_on(db, student, day),
        "today": today,
        "week": None
        if facts is None
        else {
            "minutes": sum(facts["minutes"].values()),
            "sessions": len(facts["sessions"]),
            "days": len(facts["minutes"]),
            "planned": len(facts["planned"]),
            "done": sum(1 for entry in facts["planned"] if entry.get("done")),
        },
        "week_plan": None
        if week is None
        else {
            "id": week.id,
            "status": week.status,
            "status_word": planning.WEEK_WORDS.get(week.status, week.status),
        },
        "week_report": (
            {
                "id": report.id,
                "title": report.title,
                "period_start": report.period_start,
                "period_end": report.period_end,
            }
            if report is not None
            else None
        ),
        "mistakes": mistakes.counts(db, student.id),
        "to_review": to_review,
        "session": (
            {
                "id": running.id,
                "mode": running.mode,
                "kind_word": planning.KIND_WORDS.get(running.mode, "练习"),
            }
            if running is not None
            else None
        ),
        "last_practised": iso_z(last.ended_at) if last is not None else None,
        "share_questions": student.share_questions,
        "questions": {"shared": owned["shared"], "private": owned["private"]},
    }


def overview(db: Session, *, day: date | None = None) -> dict:
    """两个孩子（都在用的档案）各自的一栏。不说是哪一天就是今天。"""
    day = day or dates.today()
    owned = {row["id"]: row for row in bank.tally(db)["owners"]}
    students = db.scalars(
        select(Student).where(Student.archived_at.is_(None)).order_by(Student.id)
    ).all()
    empty = {"shared": 0, "private": 0}
    return {
        "day": day.isoformat(),
        "children": [
            child_view(db, student, day, owned.get(student.id, empty)) for student in students
        ],
    }
