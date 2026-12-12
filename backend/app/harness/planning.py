"""周期：今天练什么（每日计划）、这一周怎么排（周计划）、周末回头看（周复盘和家长周报）。

计划和数字都由代码按记录算。模型只在两处出手，而且都要过关卡：
学生和教练商量周计划时给出的改动，周末记忆管理员把一周的观察合并成结论。

日期一律按这台电脑所在的时区算（见 app.dates）。数据库里的时刻是不带时区的 UTC。
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, attributes

from app import dates
from app.db.models import (
    DailyPlan,
    ItemSource,
    Mistake,
    Paper,
    PaperItem,
    PaperStatus,
    PlanStatus,
    PracticeSession,
    Report,
    ReportKind,
    SessionStatus,
    Student,
    StudentKpState,
    WeeklyPlan,
    WeeklyPlanStatus,
)
from app.harness import combos, mistakes, paper_review, papers, progress, selection
from app.harness import subjects as subject_book
from app.harness.store import focus_kps
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import stage_for_grade

# 一周最多排几个知识点。
WEEK_FOCUS = 5
# 补漏诊断：学过但一次没测过的知识点至少有几个才排一次，隔多久最多排一次。
GAP_MIN = 3
GAP_EVERY_DAYS = 30
GAP_MINUTES = 12
GAP_REASON = "学校讲过，可练习里没做过、卷子上也没考过"
# 周计划的草案里，一次补漏诊断最多测几个知识点。
GAP_ITEMS = 5
# 和教练商量一次、家长调整一次，最多改几处。
MAX_CHANGES = 12
# 界面上给家长挑的、可以加进周计划的知识点。
TOPIC_CHOICES = 10
# 一周里的练习和诊断合称“学习”：一天最多排一项。复习不算，它看到期就做。
STUDY = ("practice", "diagnose")

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
PLAN_WORDS = {
    PlanStatus.ACTIVE: "还没做完",
    PlanStatus.DONE: "都做完了",
    PlanStatus.EXPIRED: "那天没做完",
}
WEEK_WORDS = {
    WeeklyPlanStatus.DRAFT: "草案，等家长定",
    WeeklyPlanStatus.CONFIRMED: "家长定了",
    WeeklyPlanStatus.CLOSED: "这一周过完了",
}
KIND_WORDS = {
    "review": "错题复习",
    "practice": "练习",
    "diagnose": "补漏诊断",
    "help": "解题辅导",
    "paper": "试卷讲评",
    "explore": "课外探索",
}
# 模型或家长说“哪一天”：日期、周三、今天、明天都认。
_DATE_WORD = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_WEEKDAY_WORD = re.compile(r"(?:星期|礼拜|周)([一二三四五六日天])")
WEEKDAY_INDEX = {word: index for index, word in enumerate("一二三四五六日")}
WEEKDAY_INDEX["天"] = 6
SOON_WORDS = (("大后天", 3), ("后天", 2), ("明天", 1), ("今天", 0))


# ---------- 时间 ----------


def local_moment(value: datetime) -> datetime:
    """数据库里的时刻（不带时区的 UTC）换成本地时间。"""
    return value.replace(tzinfo=UTC).astimezone()


def local_day(value: datetime) -> date:
    """数据库里的时刻换成本地日期：一次练习是哪一天结束的。"""
    return local_moment(value).date()


def daily_limit(student: Student) -> int:
    """一天最多练多少秒。孩子档案上设了就按它，没设按学段。"""
    stage = stage_for_grade(student.grade)
    return (student.daily_limit_minutes or stage.daily_limit_minutes) * 60


def used_on(db: Session, student: Student, day: date) -> int:
    """这一天练了多少秒：按收尾的时刻算，收了尾的练习才计时。"""
    start, end = dates.bounds_utc(day)
    used = db.scalar(
        select(func.sum(PracticeSession.elapsed_seconds)).where(
            PracticeSession.student_id == student.id,
            PracticeSession.status == SessionStatus.ENDED,
            PracticeSession.ended_at >= start,
            PracticeSession.ended_at < end,
        )
    )
    return int(used or 0)


def daily_left(db: Session, student: Student, day: date | None = None) -> int:
    """今天还能练多少秒。"""
    return daily_limit(student) - used_on(db, student, day or dates.today())


# ---------- 每日计划 ----------


def plan_of(db: Session, student_id: int, day: date) -> DailyPlan | None:
    return db.scalars(
        select(DailyPlan).where(
            DailyPlan.student_id == student_id, DailyPlan.day == day.isoformat()
        )
    ).first()


def expire_stale(db: Session, *, today: date | None = None) -> list[int]:
    """日子过了还没做完的每日计划标成过期。"""
    gone = (today or dates.today()).isoformat()
    rows = db.scalars(
        select(DailyPlan).where(DailyPlan.day < gone, DailyPlan.status == PlanStatus.ACTIVE)
    ).all()
    for plan in rows:
        plan.status = PlanStatus.EXPIRED
    db.commit()
    return [plan.id for plan in rows]


def catch_up_days(db: Session, *, today: date | None = None) -> dict:
    """应用打开时补上每日计划这一头：过日子的标成过期，再给每个孩子排好今天的。

    孩子没打开“今日”页的时候，计划也要在：练完了才记得到上面去。
    """
    expired = expire_stale(db, today=today)
    planned = [
        (student.id, ensure_day(db, student, day=today).id)
        for student in db.scalars(select(Student).where(Student.archived_at.is_(None))).all()
    ]
    return {"expired": expired, "planned": planned}


def settled_week(db: Session, student: Student, day: date) -> WeeklyPlan | None:
    """这一周家长定了的周计划。过完了的那一份也算：那一周是照它过的。"""
    return db.scalars(
        select(WeeklyPlan).where(
            WeeklyPlan.student_id == student.id,
            WeeklyPlan.week_start == dates.week_start(day).isoformat(),
            WeeklyPlan.status.in_((WeeklyPlanStatus.CONFIRMED, WeeklyPlanStatus.CLOSED)),
        )
    ).first()


def sessions_of(plan: WeeklyPlan | None) -> list[dict]:
    return list((plan.draft or {}).get("sessions") or []) if plan is not None else []


def scheduled(db: Session, student: Student, day: date) -> list[dict]:
    """家长定了的周计划里，这一天安排了什么（复习除外：复习只看到期不到期）。"""
    return [
        session
        for session in sessions_of(settled_week(db, student, day))
        if session.get("day") == day.isoformat() and session.get("kind") != "review"
    ]


def _gap_entry(kp_ids: list[str], reason: str, subject: str = "") -> dict:
    return {
        "kind": "diagnose",
        "title": "补漏诊断",
        "reason": reason,
        "minutes": GAP_MINUTES,
        "kp_ids": list(kp_ids),
        "subject": subject,
    }


def gap_session(db: Session, student: Student, *, due: bool, subject: str = "math") -> dict | None:
    """该做一次补漏诊断时，这一项长什么样：测哪几个知识点。不该做就是 None。一科一次。

    due 是外面先问过的 needs_gap：一次排计划里诊断该不该做只问一遍，前后的口径才一致。
    """
    if not due:
        return None
    gap = gap_targets(db, student, subject=subject)
    return {
        "kind": "diagnose",
        "kp_id": "",
        "kp_ids": gap,
        "count": len(gap),
        "minutes": GAP_MINUTES,
        "title": f"补漏诊断：{len(gap)} 个学过没测过的知识点",
        "reason": GAP_REASON,
        "subject": subject,
    }


def layout(db: Session, student: Student, day: date) -> dict:
    """这一天的计划怎么排：到期的复习在前（一科一条），然后是周计划里定下的；哪一科该补漏
    诊断了就排诊断；还有空，照 selection 的次序补。

    诊断不靠家长去定周计划：家长没定，它也照样按日子轮到。周计划把它排在这一周别的日子的，
    轮到那一天再排；做过诊断以后，周计划里排着的也不算数了。
    量和“今天建议”是同一个口径（这个学段一次练习的上限）。周计划里定下的不受这个量限制。
    数字都由代码算。每一条带着一句为什么。
    """
    # 哪一科打头按日子轮换：没定周计划的日子，不会总是同一科排在最前面。
    order = _rotate(subject_book.of_student(db, student), day)
    fresh = selection.plan(db, student, subjects=order)
    week_sessions = sessions_of(settled_week(db, student, day))
    week_sessions = [
        session
        for session in week_sessions
        if session.get("kind") != "diagnose"  # 这一科诊断做过了：周计划里排的不再算
        or needs_gap(db, student, subject=subject_of_session(db, session))
    ]
    entries = [entry for entry in fresh["entries"] if entry["kind"] == "review"]
    taken: set[str] = set()
    for session in week_sessions:
        if session.get("day") != day.isoformat() or session.get("kind") == "review":
            continue
        if session.get("kind") == "diagnose":
            entries.append(
                _gap_entry(
                    list(session.get("kp_ids") or []),
                    session.get("reason") or "周计划里排好的",
                    subject_of_session(db, session),
                )
            )
        elif session.get("kp_id") and session["kp_id"] not in taken:
            taken.add(session["kp_id"])
            entry = selection.practice_entry(
                db, student, session["kp_id"], session.get("reason", "")
            )
            # 周计划里写了这一天练多久，就按它，不按默认的十分钟。
            entry["minutes"] = session.get("minutes") or entry["minutes"]
            entries.append(entry)
    used = sum(entry["minutes"] for entry in entries)
    # 这一周周计划里已经排了哪几科的诊断：这一科今天不再另排一次。
    diagnosed = {
        subject_of_session(db, session)
        for session in week_sessions
        if session.get("kind") == "diagnose"
    }
    for subject in order:
        if subject in diagnosed or not needs_gap(db, student, subject=subject):
            continue
        gap = gap_session(db, student, due=True, subject=subject)
        if gap is not None and used + gap["minutes"] <= fresh["minutes"]:
            entries.append(_gap_entry(gap["kp_ids"], gap["reason"], subject))
            used += gap["minutes"]
    # 入库了还没讲完的卷子：卷子上有没拿到分的题，就排一条“讲评”。
    for entry in paper_entries(db, student):
        if used + entry["minutes"] > fresh["minutes"]:
            break
        entries.append(entry)
        used += entry["minutes"]
    for entry in fresh["entries"]:
        # 每件练习都是十分钟一件，后面的一定也放不下。
        if entry["kind"] != "review" and entry["kp_id"] not in taken:
            if used + entry["minutes"] > fresh["minutes"]:
                break
            taken.add(entry["kp_id"])
            entries.append(entry)
            used += entry["minutes"]
    return {"entries": entries, "note": fresh["note"]}


def subject_of_session(db: Session, session: dict) -> str:
    """周计划、每日计划里的一项是哪一科的。写了学科就照写的；没写（学科这一栏是后来才
    有的），就看它练的知识点。"""
    if session.get("subject"):
        return str(session["subject"])
    for kp_id in (session.get("kp_id"), *(session.get("kp_ids") or [])):
        if kp_id:
            return subject_book.of_kp(db, kp_id)
    return "math"


def _rotate(items: list[str], day: date) -> list[str]:
    """哪一科排在前面，按日子轮换。"""
    if not items:
        return items
    at = day.toordinal() % len(items)
    return items[at:] + items[:at]


def ensure_day(db: Session, student: Student, *, day: date | None = None) -> DailyPlan:
    """这一天的计划。还没有，就照眼下的记录排一份存下来。

    上面还没记过任何一次练习的，每次都照眼下的记录重排：早上排的那一份，到了下午可能已经不对
    （家长中午定了周计划，或者孩子自己先练了别的）。记过练习的不动，做过的要留在上面。
    """
    day = day or dates.today()
    plan = plan_of(db, student.id, day)
    if plan is not None and _touched(plan):
        # 今天的计划已经记过练习了，这会儿又入库了一份卷子：把“讲评”补在后面。
        _add_papers(db, student, plan)
        return plan
    fresh = layout(db, student, day)
    entries = [{**entry, "done": False, "session_ids": []} for entry in fresh["entries"]]
    if plan is None:
        plan = DailyPlan(student_id=student.id, day=day.isoformat())
        db.add(plan)
    plan.entries = entries
    plan.minutes = stage_for_grade(student.grade).session_minutes.max
    plan.note = fresh["note"]
    plan.status = PlanStatus.ACTIVE
    db.commit()
    db.refresh(plan)
    return plan


def paper_entries(db: Session, student: Student) -> list[dict]:
    """入库了、还有题没讲的卷子：一份一条。"""
    rows = []
    cap = stage_for_grade(student.grade).session_minutes.max
    for paper in db.scalars(
        select(Paper)
        .where(Paper.student_id == student.id, Paper.status == PaperStatus.READY)
        .order_by(Paper.id)
    ).all():
        todo = paper_review.targets(db, paper)
        if not todo:
            continue
        lost = sum(
            1 for item in papers.items_of_paper(db, paper) if item.mark in paper_review.MARKS
        )
        left = f"（还剩 {len(todo)} 道）" if len(todo) < lost else ""
        rows.append(
            {
                "kind": "paper",
                "paper_id": paper.id,
                "kp_id": "",
                "title": f"讲评《{paper.title}》{left}",
                "reason": f"卷子上有 {len(todo)} 道题没拿到分，一道一道讲",
                "minutes": min(paper_review.MINUTES_EACH * len(todo), cap),
                "subject": paper.subject,
            }
        )
    return rows


def _add_papers(db: Session, student: Student, plan: DailyPlan) -> None:
    # 计划外讲过一笔不算占着这条：那份卷子还剩题没讲，照样补一条“讲评”。
    have = {
        entry.get("paper_id")
        for entry in plan.entries or []
        if entry.get("paper_id") and entry["kind"] == "paper" and not entry.get("unplanned")
    }
    fresh = [entry for entry in paper_entries(db, student) if entry["paper_id"] not in have]
    if not fresh:
        return
    plan.entries = [
        *(deepcopy(plan.entries or [])),
        *({**entry, "done": False, "session_ids": []} for entry in fresh),
    ]
    attributes.flag_modified(plan, "entries")
    db.commit()


def _touched(plan: DailyPlan) -> bool:
    return any(entry.get("done") or entry.get("session_ids") for entry in plan.entries or [])


def _unplanned(db: Session, practice: PracticeSession, minutes: int) -> dict:
    """计划外的练习也记一笔：今天实际做了什么，回头看的时候对得上。"""
    kind = {"coach": "practice", "photo": "help"}.get(practice.mode, practice.mode)
    kps = focus_kps(practice)
    if len(kps) > 1:
        # 组合题：围着几个知识点练的，计划上没有对应的哪一条，记成自己搭的一次练习。
        return {
            "kind": kind,
            "title": combos.title(db, kps),
            "reason": "自己搭的组合题" if kind == "practice" else "计划外做的",
            "minutes": minutes,
            "kp_id": "",
            "kp_ids": list(kps),
            "done": True,
            "session_ids": [practice.id],
            "subject": practice.subject,
            # 不是排出来的，是孩子自己做的：算“照着计划做了多少”时不计。
            "unplanned": True,
        }
    if practice.mode == str(ItemSource.PHOTO):
        title = "解题辅导"
    elif practice.mode == str(ItemSource.REVIEW):
        title = "错题复习"
    elif practice.mode == "explore":
        title = f"探索：{practice.title}"
    elif practice.mode == "diagnose":
        title = KIND_WORDS["diagnose"]
    elif practice.mode == paper_review.MODE:
        title = f"讲评《{practice.title}》"
    else:
        title = f"练{kb.kp_name(db, practice.focus_kp_id)}" if practice.focus_kp_id else "一次练习"
    return {
        "kind": kind,
        "title": title,
        "reason": "自己挑的" if kind == "practice" else "计划外做的",
        "minutes": minutes,
        "kp_id": practice.focus_kp_id,
        "done": True,
        "session_ids": [practice.id],
        "subject": practice.subject,
        # 不是排出来的，是孩子自己做的：算“照着计划做了多少”时不计。
        "unplanned": True,
        # 讲评：说的是哪份卷子。
        **({"paper_id": practice.paper_id} if practice.paper_id else {}),
    }


def settle_session(db: Session, practice: PracticeSession) -> DailyPlan | None:
    """一次练习收尾了：在那天的那份计划上打勾。

    那天还没有计划（孩子没打开“今日”就先练了）：补排一份再记。不然他刚练完打开“今日”，
    看到的是一张没记他做过什么的计划。
    """
    day = local_day(practice.ended_at or utcnow())
    plan = plan_of(db, practice.student_id, day)
    if plan is None:
        student = db.get(Student, practice.student_id)
        if student is None:
            return None
        plan = ensure_day(db, student, day=day)
    # 存在库里的那一份不能就地改：改了它，写盘时新旧值看着一样，就不会存。
    entries = deepcopy(plan.entries or [])
    minutes = max(1, round((practice.elapsed_seconds or 0) / 60))
    if practice.mode == str(ItemSource.REVIEW):
        left = len(mistakes.due(db, practice.student_id, subject=practice.subject))
        for entry in entries:
            # 计划上的复习是一科一条：练的是哪一科，就在哪一科那一条上打勾。
            # 学科这一栏以前没有：空的对哪一科都算。
            if (
                entry["kind"] == "review"
                and not entry.get("done")
                and entry.get("subject", "") in ("", practice.subject)
            ):
                entry["left"] = left
                entry["done"] = left == 0
                entry["session_ids"] = [*entry.get("session_ids", []), practice.id]
                break
        else:
            entries.append(_unplanned(db, practice, minutes))
    else:
        # 组合题不对应计划上的哪一条“练某个知识点”：记成自己搭的一次，别把单练的那条打上勾。
        combo = len(focus_kps(practice)) > 1
        key = "diagnose" if practice.mode == "diagnose" else practice.focus_kp_id
        paper_id = practice.paper_id if practice.mode == paper_review.MODE else None
        for entry in entries:
            if entry.get("done") or entry["kind"] == "review":
                continue
            if paper_id is not None:
                # 讲评：卷子上没有要讲的题了才算做完；讲了一半下次接着讲。
                if entry["kind"] != "paper" or entry.get("paper_id") != paper_id:
                    continue
                paper = db.get(Paper, paper_id)
                entry["done"] = paper is None or not paper_review.targets(db, paper)
                if not entry["done"]:
                    left = len(paper_review.targets(db, paper)) if paper is not None else 0
                    entry["title"] = f"讲评《{practice.title}》（还剩 {left} 道）"
            elif (
                entry["kind"] in ("practice", "diagnose")
                and entry.get("subject", "") in ("", practice.subject)
                and (
                    (entry["kind"] == "diagnose" and key == "diagnose")
                    or (not combo and entry.get("kp_id") == key)
                )
            ):
                entry["done"] = True
            else:
                continue
            entry["session_ids"] = [*entry.get("session_ids", []), practice.id]
            break
        else:
            entries.append(_unplanned(db, practice, minutes))
    practice.plan_id = plan.id
    plan.entries = entries
    attributes.flag_modified(plan, "entries")
    plan.status = (
        PlanStatus.DONE
        if entries and all(entry.get("done") for entry in entries)
        else PlanStatus.ACTIVE
    )
    db.commit()
    return plan


def subject_of_entry(db: Session, entry: dict) -> str:
    """每日计划上一条是哪一科的。学科这一栏是后来才有的：没写的，看它练的知识点，
    再看讲的是哪份卷子、做过的那一次练习（探索不带知识点）；都看不出的就是空。"""
    for kp_id in (entry.get("kp_id"), *(entry.get("kp_ids") or [])):
        if kp_id:
            return subject_book.of_kp(db, kp_id)
    if entry.get("paper_id"):
        paper = db.get(Paper, entry["paper_id"])
        if paper is not None and paper.subject:
            return str(paper.subject)
    for session_id in entry.get("session_ids") or []:
        practice = db.get(PracticeSession, session_id)
        if practice is not None and practice.subject:
            return str(practice.subject)
    return ""


def day_view(db: Session, student: Student, plan: DailyPlan) -> dict:
    """一天的计划给界面看：每一条做没做、今天用了多久、还能练多久。"""
    day = dates.parse(plan.day)
    status = plan.status
    if status == PlanStatus.ACTIVE and day < dates.today():
        status = PlanStatus.EXPIRED
    entries = []
    for entry in plan.entries or []:
        view = dict(entry)
        # 以前存的计划没写学科：这里补上，页面上才知道这件事是哪一科的。
        if not view.get("subject"):
            view["subject"] = subject_of_entry(db, view)
        if view.get("kp_id"):
            view["kp_name"] = kb.kp_name(db, view["kp_id"])
        if view.get("subject"):
            view["subject_name"] = subject_book.name(str(view["subject"]))
        entries.append(view)
    done = [entry for entry in entries if entry.get("done")]
    return {
        "day": plan.day,
        "status": status,
        "status_word": PLAN_WORDS[status],
        "minutes": plan.minutes,
        "estimated": sum(entry.get("minutes", 0) for entry in entries),
        "due_reviews": len(mistakes.due(db, student.id, day=plan.day)),
        "entries": entries,
        "done": len(done),
        "total": len(entries),
        "note": plan.note,
        # 哪一科还没标“学校讲到哪了”。有一科没标，页面上就给出“去标一下”的入口。
        "progress_missing": [
            subject
            for subject in subject_book.of_student(db, student)
            if progress.load(db, student, subject=subject) is None
        ],
        "needs_progress": any(
            progress.load(db, student, subject=subject) is None
            for subject in subject_book.of_student(db, student)
        ),
        "used_today": used_on(db, student, day),
        "limit_today": daily_limit(student),
    }


# ---------- 补漏诊断：学过、但还没测过的知识点 ----------


def gap_targets(
    db: Session, student: Student, *, subject: str = "math", limit: int = GAP_ITEMS
) -> list[str]:
    """学校讲过、练习里一次没做过、卷子上也没考过的知识点。

    正在学的那一章要先会的排在最前（以前的漏洞会挡住眼下的新课），其余按课本倒着来，讲得越近越靠前。
    """
    taught = progress.taught_kps(db, student, subject=subject)
    if not taught:
        return []
    tried = set(
        db.scalars(
            select(StudentKpState.kp_id).where(
                StudentKpState.student_id == student.id, StudentKpState.attempts > 0
            )
        ).all()
    )
    on_papers = {
        kp_id
        for row in db.scalars(
            select(PaperItem.kp_ids).where(PaperItem.student_id == student.id)
        ).all()
        for kp_id in row or []
    }
    holes = sorted(taught - tried - on_papers, reverse=True)
    blocking = {
        earlier.id
        for kp_id in progress.current_kps(db, student, subject=subject)
        for earlier in kb.prerequisites(db, kp_id)
    }
    return sorted(holes, key=lambda kp_id: kp_id not in blocking)[:limit]


def needs_gap(db: Session, student: Student, *, subject: str = "math") -> bool:
    """这一科要不要排一次补漏诊断：这样的知识点够多，而且这一科最近没做过。"""
    if len(gap_targets(db, student, subject=subject)) < GAP_MIN:
        return False
    recent = db.scalars(
        select(Report.id)
        .where(
            Report.student_id == student.id,
            Report.subject == subject,
            Report.kind == ReportKind.GAP,
            Report.created_at >= utcnow() - timedelta(days=GAP_EVERY_DAYS),
        )
        .limit(1)
    ).first()
    return recent is None


# ---------- 周计划 ----------


def week_days(week_start: date) -> list[date]:
    return [dates.add_days(week_start, offset) for offset in range(7)]


def week_span_utc(week_start: date) -> tuple[datetime, datetime]:
    """这一周从什么时候到什么时候（不带时区的 UTC），用来和数据库里的时间戳比。"""
    return (
        dates.bounds_utc(week_start)[0],
        dates.bounds_utc(dates.add_days(week_start, 7))[0],
    )


def weekly_of(db: Session, student_id: int, week_start: date) -> WeeklyPlan | None:
    return db.scalars(
        select(WeeklyPlan).where(
            WeeklyPlan.student_id == student_id, WeeklyPlan.week_start == week_start.isoformat()
        )
    ).first()


def _spread(days: list[date], count: int) -> list[date]:
    """从这些日子里均匀挑 count 个：头尾都用到，一天最多一个。"""
    if count <= 0 or not days:
        return []
    if count == 1:
        return [days[len(days) // 2]]
    last = len(days) - 1
    picks = sorted({round(index * last / (count - 1)) for index in range(count)})
    return [days[index] for index in picks][:count]


def draft_week(
    db: Session, student: Student, week_start: date, *, today: date | None = None
) -> dict:
    """一周的草案，由代码排：错题哪天到期哪天复习（一科一条）；这个孩子学的每一科，
    要练的知识点轮着来，均匀摊在放得下的日子里；哪一科学过没测过的知识点多，就给那一科
    排一次补漏诊断。过去的日程不排。
    """
    today = today or dates.today()
    days = week_days(week_start)
    upcoming = [day for day in days if day >= today]
    stage = stage_for_grade(student.grade)
    limit = daily_limit(student) // 60
    sessions: list[dict] = []
    # 复习按（哪一天，哪一科）归成一条。
    reviews: dict[tuple[date, str], dict] = {}
    for review in mistakes.next_reviews(db, student.id):
        due = dates.parse(review.due_day)
        if due > days[-1]:
            continue
        day = max(due, today)  # 过了日子没做的，算在今天
        if day not in upcoming:
            continue
        mistake = db.get(Mistake, review.mistake_id)
        subject = mistake.subject if mistake is not None else ""
        entry = reviews.setdefault((day, subject), {"count": 0, "kp_ids": []})
        entry["count"] += 1
        for kp_id in mistake.kp_ids if mistake is not None else []:
            if kp_id not in entry["kp_ids"]:
                entry["kp_ids"].append(kp_id)
    for (day, subject), entry in sorted(reviews.items()):
        sessions.append(
            {
                "day": day.isoformat(),
                "kind": "review",
                "kp_id": "",
                "kp_ids": entry["kp_ids"],
                "count": entry["count"],
                "minutes": selection.REVIEW_MINUTES * min(entry["count"], mistakes.REVIEW_BATCH),
                "title": f"复习 {entry['count']} 道错题",
                "reason": "到期了",
                "subject": subject,
            }
        )

    def load_on(day: date) -> int:
        return sum(item["minutes"] for item in sessions if item["day"] == day.isoformat())

    def room(day: date) -> int:
        return limit - load_on(day)

    targets = [kp_id for kp_id, _ in selection.candidates(db, student)][:WEEK_FOCUS]
    for subject in subject_book.of_student(db, student):
        gap = gap_session(db, student, due=needs_gap(db, student, subject=subject), subject=subject)
        if gap is None:
            continue
        roomy = [
            day for day in upcoming if room(day) >= gap["minutes"] and not _study(sessions, day)
        ]
        if roomy:
            sessions.append({"day": roomy[0].isoformat(), **gap})
    # 诊断那天不再排练习：一天最多一项。
    free = [
        day
        for day in upcoming
        if room(day) >= stage.session_minutes.min and not _study(sessions, day)
    ]
    reasons = dict(selection.candidates(db, student))
    # 放得下的日子不够，这一周就少练几个：排不上的不写进重点。
    focus = list(zip(targets, _spread(free, len(targets)), strict=False))
    for kp_id, day in focus:
        minutes = min(stage.session_minutes.max, room(day))
        sessions.append(
            {
                "day": day.isoformat(),
                "kind": "practice",
                "kp_id": kp_id,
                "kp_ids": [kp_id],
                "minutes": minutes,
                "title": f"练{kb.kp_name(db, kp_id)}",
                "reason": reasons.get(kp_id, ""),
                "subject": subject_book.of_kp(db, kp_id),
            }
        )
    return summarise(db, sessions)


def summarise(db: Session, sessions: list[dict], *, note: str = "") -> dict:
    """一份周计划的草稿：目标、重点、日程、总时长。改过之后也照它重算，目标就不会和日程对不上。"""
    ordered = sorted(sessions, key=lambda item: (item["day"], item["kind"] != "review"))
    reviews = sum(item.get("count", 0) for item in ordered if item["kind"] == "review")
    gaps = sum(item.get("count", 0) for item in ordered if item["kind"] == "diagnose")
    focus = list(dict.fromkeys(item["kp_id"] for item in ordered if item["kind"] == "practice"))
    # 这一周练的不止一科：重点前面写上是哪一科的。
    taught_by = {kp_id: subject_book.of_kp(db, kp_id) for kp_id in focus}
    several = len(set(taught_by.values())) > 1
    names = [
        f"{subject_book.name(taught_by[kp_id])}·{kb.kp_name(db, kp_id)}"
        if several
        else kb.kp_name(db, kp_id)
        for kp_id in focus
    ]
    parts = []
    if reviews:
        parts.append(f"复习 {reviews} 道到期的错题")
    if gaps:
        parts.append(f"{gaps} 个知识点补漏诊断")
    if focus:
        parts.append("、".join(names))
    return {
        "goal": "；".join(parts) or "这一周自由练习",
        "focus": focus,
        "sessions": ordered,
        "minutes": sum(item["minutes"] for item in ordered),
        "note": note,
    }


def ensure_week(
    db: Session, student: Student, week_start: date, *, today: date | None = None
) -> WeeklyPlan:
    """这一周的周计划。还没有就先出一份草案。有了的不动：商量过的、家长定过的都照旧。"""
    row = weekly_of(db, student.id, week_start)
    if row is None:
        row = WeeklyPlan(
            student_id=student.id,
            week_start=week_start.isoformat(),
            draft=draft_week(db, student, week_start, today=today),
            talk=[],
            status=WeeklyPlanStatus.DRAFT,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def week_report(db: Session, student_id: int, week_start: date) -> Report | None:
    return db.scalars(
        select(Report).where(
            Report.student_id == student_id,
            Report.kind == ReportKind.WEEKLY,
            Report.period_start == week_start.isoformat(),
        )
    ).first()


def week_view(db: Session, student: Student, row: WeeklyPlan) -> dict:
    """一周的计划给界面看：七天各排了什么、现在是草案还是定了、商量过什么、周报出来没有。"""
    week_start = dates.parse(row.week_start)
    days = week_days(week_start)
    today = dates.today()
    limit = daily_limit(student) // 60
    by_day: dict[str, list[dict]] = {day.isoformat(): [] for day in days}
    sessions = sessions_of(row)
    # 这一周还没过完，某一科的诊断却已经做过了（每日计划上排的）：那一项不给看，目标也照着重算。
    spent: list[dict] = []
    if today <= days[-1]:
        spent = [
            session
            for session in sessions
            if session.get("kind") == "diagnose"
            and not needs_gap(db, student, subject=subject_of_session(db, session))
        ]
    if spent:
        sessions = [session for session in sessions if session not in spent]
        shown = summarise(db, sessions)
    else:
        shown = row.draft or {}
    for session in sessions:
        view = dict(session)
        view["kp_name"] = kb.kp_name(db, session["kp_id"]) if session.get("kp_id") else ""
        view["kind_word"] = KIND_WORDS.get(session.get("kind"), session.get("kind", ""))
        view["subject"] = subject_of_session(db, session)
        view["subject_name"] = subject_book.name(view["subject"])
        if session["day"] in by_day:
            by_day[session["day"]].append(view)
    report = week_report(db, student.id, week_start)
    return {
        "id": row.id,
        "week_start": row.week_start,
        "week_end": days[-1].isoformat(),
        "status": row.status,
        "status_word": WEEK_WORDS.get(row.status, row.status),
        "goal": shown.get("goal", ""),
        "focus": [
            {"kp_id": kp_id, "kp_name": kb.kp_name(db, kp_id)} for kp_id in shown.get("focus") or []
        ],
        "minutes": sum(item["minutes"] for item in sessions),
        "days": [
            {
                "day": day.isoformat(),
                "label": WEEKDAYS[index],
                "today": day == today,
                "past": day < today,
                "sessions": by_day[day.isoformat()],
                "minutes": sum(item["minutes"] for item in by_day[day.isoformat()]),
                "limit": limit,
            }
            for index, day in enumerate(days)
        ],
        "talk": row.talk or [],
        "parent_note": row.parent_note,
        # 家长想加一项时能挑的：照“今天建议”的次序，前几个，各带一句为什么。
        "topics": [
            {
                "kp_id": kp_id,
                "kp_name": kb.kp_name(db, kp_id),
                "reason": reason,
                "subject": subject_book.of_kp(db, kp_id),
                "subject_name": subject_book.name(subject_book.of_kp(db, kp_id)),
            }
            for kp_id, reason in list(selection.candidates(db, student))[:TOPIC_CHOICES]
        ],
        "can_adjust": row.status == WeeklyPlanStatus.DRAFT and today <= days[-1],
        "note": (row.draft or {}).get("note", ""),
        # 草案才能商量、才能定；这一周过完了就不用再定。
        "can_talk": row.status == WeeklyPlanStatus.DRAFT and today <= days[-1],
        "can_confirm": row.status == WeeklyPlanStatus.DRAFT and today <= days[-1],
        "report": {"id": report.id, "title": report.title} if report else None,
    }


# ---------- 周计划能怎么改 ----------


@dataclass(frozen=True)
class PlanRule:
    """周计划里什么改得动。由代码定，不管改动是教练提的还是家长直接改的。"""

    today: date  # 从哪天起还能排；之前的日子已经过去了
    days: tuple[date, ...]  # 这一周的七天
    limit: int  # 每天最多练多少分钟
    shortest: int  # 一项练习至少多少分钟（学段的下限）
    longest: int  # 一项练习最多多少分钟（学段的上限）
    topics: dict[str, str]  # 能排的知识点：编号 → 名称。学校没讲过的不在里面
    reasons: dict[str, str]  # 每个能排的知识点为什么排得上：编号 → 一句话
    subject_of: dict[str, str] = field(default_factory=dict)  # 知识点 → 属于哪一科


@dataclass
class Applied:
    """改动过完规则之后的结果。"""

    sessions: list[dict]
    notes: list[str]  # 改了什么：给孩子和家长看
    refused: list[str]  # 哪几处没改成，为什么


def plan_rule(
    db: Session, student: Student, week_start: date, *, today: date | None = None
) -> PlanRule:
    stage = stage_for_grade(student.grade)
    picked = selection.candidates(db, student)
    return PlanRule(
        today=today or dates.today(),
        days=tuple(week_days(week_start)),
        limit=daily_limit(student) // 60,
        shortest=stage.session_minutes.min,
        longest=stage.session_minutes.max,
        topics={kp_id: kb.kp_name(db, kp_id) for kp_id, _ in picked},
        reasons=dict(picked),
        subject_of={kp_id: subject_book.of_kp(db, kp_id) for kp_id, _ in picked},
    )


def day_of(text: str, rule: PlanRule) -> date | None:
    """说的“哪一天”是这一周的哪天：日期、周三、今天、明天、后天都认。

    认不出、不在这一周、已经过去了，都是 None。
    """
    text = text.strip()
    if not text:
        return None
    found = _DATE_WORD.search(text)
    if found:
        try:
            day = date(int(found[1]), int(found[2]), int(found[3]))
        except ValueError:
            return None
    else:
        soon = next((count for word, count in SOON_WORDS if word in text), None)
        if soon is not None:
            day = dates.add_days(rule.today, soon)
        else:
            weekday = _WEEKDAY_WORD.search(text)
            if weekday is None:
                return None
            day = rule.days[WEEKDAY_INDEX[weekday[1]]]
            if day < rule.today:
                return None
    return day if day in rule.days else None


def apply_changes(sessions: list[dict], changes: list[dict], rule: PlanRule) -> Applied:
    """把几处改动往日程上落。每一处先过规则：过去的日程不改，一天最多一项练习，
    每天的时长不超过上限，错题复习只能挪不能去，练习的知识点只能是学过的。

    一处改不成不影响其余的。改完的日程是新的列表，原来的不动。
    """
    kept = deepcopy(list(sessions))
    applied = Applied(sessions=kept, notes=[], refused=[])
    for change in changes[:MAX_CHANGES]:
        if not isinstance(change, dict):
            continue
        ok, message = _apply_one(kept, change, rule)
        if message:
            (applied.notes if ok else applied.refused).append(message)
    # 照日程的次序排好，界面上直接照这个顺序列。
    applied.sessions.sort(key=lambda entry: (entry["day"], entry["kind"] != "review"))
    return applied


def _apply_one(sessions: list[dict], change: dict, rule: PlanRule) -> tuple[bool, str]:
    op = change.get("op") or "move"
    if op not in ("move", "skip", "add"):
        return False, "没有这种改法"
    kind = change.get("kind") or "practice"
    text = str(change.get("day", ""))
    day = day_of(text, rule) if text else None
    if text and day is None:
        return False, f"“{text[:12]}”不在这一周里，或者已经过去了"
    if op == "add":
        return _add(sessions, day, change.get("kp_id") or "", rule)
    if kind == "review" and not change.get("subject"):
        # 复习是一科一条。要说挪的那几天，复习不止一科：孩子说“把复习挪到周四”，几科一起挪。
        pairs = sorted(
            {
                (item["day"], item.get("subject", ""))
                for item in sessions
                if item["kind"] == "review" and (day is None or item["day"] == day.isoformat())
            }
        )
        if len(pairs) > 1:
            return _apply_reviews(sessions, pairs, change, rule)
    session = _locate(sessions, day, change, rule)
    if session is None:
        return False, "要改的那一项不在这一周的安排里"
    if op == "skip":
        if session["kind"] == "review":
            return False, "错题复习不能去掉，只能挪一天"
        sessions.remove(session)
        return True, f"去掉了{_label(dates.parse(session['day']), rule)}的{_name(session, rule)}"
    target_text = str(change.get("to", ""))
    target = day_of(target_text, rule)
    if target is None:
        return False, "没说挪到哪一天，或者那天不在这一周里"
    if target.isoformat() == session["day"]:
        return True, ""
    moved = (
        f"{_label(dates.parse(session['day']), rule)}的{_name(session, rule)}"
        f"挪到了{_label(target, rule)}"
    )
    if session["kind"] == "review":
        refused = _same_review(sessions, target, session.get("subject", ""), rule)
        if refused:
            return False, refused
    else:
        refused = _crowded(sessions, target, rule)
        if refused:
            return False, refused
        session["minutes"] = min(rule.longest, _room(sessions, target, rule))
    session["day"] = target.isoformat()
    return True, moved


def _apply_reviews(
    sessions: list[dict], pairs: list[tuple[str, str]], change: dict, rule: PlanRule
) -> tuple[bool, str]:
    """几科的复习一起挪（或者一起去掉，复习去不掉，所以只会是挪）。

    挪成了几科就算改了；没挪成的那几科在话里带一句，教练和家长都看得到。
    """
    notes: list[str] = []
    refused: list[str] = []
    for day_text, subject in pairs:
        ok, message = _apply_one(sessions, {**change, "day": day_text, "subject": subject}, rule)
        if not message:
            continue
        if ok:
            notes.append(message)
        else:
            refused.append(f"{subject_book.name(subject)}的复习没挪：{message}")
    if notes:
        return True, "；".join([*notes, *refused])
    return False, "；".join(refused)


def _add(sessions: list[dict], day: date | None, kp_id: str, rule: PlanRule) -> tuple[bool, str]:
    if day is None:
        return False, "没说加在哪一天，或者那天不在这一周里"
    name = rule.topics.get(kp_id)
    if name is None:
        if not rule.topics:
            return False, "还不知道学校讲到哪了，先请家长标一下，才能加练习"
        return False, "这个知识点还不能排：学校没讲过，或者这一周不合适"
    refused = _crowded(sessions, day, rule)
    if refused:
        return False, refused
    sessions.append(
        {
            "day": day.isoformat(),
            "kind": "practice",
            "kp_id": kp_id,
            "kp_ids": [kp_id],
            "minutes": min(rule.longest, _room(sessions, day, rule)),
            "title": f"练{name}",
            "reason": "商量后加的",
            "subject": rule.subject_of.get(kp_id, ""),
        }
    )
    return True, f"{_label(day, rule)}加了一项：练{name}"


def _locate(sessions: list[dict], day: date | None, change: dict, rule: PlanRule) -> dict | None:
    """要改的是哪一项：按天、按种类找；练习再按知识点，复习再按学科。只有唯一的一项才算找到。"""
    kind = change.get("kind") or "practice"
    kp_id = change.get("kp_id") or ""
    hits = [
        item
        for item in sessions
        if item["kind"] == kind and (day is None or item["day"] == day.isoformat())
    ]
    if kind == "practice" and kp_id:
        exact = [item for item in hits if item.get("kp_id") == kp_id]
        hits = exact or hits
    if kind == "review" and change.get("subject"):
        hits = [item for item in hits if item.get("subject", "") == change["subject"]]
    return hits[0] if len(hits) == 1 else None


def _study(sessions: list[dict], day: date) -> list[dict]:
    return [item for item in sessions if item["day"] == day.isoformat() and item["kind"] in STUDY]


def _same_review(sessions: list[dict], day: date, subject: str, rule: PlanRule) -> str:
    """这一天有没有同一科的错题复习，有就回一句为什么挪不了。几科的复习各算各的。"""
    if not any(
        item["day"] == day.isoformat()
        and item["kind"] == "review"
        and item.get("subject", "") == subject
        for item in sessions
    ):
        return ""
    # 计划里的复习不止一科，才说“这一科”。
    several = len({item.get("subject", "") for item in sessions if item["kind"] == "review"}) > 1
    word = "这一科的" if several else ""
    return f"{_label(day, rule)}已经有{word}错题复习了"


def _room(sessions: list[dict], day: date, rule: PlanRule) -> int:
    """这一天还放得下多少分钟。复习也算在当天的时长里。"""
    return rule.limit - sum(item["minutes"] for item in sessions if item["day"] == day.isoformat())


def _crowded(sessions: list[dict], day: date, rule: PlanRule) -> str:
    """这一天还放不放得下一项练习或诊断。放得下返回空串。"""
    if _study(sessions, day):
        return f"{_label(day, rule)}已经排了一项练习"
    if _room(sessions, day, rule) < rule.shortest:
        return f"{_label(day, rule)}排不下：每天最多 {rule.limit} 分钟"
    return ""


def _label(day: date, rule: PlanRule) -> str:
    return WEEKDAYS[day.weekday()] if day in rule.days else day.isoformat()


def _name(session: dict, rule: PlanRule) -> str:
    if session["kind"] == "practice":
        return f"练{rule.topics.get(session.get('kp_id', ''), session.get('kp_id', ''))}"
    return KIND_WORDS.get(session["kind"], session["kind"])
