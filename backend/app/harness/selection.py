"""选题：今天先练什么。全部由代码按记录来排，不问模型。

次序是定的：到期的错题复习 → 最近的报告点名的重点 → 正在学的那一章 → 学过但上次没做出来的
→ 学过但练得少的 → 其余学过的。
难度按学生模型来（现在练第几档），不超过这个知识点在这个年级的最高档。
学校没讲过的章不主动出题；家长没说过讲到哪了，就只排练过的和报告点名的。
每一条都带一句理由，孩子看得出为什么是它。
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import KnowledgePoint, Mistake, Report, Student, StudentKpState
from app.harness import mistakes, progress, student_model
from app.harness import subjects as subject_book
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack, stage_for_grade

# 一道复习题、一个知识点练一次，大概各要几分钟。只用来估今天的量够不够。
REVIEW_MINUTES = 4
PRACTICE_MINUTES = 10
# 一次练习最多排几件事：再多了孩子也做不完。
MAX_ENTRIES = 4
# 报告点名的重点管多久。过了这么久，以练习记录为准。
FOCUS_DAYS = 30
# 一个知识点练够几次，就不算“还在摸底”。
CALIBRATION_ATTEMPTS = 2
# 多久没练算“有一阵没练了”。
RUSTY_DAYS = 14


# 哪几种报告会点名“先补这里”，以及在理由里怎么称呼它。
FOCUS_REPORTS = {
    "baseline": "上一份报告",
    "exam": "上一份报告",
    "gap": "补漏诊断",
    "weekly": "上一份周报",
    "bridge": "学年衔接",
}
# 学年衔接点名的重点管得久一些：暑假里升的年级，开学以后还要算数。
BRIDGE_DAYS = 120


def focus_of_report(db: Session, student: Student, *, subject: str) -> list[tuple[str, str]]:
    """最近三十天里各份报告点名的知识点（起点、考后、补漏诊断、周报），新的报告在前。
    学年衔接报告管 BRIDGE_DAYS 天。

    同一个知识点被几份报告点过，只算一次，理由照最新的那份说。
    报告出了以后连着做对了两回的，这个重点已经补上了，更早的报告也不再看它。
    """
    reports = db.scalars(
        select(Report)
        .where(
            Report.student_id == student.id,
            # 周报把各科写在一起，记的是“all”：它点名的重点，哪一科都算数。
            Report.subject.in_((subject, "all")),
            Report.kind.in_(FOCUS_REPORTS),
            # 先按管得最久的那种取回来，每一种各看各的期限。
            Report.created_at >= utcnow() - timedelta(days=BRIDGE_DAYS),
        )
        .order_by(Report.id.desc())
    ).all()
    focus: list[tuple[str, str]] = []
    seen: set[str] = set()
    now = utcnow()
    for report in reports:
        days = BRIDGE_DAYS if report.kind == "bridge" else FOCUS_DAYS
        if report.created_at < now - timedelta(days=days):
            continue
        source = FOCUS_REPORTS[report.kind]
        for conclusion in report.conclusions or []:
            kp_id = conclusion.get("kp_id")
            if not kp_id or not conclusion.get("focus") or kp_id in seen:
                continue
            if kb.get_kp(db, kp_id) is None:
                continue
            state = db.scalars(
                select(StudentKpState).where(
                    StudentKpState.student_id == student.id, StudentKpState.kp_id == kp_id
                )
            ).first()
            seen.add(kp_id)
            if state is not None and state.streak >= 2:
                continue
            status = conclusion.get("status")
            reason = {
                "shaky": f"{source}说这里还不稳",
                "missing": f"{source}说这里还不会",
            }.get(status, f"{source}点名要练的")
            focus.append((kp_id, reason))
    return focus


def practice_order(db: Session, student: Student, *, subject: str) -> list[tuple[str, str]]:
    """今天可以练的知识点，该先练谁的排在前面。每一条带着一句理由。"""
    states = {
        row.kp_id: row
        for row in db.scalars(
            select(StudentKpState).where(StudentKpState.student_id == student.id)
        ).all()
    }
    points = {
        kp.id: kp
        for kp in db.scalars(select(KnowledgePoint).where(KnowledgePoint.subject == subject)).all()
    }

    def attempts(kp_id: str) -> int:
        state = states.get(kp_id)
        return state.attempts if state is not None else 0

    def why(kp_id: str, where: str) -> str:
        state = states.get(kp_id)
        count = attempts(kp_id)
        if count == 0:
            return f"{where}，还没练过：先做一题，看看从第几档合适"
        if count < CALIBRATION_ATTEMPTS:
            return f"{where}，练得还少：再做一题摸摸底"
        if state.streak == 0:
            return f"{where}，上次在这里没做出来"
        idle = state.last_practised_at is None or state.last_practised_at < utcnow() - timedelta(
            days=RUSTY_DAYS
        )
        return f"{where}，有一阵没练了" if idle else where

    # 讲得越近的越靠前：先按年级，再按课本顺序，都是从后往前。
    def recent_first(kp_id: str) -> tuple[int, str]:
        point = points[kp_id]
        return point.grade, kp_id

    taught = progress.taught_kps(db, student, subject=subject)
    if taught is None:
        # 家长没说过讲到哪了：只排练过的知识点，没讲过的章不能乱推。
        tried = [kp_id for kp_id in states if attempts(kp_id) > 0 and kp_id in points]
        latest_first = sorted(tried, key=recent_first, reverse=True)
        return [(kp_id, why(kp_id, "以前练过")) for kp_id in latest_first]

    current = [
        kp_id for kp_id in progress.current_kps(db, student, subject=subject) if kp_id in taught
    ]
    weak: list[tuple[str, str]] = []
    thin: list[tuple[str, str]] = []
    rest: list[tuple[str, str]] = []
    for kp_id in sorted(taught, key=recent_first, reverse=True):
        if kp_id in current or kp_id not in points:
            continue
        count = attempts(kp_id)
        if count < CALIBRATION_ATTEMPTS:
            thin.append((kp_id, why(kp_id, "学过了")))
        elif states[kp_id].streak == 0:
            weak.append((kp_id, why(kp_id, "学过了")))
        else:
            rest.append((kp_id, why(kp_id, "学过了")))

    ordered = [(kp_id, why(kp_id, "正在学这一章")) for kp_id in current]
    # 上次没做出来的，掌握度最低的先来；其余的，最久没练的在前。
    ordered += sorted(weak, key=lambda pair: states[pair[0]].rating)
    ordered += thin
    ordered += sorted(
        rest,
        key=lambda pair: (
            states[pair[0]].last_practised_at is not None,
            states[pair[0]].last_practised_at,
        ),
    )
    return ordered


def candidates(
    db: Session,
    student: Student,
    *,
    subject: str | None = None,
    subjects: list[str] | None = None,
) -> list[tuple[str, str]]:
    """可以练的知识点，该先练谁的排在前面，每条带着一句理由。同一个知识点只留最靠前的理由。

    说了 subject 就只看这一科。不说就是这个孩子学的每一科，各科轮着来；
    说了 subjects，就按这个次序（排在前面的科先取）。
    """
    if subject is not None:
        return _in_subject(db, student, subject)
    lists = [
        _in_subject(db, student, subject_id)
        for subject_id in subjects or subject_book.of_student(db, student)
    ]
    reasons = {kp_id: reason for rows in lists for kp_id, reason in rows}
    order = interleave([[kp_id for kp_id, _ in rows] for rows in lists])
    return [(kp_id, reasons[kp_id]) for kp_id in order]


def _in_subject(db: Session, student: Student, subject: str) -> list[tuple[str, str]]:
    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for kp_id, reason in focus_of_report(db, student, subject=subject) + practice_order(
        db, student, subject=subject
    ):
        if kp_id not in seen:
            seen.add(kp_id)
            ordered.append((kp_id, reason))
    return ordered


def interleave(lists: list[list[str]]) -> list[str]:
    """几份名单轮着各取一个，合成一份，重复的只留第一次。哪一科都不会被挤到最后。"""
    merged: list[str] = []
    seen: set[str] = set()
    for at in range(max((len(items) for items in lists), default=0)):
        for items in lists:
            if at < len(items) and items[at] not in seen:
                seen.add(items[at])
                merged.append(items[at])
    return merged


def review_entry(db: Session, due: list, *, subject: str = "") -> dict:
    """到期的复习排成一条。知识点名字里常带着顿号，所以只说第一个，再说一共几个。"""
    names: list[str] = []
    for review in due:
        mistake = db.get(Mistake, review.mistake_id)
        for kp_id in mistake.kp_ids if mistake is not None else []:
            if kp_id not in names:
                names.append(kp_id)
    first = kb.kp_name(db, names[0]) if names else ""
    scope = f"等 {len(names)} 个知识点" if len(names) > 1 else ""
    return {
        "kind": "review",
        "title": f"复习 {len(due)} 道到期的错题",
        "reason": f"到期了：{first}{scope}以前做错过，换个样子再做一遍" if first else "到期了",
        "minutes": REVIEW_MINUTES * min(len(due), mistakes.REVIEW_BATCH),
        "count": len(due),
        "kp_ids": names,
        "subject": subject,
    }


def practice_entry(db: Session, student: Student, kp_id: str, reason: str = "") -> dict:
    """练一个知识点排成一条：档位按学生模型来，不超过年级最高档。档位的名字照这个知识点
    所属的学科包说。"""
    tier = student_model.tier_for(
        db, student_id=student.id, kp_id=kp_id, tier_cap=kb.tier_cap(db, kp_id, student.grade)
    )
    name = kb.kp_name(db, kp_id)
    subject = subject_book.of_kp(db, kp_id)
    return {
        "kind": "practice",
        "kp_id": kp_id,
        "kp_name": name,
        "title": f"练{name}",
        "reason": reason,
        "tier": tier,
        "tier_name": load_subject_pack(subject).tier_name(tier),
        "minutes": PRACTICE_MINUTES,
        "subject": subject,
    }


def plan(
    db: Session, student: Student, *, subjects: list[str] | None = None, minutes: int | None = None
) -> dict:
    """今天先练什么。minutes 是今天大概有多少分钟；不说就按这个学段一次练习的上限算。

    subjects 是今天排哪几科、哪一科排在前面；不说就是这个孩子学的每一科。
    到期的复习一科一条，全排在最前面；练习轮着各科取一个。
    """
    subjects = subjects or subject_book.of_student(db, student)
    budget = minutes or stage_for_grade(student.grade).session_minutes.max
    entries: list[dict] = []
    due_count = 0
    for subject in subjects:
        due = mistakes.due(db, student.id, subject=subject)
        if due:
            due_count += len(due)
            entries.append(review_entry(db, due, subject=subject))
    taken: set[str] = set()
    for kp_id, reason in candidates(db, student, subjects=subjects):
        if len(entries) >= MAX_ENTRIES or kp_id in taken:
            break
        taken.add(kp_id)
        entries.append(practice_entry(db, student, kp_id, reason))
    # 今天的量不够就少排一件，至少留一件。
    while len(entries) > 1 and sum(entry["minutes"] for entry in entries) > budget:
        entries.pop()

    # 家长没说过讲到哪了：界面除了这句话，还要给出“去标一下”的入口。
    missing = [
        subject for subject in subjects if progress.load(db, student, subject=subject) is None
    ]
    needs_progress = bool(missing)
    note = ""
    if missing:
        if len(missing) == len(subjects):
            where = ""  # 一科都没标：和以前只学数学时说的是同一句话
        else:
            where = "、".join(subject_book.name(subject) for subject in missing)
        note = f"还不知道学校{where}讲到哪了。标一下讲到哪几章，这里才会推荐正在学的内容。"
    elif not entries:
        note = "今天没有特别要练的。挑一个想练的就行。"
    return {
        "day": dates.today().isoformat(),
        "minutes": budget,
        "estimated": sum(entry["minutes"] for entry in entries),
        "due_reviews": due_count,
        "entries": entries,
        "note": note,
        "needs_progress": needs_progress,
        "subjects": list(subjects),
        "progress_missing": missing,
    }
