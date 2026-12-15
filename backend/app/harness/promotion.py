# 作者: Niles Yang，商用必究
"""学年升级：孩子升了一个年级。一次操作走完四步。

归档——记下这次升级；这一周和以后照旧年级排的周计划撤掉重排；上一学年的练习、报告、错题、
        掌握度原样留着。
衔接——写一份学年衔接报告：上一学年各科练到哪儿了，开学先补哪几个知识点。每一条都能点回练习。
激活——档案换成新年级，学段（一次练多久、一天最多多久）跟着换，新开的课加进“练哪几科”。
新学年计划——今天的计划重排，这一周重新出草案；衔接报告点名的重点排在最前面。

数字全部由代码按记录算。衔接报告和补漏诊断、周报一样，不问模型。
记忆的年度归档（把剩下的观察提炼成长期结论）要问记忆管理员，放在后台做，见 archive_memory。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, attributes

from app import dates
from app.db.models import (
    GradeMove,
    ItemStatus,
    MemoryKind,
    PlanStatus,
    PracticeSession,
    Report,
    ReportKind,
    SessionStatus,
    Student,
    StudentKpState,
    StudyProgress,
    WeeklyPlan,
)
from app.grades import grade_label, grade_name
from app.harness import memory, mistakes, planning, reports, store, student_model, weekly
from app.harness import subjects as subject_book
from app.harness.invoke import Runtime
from app.kb import store as kb
from app.packs import StageConfig, stage_for_grade

# 什么时候提醒家长：期末考完（七月起）到开学以后一阵。别的时候卡片上照样能升，只是不提醒。
REMIND_FROM = (7, 1)
REMIND_TO = (10, 31)
# 每一科开学先补几个知识点。
BRIDGE_LIMIT = 3
# 学年衔接报告里最多列几个知识点。练得比这还多的，稳的只算在数里，不一条一条列。
LIST_LIMIT = 60


class PromotionError(Exception):
    """这次升不了。话是给家长看的。"""


def can_promote(student: Student) -> bool:
    return student.grade < 12


def reminding(student: Student, *, today: date | None = None) -> bool:
    """要不要提醒家长给孩子升年级。"""
    if not can_promote(student):
        return False
    day = today or dates.today()
    return REMIND_FROM <= (day.month, day.day) <= REMIND_TO


def opening(db: Session, student: Student, to_grade: int) -> list[str]:
    """升到这个年级新开的课：那个年级开了课，现在还没开。"""
    learned = set(subject_book.of_grade(db, student.grade))
    return [subject for subject in subject_book.of_grade(db, to_grade) if subject not in learned]


def _stage(stage: StageConfig) -> dict:
    return {
        "id": stage.id,
        "name": stage.name,
        "session_min": stage.session_minutes.min,
        "session_max": stage.session_minutes.max,
        "daily_limit": stage.daily_limit_minutes,
    }


def _since(db: Session, student: Student) -> datetime:
    """上一学年从什么时候算起：上一次升年级那以后；没升过就是建档以后。"""
    last = db.scalars(
        select(GradeMove).where(GradeMove.student_id == student.id).order_by(GradeMove.id.desc())
    ).first()
    return last.created_at if last is not None else student.created_at


def _label(session: PracticeSession | None) -> str:
    """一次练习在报告里叫什么：几月几日几点的什么练习。"""
    if session is None:
        return "一次练习"
    moment = planning.local_moment(session.ended_at)
    kind = planning.KIND_WORDS.get(session.mode, "练习")
    return f"{moment.month}月{moment.day}日 {moment:%H:%M}的{kind}"


def year_facts(db: Session, student: Student) -> dict:
    """上一学年到现在：练了多少、每个练过的知识点稳不稳、最后一次是哪次练习。"""
    since = _since(db, student)
    sessions = db.scalars(
        select(PracticeSession)
        .where(
            PracticeSession.student_id == student.id,
            PracticeSession.status == SessionStatus.ENDED,
            PracticeSession.ended_at.is_not(None),
            PracticeSession.ended_at >= since,
        )
        .order_by(PracticeSession.ended_at, PracticeSession.id)
    ).all()
    by_id = {session.id: session for session in sessions}
    last: dict[str, int] = {}
    items = solved = minutes = 0
    for session in sessions:
        minutes += round((session.elapsed_seconds or 0) / 60)
        for item in store.items_of(db, session):
            if item.status == ItemStatus.VOID or not item.grading:
                continue
            items += 1
            solved += int(item.grading.get("score", 0) >= student_model.CLEAN_WIN)
            for kp_id in item.grading.get("kp_ids") or []:
                last[kp_id] = session.id  # 练习是按先后排的：留下的就是最后一次
    states = {
        row.kp_id: row
        for row in db.scalars(
            select(StudentKpState).where(StudentKpState.student_id == student.id)
        ).all()
    }
    return {
        "since": since,
        "sessions": by_id,
        "minutes": minutes,
        "items": items,
        "solved": solved,
        "last": last,
        "states": states,
    }


def status_of(row: StudentKpState | None) -> str | None:
    """一个练过的知识点现在算稳、不稳还是不会。没练过的不下结论。"""
    if row is None or row.attempts == 0:
        return None
    if row.streak >= 2:
        return "mastered"
    # 最近一次没连着对，可以前做对过，或者只连着对了一回：还不稳。
    if row.streak >= 1 or row.correct > 0:
        return "shaky"
    return "missing"


def _how(row: StudentKpState) -> str:
    """这个知识点练得怎么样，一句话给家长看。“做对”要独立做对才算：做对过一部分的不算。"""
    if row.streak:
        return f"练过 {row.attempts} 次，最近连着独立做对 {row.streak} 次"
    if row.correct:
        return f"练过 {row.attempts} 次，做对过一部分，最近一次没有独立做对"
    return f"练过 {row.attempts} 次，还没有独立做对过"


def bridge_points(
    db: Session,
    states: dict[str, StudentKpState],
    *,
    subject: str,
    from_grade: int,
    to_grade: int,
) -> list[str]:
    """开学先补的知识点：新年级要用到的旧知识里还不稳、不会的，加上刚读完的这个年级里其余
    还不稳、不会的。

    先修关系在数据文件里（五科都写了）。一个知识点前面查不到先修的，就只有后一种。
    不会的排在不稳的前面；同一种里，新年级马上要用的在前，其余讲得越近越靠前。
    每一科最多 BRIDGE_LIMIT 个。
    """
    weak = [
        kp_id
        for kp_id, row in states.items()
        if status_of(row) in ("shaky", "missing")
        and kb.get_kp(db, kp_id) is not None
        and subject_book.of_kp(db, kp_id) == subject
    ]
    needed: list[str] = []
    for kp in kb.kps_for_grade(db, to_grade, subject=subject):
        for prerequisite in kb.prerequisites(db, kp.id):
            if prerequisite.id in weak and prerequisite.id not in needed:
                needed.append(prerequisite.id)
    pool = list(
        dict.fromkeys(
            [
                *needed,
                *(kp_id for kp_id in weak if kb.get_kp(db, kp_id).grade == from_grade),
            ]
        )
    )
    pool.sort(key=lambda kp_id: (kb.get_kp(db, kp_id).grade, kp_id), reverse=True)
    pool.sort(key=lambda kp_id: (status_of(states[kp_id]) != "missing", kp_id not in needed))
    return pool[:BRIDGE_LIMIT]


def bridge(db: Session, student: Student, *, to_grade: int) -> Report:
    """学年衔接报告。算的时候档案还是旧年级，算的是上一学年的账。

    结论是这个学年练过的每一个知识点现在稳不稳，每一条指回最后一次练它的那次练习；
    开学先补的标成重点，以后排计划时排在最前面。
    """
    from_grade = student.grade
    facts = year_facts(db, student)
    states, last = facts["states"], facts["last"]
    conclusions: list[dict] = []
    focus: list[str] = []
    per_subject: list[dict] = []
    for subject in subject_book.of_student(db, student):
        mine = sorted(
            (
                kp_id
                for kp_id in last
                if kb.get_kp(db, kp_id) is not None
                and subject_book.of_kp(db, kp_id) == subject
                and status_of(states.get(kp_id)) is not None
            ),
            # 讲得越近的越靠前；同一年级里照课本从后往前。
            key=lambda kp_id: (kb.get_kp(db, kp_id).grade, kp_id),
            reverse=True,
        )
        tally = Counter(status_of(states[kp_id]) for kp_id in mine)
        points = bridge_points(
            db, states, subject=subject, from_grade=from_grade, to_grade=to_grade
        )
        focus += points
        per_subject.append(
            {
                "id": subject,
                "name": subject_book.name(subject),
                "topics": len(mine),
                "mastered": tally["mastered"],
                "shaky": tally["shaky"],
                "missing": tally["missing"],
                "bridge": [
                    {
                        "id": kp_id,
                        "name": kb.kp_name(db, kp_id),
                        "status": status_of(states[kp_id]),
                        "status_word": reports.STATUS_WORDS[status_of(states[kp_id])],
                    }
                    for kp_id in points
                ],
            }
        )
        for kp_id in mine:
            row = states[kp_id]
            status = status_of(row)
            conclusions.append(
                {
                    "text": (
                        f"{kb.kp_name(db, kp_id)}：{reports.STATUS_WORDS[status]}。{_how(row)}"
                    ),
                    "kp_id": kp_id,
                    "status": status,
                    "focus": kp_id in points,
                    "evidence": [
                        {
                            "kind": "session",
                            "id": last[kp_id],
                            "label": _label(facts["sessions"].get(last[kp_id])),
                        }
                    ],
                }
            )
    # 开学先补的排在结论最前面，照先补的次序；其余照年级、课本从后往前。
    order = {kp_id: at for at, kp_id in enumerate(focus)}
    conclusions.sort(key=lambda row: order.get(row["kp_id"], len(order)))
    counts = Counter(row["status"] for row in conclusions)
    # 练得多的只列不稳和不会的，稳的算在数里。
    if len(conclusions) > LIST_LIMIT:
        conclusions = [row for row in conclusions if row["status"] != "mastered"]
    opened = opening(db, student, to_grade)
    since = planning.local_moment(facts["since"]).date().isoformat()
    today = dates.today().isoformat()
    return Report(
        student_id=student.id,
        # 各科写在一起。
        subject=weekly.ALL_SUBJECTS,
        kind=ReportKind.BRIDGE,
        title=f"学年衔接：{grade_name(from_grade)}升{grade_name(to_grade)}",
        period_start=since,
        period_end=today,
        numbers={
            "sessions": len(facts["sessions"]),
            "minutes": facts["minutes"],
            "items": facts["items"],
            "solved": facts["solved"],
            "topics": sum(row["topics"] for row in per_subject),
            "mastered": counts["mastered"],
            "shaky": counts["shaky"],
            "missing": counts["missing"],
            "focus": len(focus),
            "subjects": per_subject,
        },
        conclusions=conclusions,
        narrative=_story(db, facts, per_subject, focus, opened, from_grade, to_grade, since),
    )


def _story(
    db: Session,
    facts: dict,
    per_subject: list[dict],
    focus: list[str],
    opened: list[str],
    from_grade: int,
    to_grade: int,
    since: str,
) -> str:
    mastered = sum(row["mastered"] for row in per_subject)
    shaky = sum(row["shaky"] for row in per_subject)
    missing = sum(row["missing"] for row in per_subject)
    topics = sum(row["topics"] for row in per_subject)
    lines = [
        f"从 {since} 到 {dates.today().isoformat()}，{grade_name(from_grade)}这一学年练了 "
        f"{len(facts['sessions'])} 次、{facts['minutes']} 分钟，做了 {facts['items']} 道题，"
        f"独立做对 {facts['solved']} 道。"
    ]
    if topics:
        lines.append(
            f"练过的 {topics} 个知识点里，稳 {mastered} 个，不稳 {shaky} 个，不会 {missing} 个。"
        )
    else:
        lines.append("这一学年还没有练过的知识点，开学先做一遍初始化。")
    if focus:
        lines.append(
            f"开学先补：{'、'.join(kb.kp_name(db, kp_id) for kp_id in focus)}。"
            "排计划的时候它们排在最前面。"
        )
    else:
        lines.append("没有要先补的：练过的都稳。")
    if opened:
        names = "、".join(subject_book.name(subject) for subject in opened)
        lines.append(f"{grade_name(to_grade)}新开了{names}，开学后先标一下学校讲到哪了。")
    lines.append("每一科都要重新标一次学校讲到哪了，教练才知道这学期从哪里出题。")
    return "\n".join(lines)


def preview(db: Session, student: Student) -> dict:
    """升年级之前给家长看的：会变什么、留着什么、开学先补什么。高三没有再高的年级。"""
    able = can_promote(student)
    to_grade = student.grade + 1
    report = bridge(db, student, to_grade=to_grade) if able else None
    return {
        "from_grade": student.grade,
        "to_grade": to_grade if able else None,
        "from_label": grade_label(student.grade),
        "to_label": grade_label(to_grade) if able else "",
        "can": able,
        "reminding": reminding(student),
        "stage": (
            {
                "from": _stage(stage_for_grade(student.grade)),
                "to": _stage(stage_for_grade(to_grade)),
            }
            if able
            else None
        ),
        "opening": opening(db, student, to_grade) if able else [],
        # 练哪几科是家长写死的名单：新开的课要在这里勾了才加上。照年级走的自己会加上。
        "pinned": bool(student.selected_subjects),
        "year": (
            {
                "since": report.period_start,
                "sessions": report.numbers["sessions"],
                "minutes": report.numbers["minutes"],
                "items": report.numbers["items"],
                "solved": report.numbers["solved"],
            }
            if report is not None
            else None
        ),
        "subjects": report.numbers["subjects"] if report is not None else [],
        "keeps": {
            "mistakes": mistakes.counts(db, student.id)["open"],
            "memory": len(memory.visible(db, student_id=student.id)),
            "reports": len(reports.reports_of(db, student.id)),
        },
        "moves": [
            {
                "from_grade": move.from_grade,
                "to_grade": move.to_grade,
                "note": move.note,
                "created_at": move.created_at.isoformat(),
            }
            for move in db.scalars(
                select(GradeMove)
                .where(GradeMove.student_id == student.id)
                .order_by(GradeMove.id.desc())
            ).all()
        ],
        "undo": undoable(db, student),
    }


def undoable(db: Session, student: Student) -> dict:
    """上一次升年级还能不能撤回。升完还没练过、也没标新年级的进度，就撤得回。"""
    last = db.scalars(
        select(GradeMove).where(GradeMove.student_id == student.id).order_by(GradeMove.id.desc())
    ).first()
    if last is None:
        return {"ok": False, "why": "", "from_grade": None, "to_grade": None, "created_at": ""}
    why = ""
    if student.grade != last.to_grade:
        why = "档案里的年级后来又改过"
    elif _touched_new_grade(db, student, last.created_at):
        why = f"升到{grade_name(last.to_grade)}以后已经练过，或者标过这一年级的进度了"
    return {
        "ok": not why,
        "why": why,
        "from_grade": last.from_grade,
        "to_grade": last.to_grade,
        "created_at": last.created_at.isoformat(),
    }


def _touched_new_grade(db: Session, student: Student, since: datetime) -> bool:
    """升年级以后有没有新东西：练过的、给新年级标过的进度。"""
    practised = db.scalars(
        select(PracticeSession.id)
        .where(
            PracticeSession.student_id == student.id,
            PracticeSession.status == SessionStatus.ENDED,
            PracticeSession.ended_at.is_not(None),
            PracticeSession.ended_at >= since,
        )
        .limit(1)
    ).first()
    marked = db.scalars(
        select(StudyProgress.id).where(
            StudyProgress.student_id == student.id, StudyProgress.grade == student.grade
        )
    ).first()
    return practised is not None or marked is not None


def undo(db: Session, student: Student) -> GradeMove:
    """撤回上一次升年级：年级换回去，当时加进名单的新课去掉，衔接报告和升级的记录删掉，计划重排。

    掌握度、错题、记忆本来就没动过。升完已经练过的撤不回，免得新年级的练习没了着落。
    """
    state = undoable(db, student)
    if not state["created_at"]:
        raise PromotionError("没有升过年级")
    if not state["ok"]:
        raise PromotionError(f"撤不回去了：{state['why']}")
    last = db.scalar(
        select(GradeMove).where(GradeMove.student_id == student.id).order_by(GradeMove.id.desc())
    )
    assert last is not None
    # 当时写的衔接报告一起撤掉。报告和升级记录是同一回写进去的，时间留一点余量。
    for report in db.scalars(
        select(Report).where(
            Report.student_id == student.id,
            Report.kind == ReportKind.BRIDGE,
            Report.created_at >= last.created_at - timedelta(seconds=5),
        )
    ).all():
        db.delete(report)
    from_grade, to_grade = last.from_grade, last.to_grade
    student.grade = from_grade
    if student.selected_subjects:
        # 升上去的时候才开的课，是那一次加进名单的；以前就学着的不在其中。
        opened = set(opening(db, student, to_grade))
        student.selected_subjects = [
            subject for subject in student.selected_subjects if subject not in opened
        ]
    db.delete(last)
    db.commit()
    monday = dates.week_start(dates.today())
    replan_today(db, student)
    planning.ensure_week(db, student, monday)
    return last


def replan_today(db: Session, student: Student) -> None:
    """今天的计划换成新年级的。

    今天做过什么的账要留着：做完的、孩子自己挑的留着；照旧年级排的、还没做的撤掉，
    空出来的时间照新年级补上，衔接报告点名的排最前。今天练过的知识点不再排一遍。
    """
    today = dates.today()
    plan = planning.plan_of(db, student.id, today)
    if plan is None:
        planning.ensure_day(db, student)
        return
    entries = plan.entries or []
    kept = [entry for entry in deepcopy(entries) if entry.get("done") or entry.get("unplanned")]
    if len(kept) == len(entries):
        planning.ensure_day(db, student)  # 没有照旧年级排着没做的，照常重排
        return
    fresh = planning.layout(db, student, today)
    budget = stage_for_grade(student.grade).session_minutes.max
    used = sum(entry.get("minutes", 0) for entry in kept)
    practised = {entry["kp_id"] for entry in kept if entry.get("kp_id")}
    papers = {entry["paper_id"] for entry in kept if entry.get("paper_id")}
    added: list[dict] = []
    for entry in fresh["entries"]:
        if entry.get("kp_id") in practised or entry.get("paper_id") in papers:
            continue
        if used + entry["minutes"] > budget:
            break
        added.append({**entry, "done": False, "session_ids": []})
        used += entry["minutes"]
    plan.entries = [*kept, *added]
    plan.minutes = budget
    plan.note = fresh["note"]
    plan.status = (
        PlanStatus.DONE if all(entry.get("done") for entry in plan.entries) else PlanStatus.ACTIVE
    )
    attributes.flag_modified(plan, "entries")
    db.commit()


def promote(
    db: Session,
    student: Student,
    *,
    to_grade: int | None = None,
    subjects: Sequence[str] = (),
    note: str = "",
) -> tuple[GradeMove, Report]:
    """给孩子升年级。做完的时候档案已经是新年级，今天的计划和这一周的草案都重排过了。"""
    to_grade = to_grade or student.grade + 1
    if not can_promote(student):
        raise PromotionError("已经高三了，没有再高的年级了")
    if to_grade <= student.grade or to_grade > 12:
        raise PromotionError(f"只能往上升：现在是{grade_name(student.grade)}")
    # 衔接：档案还是旧年级，先写报告。
    report = bridge(db, student, to_grade=to_grade)
    opened = opening(db, student, to_grade)
    move = GradeMove(
        student_id=student.id,
        from_grade=student.grade,
        to_grade=to_grade,
        note=note.strip()[:300],
    )
    # 归档：这一周和以后照旧年级排的周计划撤掉。以前的留着，收账的时候自己合上。
    monday = dates.week_start(dates.today())
    for row in db.scalars(
        select(WeeklyPlan).where(
            WeeklyPlan.student_id == student.id, WeeklyPlan.week_start >= monday.isoformat()
        )
    ).all():
        db.delete(row)
    # 激活：换年级；写死了名单的，把家长勾了的新课加进去。
    student.grade = to_grade
    if student.selected_subjects:
        added = [subject for subject in subjects if subject in opened]
        student.selected_subjects = list(dict.fromkeys([*student.selected_subjects, *added]))
    db.add_all([report, move])
    db.commit()
    db.refresh(move)
    db.refresh(report)
    # 新学年计划：今天的计划换成新年级的，这一周重新出草案。
    replan_today(db, student)
    planning.ensure_week(db, student, monday)
    return move, report


async def archive_memory(runtime: Runtime, student_id: int, *, facts: str) -> dict:
    """学年归档的最后一步：把还没合并的观察交给记忆管理员，提炼成长期结论。

    这一周已经做过记忆巩固的不重做；没有要归档的观察、模型没回话，都不碍事，观察原样留着。
    """
    week_start = dates.week_start(dates.today())
    with runtime.db() as db:
        student = db.get(Student, student_id)
        if (
            student is None
            or weekly.consolidation_of(db, student_id, week_start) is not None
            or not memory.visible(db, student_id=student_id, kinds=[MemoryKind.OBSERVATION])
        ):
            return {"merged": 0, "skipped": "没有要归档的观察"}
    # 等模型的那一段由 consolidate 自己开短会话，这里不抱着会话等。
    row = await weekly.consolidate(runtime, student_id, week_start, facts=facts)
    return {"merged": row.merged, "summary": weekly.summary_of(row)}
