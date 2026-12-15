# 作者: Niles Yang，商用必究
"""一周的事：学生和教练商量周计划、家长定稿、周末收账（周报和记忆巩固）。

周报的数字和结论都由代码从记录里算。模型只在两处出手，而且都要过关卡：
商量计划时教练提的改动（落不落得了由 planning 里的规则定），
周末记忆管理员把攒下的观察合并成长期结论。
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import dates
from app.agents.roles import consolidation_request, plan_talk_request
from app.agents.schemas import ConsolidationProposal, PlanTalk
from app.db.models import (
    Consolidation,
    DailyPlan,
    ItemStatus,
    MemoryItem,
    MemoryKind,
    Mistake,
    MistakeStatus,
    PracticeSession,
    Report,
    ReportKind,
    Review,
    ReviewStatus,
    SessionItem,
    SessionStatus,
    Student,
    WeeklyPlan,
    WeeklyPlanStatus,
)
from app.grades import grade_label
from app.harness import guards, memory, planning, reports, student_model
from app.harness import subjects as subject_book
from app.harness.invoke import Change, Fallback, Runtime, invoke
from app.harness.store import items_of
from app.kb import store as kb
from app.llm.types import Message
from app.llm.usage import utcnow
from app.packs import SubjectPack, stage_for_grade

log = logging.getLogger(__name__)

# 周报、周计划是各科一起的：报告上记的学科写这个。
ALL_SUBJECTS = "all"
# 应用打开时往回看几周，把没做的周报和记忆巩固补上。
CATCH_UP_WEEKS = 4
# 一次巩固最多带多少条还没合并的观察。带多了贵，记忆管理员也看不过来。
CONSOLIDATE_LIMIT = 60
# 商量计划时给教练看的候选知识点、带上的最近几句话。
TOPIC_LINES = 10
HISTORY_MESSAGES = 12

# 教练没回话：换上这句，计划不动。
NO_REPLY = "我这边没接上话，计划先没动。你照草案先练，或者跟家长说一声。"
# 教练回的话里带着评判学生的字眼或者报了数字：那句话不给孩子看，换上这句。
SAFE_REPLY = "好，就照这个安排来。"
UNSAFE_REPLY = "这个我说不好。要改安排，请家长在“家长：调整和确认”里改。"
DRAFT_ONLY = "这一周的计划家长已经定了。要改，请家长先点“重新商量”"
WEEK_OVER = "这一周过完了，计划不用再改"
NOT_CONFIRMED = "这份计划家长还没定，不用重新商量"
DIAGNOSED_ALREADY = "补漏诊断这几天做过了，这一周不再排"
NOT_SELF_YET = "这个学段的周计划还是请家长定；想改，先跟教练商量，或者请家长调整"

# 同一份周计划一次只商量一件事；正在收账的那几周不重复收。
_LOCKS: dict[int, asyncio.Lock] = {}
_CLOSING: set[tuple[int, str]] = set()


class WeekError(Exception):
    """这件事现在办不了。话是说给学生或家长听的，界面直接显示。"""


def lock_for(row_id: int) -> asyncio.Lock:
    return _LOCKS.setdefault(row_id, asyncio.Lock())


# ---------- 商量周计划 ----------


def _student(db: Session, row: WeeklyPlan) -> Student:
    student = db.get(Student, row.student_id)
    if student is None or student.archived_at is not None:
        raise WeekError("没有这个学生档案")
    return student


def _rule(
    db: Session, student: Student, row: WeeklyPlan, *, today: date | None = None
) -> planning.PlanRule:
    return planning.plan_rule(db, student, dates.parse(row.week_start), today=today)


def _require_open_draft(
    db: Session, row: WeeklyPlan, *, today: date | None = None
) -> planning.PlanRule:
    """这份计划还能不能商量、调整、定稿：是草案，而且这一周还没过完。"""
    if row.status == WeeklyPlanStatus.CONFIRMED:
        raise WeekError(DRAFT_ONLY)
    if row.status != WeeklyPlanStatus.DRAFT:
        raise WeekError(WEEK_OVER)  # 这一周过完、账已经收了
    rule = _rule(db, _student(db, row), row, today=today)
    if rule.today > rule.days[-1]:
        raise WeekError(WEEK_OVER)
    return rule


def _lead_pack(db: Session, student: Student) -> SubjectPack:
    """商量计划、记忆巩固用的是各科通用的话。取孩子学的第一科的学科包。

    学科包里的提示词以后是共用的；现在只有数学一份，取哪一科都一样。
    """
    return subject_book.pack(subject_book.of_student(db, student)[0])


def _short(day: date) -> str:
    return f"{day.month}月{day.day}日"


def _session_text(db: Session, session: dict, *, tagged: bool = False) -> str:
    """计划里的一项说给教练听。这一周练的不止一科时（tagged），前面带上是哪一科的。"""
    tag = f"{subject_book.name(planning.subject_of_session(db, session))}：" if tagged else ""
    kind = session.get("kind")
    if kind == "review":
        return f"{tag}错题复习 {session.get('count', 0)} 道，{session['minutes']} 分钟"
    if kind == planning.MODE_MIX:
        return f"{tag}混合盲测 {session.get('count', 0)} 个练稳的知识点，{session['minutes']} 分钟"
    if kind == "diagnose":
        return f"{tag}补漏诊断 {session.get('count', 0)} 个知识点，{session['minutes']} 分钟"
    reason = f"：{session.get('reason')}" if session.get("reason") else ""
    if len(session.get("kp_ids") or []) > 1:
        # 组合题：计划上记的标题就是“组合题：哪几个知识点”。
        return f"{tag}{session['title']}，{session['minutes']} 分钟{reason}"
    return f"{tag}练{kb.kp_name(db, session.get('kp_id', ''))}，{session['minutes']} 分钟{reason}"


def _plan_text(db: Session, draft: dict, rule: planning.PlanRule) -> str:
    """这一周现在的样子，说给教练听。空着的日子也说出来，它才知道哪天还排得下。"""
    sessions = draft.get("sessions") or []
    tagged = len({planning.subject_of_session(db, session) for session in sessions}) > 1
    lines = [
        f"这一周：{_short(rule.days[0])}（周一）到 {_short(rule.days[-1])}（周日）。"
        f"今天是{planning.WEEKDAYS[rule.today.weekday()]}（{_short(rule.today)}）。",
        f"每天按 {rule.limit} 分钟排，一项练习 {rule.shortest} 到 {rule.longest} 分钟。",
        f"这一周的目标：{draft.get('goal', '')}",
    ]
    by_day: dict[str, list[dict]] = {}
    for session in sessions:
        by_day.setdefault(session["day"], []).append(session)
    for day in rule.days:
        items = by_day.get(day.isoformat(), [])
        if items:
            text = "；".join(_session_text(db, session, tagged=tagged) for session in items)
        else:
            text = "已经过去" if day < rule.today else "还没有安排"
        when = "，今天" if day == rule.today else ("，已过去" if day < rule.today else "")
        lines.append(f"{planning.WEEKDAYS[day.weekday()]}（{day.isoformat()}{when}）：{text}")
    return "\n".join(lines)


def _topic_text(rule: planning.PlanRule) -> str:
    # 能排的知识点不止一科：名字前面写上是哪一科的。
    tagged = len(set(rule.subject_of.values())) > 1
    lines = []
    for kp_id, name in rule.topics.items():
        where = rule.subject_of.get(kp_id, "")
        lead = f"{subject_book.name(where)}·" if where and tagged else ""
        why = f"：{rule.reasons[kp_id]}" if rule.reasons.get(kp_id) else ""
        lines.append(f"- {kp_id} {lead}{name}{why}")
    if not lines:
        return "（现在没有能排的知识点：还不知道学校讲到哪了）"
    return "\n".join(lines[:TOPIC_LINES])


def _history(talk: list[dict]) -> list[Message]:
    """之前商量过的话，按对话的样子给教练。家长改过什么也带一句。"""
    history: list[Message] = []
    for entry in talk:
        if entry.get("who") == "student":
            history.append({"role": "user", "content": entry.get("text", "")})
        elif entry.get("who") == "coach":
            history.append({"role": "assistant", "content": entry.get("text", "")})
        elif entry.get("notes"):
            history.append(
                {"role": "user", "content": f"（家长改了计划：{'；'.join(entry['notes'])}）"}
            )
    return history[-HISTORY_MESSAGES:]


async def discuss(
    runtime: Runtime, db: Session, row: WeeklyPlan, text: str, *, today: date | None = None
) -> dict:
    """学生对教练说了一句话，商量这一周怎么练。

    教练回话，并提出几处改动。改动能不能落，由代码的规则一条一条定：落了的记下来，
    没落的也记下来，页面上给孩子看。教练没回话，计划不动。
    """
    student = _student(db, row)
    rule = _require_open_draft(db, row, today=today)
    draft = deepcopy(row.draft or {})
    # 孩子说的话先记下：教练没回话也不丢。
    asked = [*(row.talk or []), {"who": "student", "text": text}]
    row.talk = asked
    db.commit()
    request = plan_talk_request(
        _lead_pack(db, student),
        stage_for_grade(student.grade),
        coach_name=student.coach_name,
        student_name=student.nickname or student.name,
        grade_label=grade_label(student.grade),
        plan=_plan_text(db, draft, rule),
        topics=_topic_text(rule),
        message=text,
        history=_history(asked[:-1]),
        # 周计划是各科一起排的：教练在这里不只是哪一科的教练。
        subject_name="",
        # 家长写过的作息、注意力、近况：商量排什么时候练、练多久该知道。
        known=memory.schedule_notes(db, student_id=student.id),
    )
    outcome = await invoke(
        runtime.provider,
        request,
        student_id=student.id,
        log=runtime.log,
        fallback=Fallback(PlanTalk(reply=NO_REPLY), "教练没有回话，这一周的安排没有改动"),
        sleep=runtime.sleep,
    )
    answer = outcome.value
    applied = planning.apply_changes(
        draft.get("sessions") or [], [change.model_dump() for change in answer.changes], rule
    )
    reply, unsafe = guards.safe_sentence(answer.reply)
    changes = [Change("plan_rule", f"教练想改一处，没有照办：{why}") for why in applied.refused]
    if unsafe is not None:
        changes.append(unsafe)
    if not outcome.used_fallback:
        outcome.finalise(
            PlanTalk(reply=reply or SAFE_REPLY, reason=guards.safe_sentence(answer.reason)[0]),
            changes,
        )
    # 教练那句话没能用：改了计划的，就照改后的来；没改的，请家长出手。
    reply = reply or (
        NO_REPLY if outcome.used_fallback else SAFE_REPLY if applied.notes else UNSAFE_REPLY
    )
    row.talk = [
        *asked,
        {
            "who": "coach",
            "text": reply,
            "notes": applied.notes,
            "refused": applied.refused,
            "fallback": outcome.used_fallback,
        },
    ]
    row.draft = planning.summarise(db, applied.sessions, note=draft.get("note", ""))
    db.commit()
    return {"reply": reply, "notes": applied.notes, "refused": applied.refused}


def adjust(db: Session, row: WeeklyPlan, changes: list[dict], *, today: date | None = None) -> dict:
    """家长直接改几处，不经教练。规则和教练提的改动是同一套。"""
    rule = _require_open_draft(db, row, today=today)
    draft = deepcopy(row.draft or {})
    applied = planning.apply_changes(draft.get("sessions") or [], changes, rule)
    row.draft = planning.summarise(db, applied.sessions, note=draft.get("note", ""))
    if applied.notes or applied.refused:
        row.talk = [
            *(row.talk or []),
            {"who": "parent", "notes": applied.notes, "refused": applied.refused},
        ]
    db.commit()
    return {"notes": applied.notes, "refused": applied.refused}


def confirm(
    db: Session,
    row: WeeklyPlan,
    *,
    note: str = "",
    today: date | None = None,
    by: str = "parent",
) -> None:
    """看了草案（或者改过之后），点头。从这天起，每日计划照它排。

    by 是谁定的：家长（parent），或者学生自己（student）。学生自己定要到他那个学段家长已经放手
    （见 stages.yaml 的 student_autonomy）；小学阶段还是家长定。
    """
    _require_open_draft(db, row, today=today)
    student = _student(db, row)
    if by == "student" and stage_for_grade(student.grade).student_autonomy == "guided":
        raise WeekError(NOT_SELF_YET)
    draft = deepcopy(row.draft or {})
    sessions = draft.get("sessions") or []
    # 草案排了补漏诊断，可孩子这几天已经做过了（每日计划上排的）：定了也不再排。
    # 一科一科看：哪一科做过了，就不再排哪一科的。
    spent = [
        item
        for item in sessions
        if item.get("kind") == "diagnose"
        and not planning.needs_gap(db, student, subject=planning.subject_of_session(db, item))
    ]
    if spent:
        kept = [item for item in sessions if item not in spent]
        row.draft = planning.summarise(db, kept, note=draft.get("note", ""))
        row.talk = [
            *(row.talk or []),
            {"who": "parent", "notes": [DIAGNOSED_ALREADY], "refused": []},
        ]
    row.status = WeeklyPlanStatus.CONFIRMED
    row.confirmed_by = "student" if by == "student" else "parent"
    row.parent_note = note.strip()[:300]
    row.confirmed_at = utcnow()
    db.commit()


def reopen(db: Session, row: WeeklyPlan, *, today: date | None = None) -> None:
    """家长改主意了：定过的计划放回草案。"""
    if row.status != WeeklyPlanStatus.CONFIRMED:
        raise WeekError(NOT_CONFIRMED)
    rule = _rule(db, _student(db, row), row, today=today)
    if rule.today > rule.days[-1]:
        raise WeekError(WEEK_OVER)
    row.status = WeeklyPlanStatus.DRAFT
    row.confirmed_at = None
    row.confirmed_by = ""
    db.commit()


# ---------- 周报 ----------


def sessions_of_week(db: Session, student_id: int, week_start: date) -> list[PracticeSession]:
    """这一周里结束的练习，按结束的先后。"""
    start, end = planning.week_span_utc(week_start)
    return list(
        db.scalars(
            select(PracticeSession)
            .where(
                PracticeSession.student_id == student_id,
                PracticeSession.status == SessionStatus.ENDED,
                PracticeSession.ended_at >= start,
                PracticeSession.ended_at < end,
            )
            .order_by(PracticeSession.ended_at, PracticeSession.id)
        ).all()
    )


def week_facts(db: Session, student: Student, week_start: date) -> dict | None:
    """一周的事实，全部由代码从记录里数出来。这一周既没练过、也没排过计划，就是 None。"""
    sessions = sessions_of_week(db, student.id, week_start)
    plan = planning.weekly_of(db, student.id, week_start)
    if not sessions and plan is None:
        return None
    start, end = planning.week_span_utc(week_start)
    minutes: Counter[date] = Counter()
    modes: Counter[str] = Counter()
    items: list[SessionItem] = []
    moves: list[dict] = []
    for session in sessions:
        minutes[planning.local_day(session.ended_at)] += round((session.elapsed_seconds or 0) / 60)
        modes[session.mode] += 1
        moves += (session.summary or {}).get("moves") or []
        items += [
            item
            for item in items_of(db, session)
            if item.status != ItemStatus.VOID and item.grading
        ]
    mine = select(Mistake.id).where(Mistake.student_id == student.id)
    reviews = list(
        db.scalars(
            select(Review).where(
                Review.done_at.is_not(None),
                Review.done_at >= start,
                Review.done_at < end,
                Review.mistake_id.in_(mine),
            )
        ).all()
    )
    days = planning.week_days(week_start)
    entries = [
        entry
        for row in db.scalars(
            select(DailyPlan).where(
                DailyPlan.student_id == student.id,
                DailyPlan.day.in_([day.isoformat() for day in days]),
            )
        ).all()
        for entry in (row.entries or [])
        if not entry.get("unplanned")
    ]
    if not entries and plan is not None and plan.status != WeeklyPlanStatus.DRAFT:
        # 那一周应用没打开过，没有逐日的计划：家长定了的周计划里有几项，就算计划了几件。
        entries = [{"done": False} for _ in (plan.draft or {}).get("sessions") or []]
    return {
        "sessions": sessions,
        "items": items,
        "minutes": minutes,
        "modes": modes,
        "moves": moves,
        "reviews": reviews,
        "planned": entries,
        # 这一周里五次复习都过了的错题。
        "mastered": db.scalar(
            select(func.count())
            .select_from(Mistake)
            .where(
                Mistake.student_id == student.id,
                Mistake.status == MistakeStatus.MASTERED,
                Mistake.closed_at >= start,
                Mistake.closed_at < end,
            )
        )
        or 0,
    }


def _session_label(
    session: PracticeSession | None, *, with_time: bool = False, dated: bool = False
) -> str:
    """一次练习在报告里叫什么：周几的什么练习。同一天有几次的时候带上几点。

    dated：带上几月几日。一个月里有好几个周几，月报里要靠日子分清。
    """
    if session is None:
        return "一次练习"
    moment = planning.local_moment(session.ended_at)
    when = moment.strftime("%H:%M") if with_time else ""
    day = f"{moment.month}月{moment.day}日" if dated else ""
    return (
        f"{day}{planning.WEEKDAYS[moment.weekday()]}{when and f' {when}'}的"
        f"{planning.KIND_WORDS.get(session.mode, '练习')}"
    )


def build_week_report(db: Session, student: Student, week_start: date) -> Report | None:
    """周报。数字从作答记录、复习计划、每日计划里数出来。

    结论按“这一周每个知识点独立做对了多少”来下，每一条都指向那几次练习，能点回去。
    一个知识点这一周只在补漏诊断里见过，稳不稳跟着补漏诊断报告走：那里是一道题定，两边说的是同一件事。
    """
    facts = week_facts(db, student, week_start)
    if facts is None:
        return None
    sessions, items, moves = facts["sessions"], facts["items"], facts["moves"]

    def clean(item: SessionItem) -> bool:
        return (item.grading or {}).get("score", 0) >= student_model.CLEAN_WIN

    ups = [move for move in moves if move["to"] > move["from"]]
    downs = [move for move in moves if move["to"] < move["from"]]
    minutes = facts["minutes"]
    planned = facts["planned"]
    conclusions, weak = kp_conclusions(db, student, sessions, items, moves)
    numbers = {
        "sessions": len(sessions),
        "minutes": sum(minutes.values()),
        "days": len(minutes),
        "practice": facts["modes"]["coach"],
        "review": facts["modes"]["review"],
        "help": facts["modes"]["photo"],
        "diagnosis": facts["modes"]["diagnose"],
        "items": len(items),
        "solved": sum(clean(item) for item in items),
        "top_tier": max((item.tier for item in items if clean(item)), default=0),
        "reviews": len(facts["reviews"]),
        "reviews_passed": sum(review.status == ReviewStatus.DONE for review in facts["reviews"]),
        "reviews_failed": sum(review.status == ReviewStatus.SKIPPED for review in facts["reviews"]),
        "mistakes_mastered": facts["mastered"],
        "ups": len(ups),
        "downs": len(downs),
        "planned": len(planned),
        "planned_done": sum(bool(entry.get("done")) for entry in planned),
        "limit": planning.daily_limit(student) // 60,
        "longest": max(minutes.values(), default=0),
        "topics": sum(1 for row in conclusions if row["kp_id"]),
    }
    # 下周先练的：这一周没练稳的，不会的在前；一周排得下几个就点几个，和正文里说的是同一份。
    ordered = sorted(weak, key=lambda pair: pair[0] != "missing")
    focus = [kp_id for _, kp_id in ordered[: planning.WEEK_FOCUS]]
    for row in conclusions:
        row["focus"] = row["kp_id"] in focus
    return Report(
        student_id=student.id,
        # 周报把这一周各科写在一起。
        subject=ALL_SUBJECTS,
        kind=ReportKind.WEEKLY,
        title="周报",
        period_start=week_start.isoformat(),
        period_end=dates.add_days(week_start, 6).isoformat(),
        numbers=numbers,
        conclusions=conclusions,
        narrative=_week_story(db, numbers, ups, downs, week_start, focus),
    )


def kp_conclusions(
    db: Session,
    student: Student,
    sessions: list[PracticeSession],
    items: list[SessionItem],
    moves: list[dict],
    *,
    period: str = "这一周",
    dated: bool = False,
) -> tuple[list[dict], list[tuple[str, str]]]:
    """这一段里每个知识点练得怎么样：一条结论（指向那几次练习，能点回去），和没练稳的清单。

    结论按“每个知识点独立做对了多少”来下。一个知识点在这一段里只在补漏诊断里见过，稳不稳跟着
    补漏诊断报告走：那里是一道题定，两边说的是同一件事。周报、月报共用；月报里练习的名字带上
    几月几日（dated），一个月里有好几个周几。
    """
    by_id = {session.id: session for session in sessions}

    def clean(item: SessionItem) -> bool:
        return (item.grading or {}).get("score", 0) >= student_model.CLEAN_WIN

    verdict = {
        row["kp_id"]: row["status"]
        for session in sessions
        if session.mode == "diagnose"
        for row in reports.judged(items_of(db, session))
    }
    per_kp: dict[str, dict] = {}
    for item in items:
        # diagnosed：这个知识点这一段的题全都出自补漏诊断。
        diagnosed = by_id[item.session_id].mode == "diagnose"
        for kp_id in (item.grading or {}).get("kp_ids") or []:
            entry = per_kp.setdefault(
                kp_id, {"items": 0, "clean": 0, "sessions": [], "diagnosed": diagnosed}
            )
            entry["items"] += 1
            entry["clean"] += int(clean(item))
            entry["diagnosed"] = entry["diagnosed"] and diagnosed
            if item.session_id not in entry["sessions"]:
                entry["sessions"].append(item.session_id)
    conclusions = []
    weak: list[tuple[str, str]] = []  # 没练稳的知识点（状态、编号），不会的排在不稳的前面
    for kp_id, entry in sorted(per_kp.items(), key=lambda pair: (-pair[1]["items"], pair[0])):
        name = kb.kp_name(db, kp_id)
        if entry["diagnosed"]:
            status = verdict.get(kp_id, "missing")
            done = (
                f"补漏诊断里做了一道题，{reports.DONE_WORDS[status]}，"
                if kp_id in verdict
                else f"{period}做了 {entry['items']} 道题，"
            )
        else:
            if entry["clean"] == entry["items"] and entry["items"] >= 2:
                status = "mastered"
            elif entry["clean"]:
                status = "shaky"
            else:
                status = "missing"
            done = f"{period}做了 {entry['items']} 道题，独立做对 {entry['clean']} 道，"
        state = student_model.load(
            db, student_id=student.id, kp_id=kp_id, tier_cap=kb.tier_cap(db, kp_id, student.grade)
        )
        text = f"{name}：{reports.STATUS_WORDS[status]}。{done}现在练第 {state.tier} 档"
        moved = next((move for move in reversed(moves) if move["kp_id"] == kp_id), None)
        if moved is not None:
            word = "升了上来" if moved["to"] > moved["from"] else "调了下来"
            text += f"，从第 {moved['from']} 档{word}"
        labels = [
            _session_label(by_id.get(session_id), dated=dated) for session_id in entry["sessions"]
        ]
        if len(set(labels)) != len(labels):
            # 同一天同一种练习有好几次：带上几点，才分得清点回去的是哪一次。
            labels = [
                _session_label(by_id.get(session_id), with_time=True, dated=dated)
                for session_id in entry["sessions"]
            ]
        conclusions.append(
            {
                "text": text,
                "kp_id": kp_id,
                "status": status,
                "focus": False,
                "evidence": [
                    {"kind": "session", "id": session_id, "label": label}
                    for session_id, label in zip(entry["sessions"], labels, strict=True)
                ],
            }
        )
        if status != "mastered":
            weak.append((status, kp_id))
    return conclusions, weak


def _week_story(
    db: Session,
    numbers: dict,
    ups: list[dict],
    downs: list[dict],
    week_start: date,
    focus: list[str],
) -> str:
    span = f"{_short(week_start)}到{_short(dates.add_days(week_start, 6))}这一周"
    if numbers["sessions"] == 0:
        text = f"{span}没有练习。"
        if numbers["planned"]:
            text += f"计划了 {numbers['planned']} 件，都没有做。"
        return text
    text = (
        f"{span}练了 {numbers['sessions']} 次，共 {numbers['minutes']} 分钟，{numbers['days']} 天。"
    )
    if numbers["review"]:
        text += f"其中错题复习 {numbers['review']} 次。"
    if numbers["items"]:
        text += f"做了 {numbers['items']} 道题，独立做对 {numbers['solved']} 道"
        text += f"，做对的题最高到第 {numbers['top_tier']} 档" if numbers["top_tier"] else ""
        text += "。"
    if numbers["reviews"]:
        text += f"复习了 {numbers['reviews']} 道错题，过关 {numbers['reviews_passed']} 道。"
    if numbers["planned"]:
        text += f"计划了 {numbers['planned']} 件，做完 {numbers['planned_done']} 件。"
    if ups or downs:
        moved = [f"{kb.kp_name(db, move['kp_id'])}升档" for move in ups]
        moved += [f"{kb.kp_name(db, move['kp_id'])}降档" for move in downs]
        text += "升档降档：" + "、".join(moved) + "。"
    if focus:
        text += f"下周先练：{'、'.join(kb.kp_name(db, kp_id) for kp_id in focus)}。"
    return text


# ---------- 记忆巩固 ----------


def consolidation_of(db: Session, student_id: int, week_start: date) -> Consolidation | None:
    return db.scalars(
        select(Consolidation).where(
            Consolidation.student_id == student_id,
            Consolidation.week_start == week_start.isoformat(),
        )
    ).first()


def summary_of(row: Consolidation | None) -> str:
    """记忆管理员写给家长的那一两句。没有就是空串。"""
    for entry in (row.notes if row is not None else []) or []:
        if entry.get("kind") == "summary":
            return entry.get("text", "")
    return ""


def _numbered(items: list[MemoryItem], names: dict[str, str]) -> str:
    lines = []
    for item in items:
        where = "、".join(names[kp_id] for kp_id in item.kp_ids if kp_id in names)
        lines.append(f"- [{item.id}] {f'（{where}）' if where else ''}{item.text}")
    return "\n".join(lines) or "（没有）"


def _alive(db: Session, ids: Sequence[int]) -> list[MemoryItem]:
    """这几条里现在还在的（没被收起来），按给的顺序。"""
    found = {item.id: item for item in db.scalars(select(MemoryItem).where(MemoryItem.id.in_(ids)))}
    return [found[number] for number in ids if number in found and found[number].hidden_at is None]


def _settle(
    db: Session,
    *,
    student_id: int,
    subject: str,
    final: ConsolidationProposal,
    ids: Sequence[int],
    merged: set[int],
    notes: list[dict],
) -> None:
    """这一科这一轮的结果落库：新结论写进去，并进去的观察和被推翻的旧结论收起来。"""
    by_id = {item.id: item for item in _alive(db, ids)}
    for merge in final.conclusions:
        used = [by_id[number] for number in merge.sources if number in by_id]
        first = used[0] if used else None
        fresh_one = memory.add(
            db,
            student_id=student_id,
            kind=MemoryKind.CONCLUSION,
            text=merge.text,
            kp_ids=merge.kp_ids,
            source_session_id=first.source_session_id if first is not None else None,
            # 这一组是哪一科的，结论就是哪一科的。
            subject=subject,
        )
        merged.update(merge.sources)
        if fresh_one is not None:
            for item in used:
                if item.hidden_at is None:
                    memory.retire(db, item, why=f"已经并进长期结论：{fresh_one.text}", by=fresh_one)
        notes.append(
            {
                "kind": "conclusion",
                "text": merge.text,
                "kp_id": merge.kp_ids[0] if merge.kp_ids else "",
                "subject": subject,
                "sources": merge.sources,
            }
        )
    for number in final.settled:
        old = by_id.get(number)
        if old is None:
            continue  # 这一会儿里已经被别的途径收起来了，不再收一回、不再记一笔
        memory.retire(db, old, why="这一周的记录推翻了它，收起来了")
        notes.append(
            {
                "kind": "retired",
                "text": old.text,
                "kp_id": old.kp_ids[0] if old.kp_ids else "",
                "subject": memory.subject_of(db, old),
            }
        )


async def consolidate(
    runtime: Runtime, student_id: int, week_start: date, *, facts: str
) -> Consolidation:
    """一周一次的记忆巩固：把还没合并的观察交给记忆管理员，提炼成长期结论。

    一科一科来：数学的观察和数学原有的结论放在一起，物理的和物理的放在一起，各科用各科的
    学科包，提炼出来的结论归到那一科。关于他这个人的、不分科的观察和结论算一组。
    一科的巩固只动这一科的结论：不分科的结论不塞给每一科，也就不会被某一科的记录推翻，
    不会被收了两回。
    被合并的观察收起来，以后不再单独带给教练；被记录推翻的旧结论也收起来。都写明原因，
    家长在“教练对我的了解”里看得到、能恢复。
    等模型的那一段不占数据库：先开一个短会话看有什么，写结果的时候再开一个。
    模型没回话，观察原样留着。不管成不成，这一周记一笔，下次不再做。
    """
    with runtime.db() as db:
        done = consolidation_of(db, student_id, week_start)
        if done is not None:
            return done
        # 只带还没合并的观察，旧的在前。有效讲法是原话，原样留着，不合。
        fresh = memory.visible(db, student_id=student_id, kinds=[MemoryKind.OBSERVATION])
        fresh = list(reversed(fresh[-CONSOLIDATE_LIMIT:]))
        groups: dict[str, list[int]] = {}
        for item in fresh:
            groups.setdefault(memory.subject_of(db, item), []).append(item.id)
        # 每一科原有的长期结论各归各的组；结论自己那一科（挂着知识点的，学科跟着知识点走）。
        held: dict[str, list[int]] = {}
        for item in memory.visible(db, student_id=student_id, kinds=[MemoryKind.CONCLUSION]):
            held.setdefault(memory.subject_of(db, item), []).append(item.id)
    merged: set[int] = set()
    notes: list[dict] = []
    said: list[str] = []
    for subject, mine_ids in groups.items():
        own_ids = held.get(subject, [])
        with runtime.db() as db:
            mine, own = _alive(db, mine_ids), _alive(db, own_ids)
            kp_ids = list(dict.fromkeys(kp_id for item in [*mine, *own] for kp_id in item.kp_ids))
            names = {kp_id: kb.kp_name(db, kp_id) for kp_id in kp_ids}
            pack = (
                subject_book.pack(subject)
                if subject
                else _lead_pack(db, db.get(Student, student_id))
            )
            request = consolidation_request(
                pack,
                facts=facts,
                fresh=_numbered(mine, names),
                held=_numbered(own, names),
                knowledge_points=[(kp_id, names[kp_id]) for kp_id in kp_ids],
            )
        # 这一段等模型，不开着数据库会话。
        outcome = await invoke(
            runtime.provider,
            request,
            student_id=student_id,
            log=runtime.log,
            fallback=Fallback(ConsolidationProposal(), "记忆管理员没有回话，观察原样留着"),
            sleep=runtime.sleep,
        )
        checked, changes = guards.check_consolidation(
            outcome.value,
            sources={item.id for item in mine},
            settled={item.id for item in own},
            kp_ids=set(kp_ids),
        )
        final = outcome.finalise(checked, changes)
        with runtime.db() as db:
            _settle(
                db,
                student_id=student_id,
                subject=subject,
                final=final,
                ids=[*mine_ids, *own_ids],
                merged=merged,
                notes=notes,
            )
        if final.note:
            said.append(final.note)
    if said:
        notes.insert(0, {"kind": "summary", "text": "\n".join(said)})
    with runtime.db() as db:
        row = Consolidation(
            student_id=student_id,
            week_start=week_start.isoformat(),
            merged=len(merged),
            notes=notes,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


# ---------- 收账：周报加巩固 ----------


def has_week(db: Session, student_id: int, week_start: date) -> bool:
    """这一周有没有东西可收：练过，或者排过计划。"""
    return (
        bool(sessions_of_week(db, student_id, week_start))
        or planning.weekly_of(db, student_id, week_start) is not None
    )


def pending_close(db: Session, student_id: int, week_start: date) -> bool:
    """这一周的账还没收完：周报没写，巩固没做，或者计划还没合上。"""
    if not has_week(db, student_id, week_start):
        return False
    plan = planning.weekly_of(db, student_id, week_start)
    return (
        planning.week_report(db, student_id, week_start) is None
        or consolidation_of(db, student_id, week_start) is None
        or (plan is not None and plan.status != WeeklyPlanStatus.CLOSED)
    )


async def close_week(runtime: Runtime, student_id: int, week_start: date) -> dict:
    """一周过完了：写周报，做记忆巩固，把这一周的计划合上。做过的一部分不重做。"""
    key = (student_id, week_start.isoformat())
    if key in _CLOSING:
        return {"skipped": "正在收"}
    _CLOSING.add(key)
    try:
        with runtime.db() as db:
            student = db.get(Student, student_id)
            if (
                student is None
                or student.archived_at is not None
                or not has_week(db, student_id, week_start)
            ):
                return {}
            report = planning.week_report(db, student_id, week_start)
            if report is None:
                report = build_week_report(db, student, week_start)
                assert report is not None
                db.add(report)
                db.commit()
                db.refresh(report)
            report_id, narrative = report.id, report.narrative
        # 巩固要等模型：这一段不开着数据库会话（见 consolidate）。
        done = await consolidate(runtime, student_id, week_start, facts=narrative)
        with runtime.db() as db:
            report = db.get(Report, report_id)
            note = summary_of(done)
            if report is not None and note and f"教练这一周新记住的：{note}" not in narrative:
                report.narrative = f"{narrative}\n教练这一周新记住的：{note}"
                db.commit()
            plan = planning.weekly_of(db, student_id, week_start)
            if plan is not None and plan.status != WeeklyPlanStatus.CLOSED:
                plan.status = WeeklyPlanStatus.CLOSED
                plan.closed_at = utcnow()
                db.commit()
            return {"report": report.id}
    finally:
        _CLOSING.discard(key)


def pending_weeks(db: Session) -> list[tuple[int, date]]:
    """前几周里还没收账的：(学生编号, 那一周的周一)。"""
    monday = dates.week_start(dates.today())
    pending = []
    for student in db.scalars(select(Student).where(Student.archived_at.is_(None))).all():
        for back in range(1, CATCH_UP_WEEKS + 1):
            week_start = dates.add_days(monday, -7 * back)
            if pending_close(db, student.id, week_start):
                pending.append((student.id, week_start))
    return pending


def catch_up(db: Session, get_engine) -> dict:
    """应用打开时把漏掉的补上：每日计划（过日子的收掉、今天的排好），还有前几周没收的账。

    没有要补的周账就不去建引擎：平时开应用不该因为这几件事去连模型。
    """
    done = planning.catch_up_days(db)
    weeks = pending_weeks(db)
    if weeks:
        engine = get_engine()
        for student_id, week_start in weeks:
            engine.launch(close_week(engine.runtime, student_id, week_start))
    return {**done, "weeks": [(sid, day.isoformat()) for sid, day in weeks]}
