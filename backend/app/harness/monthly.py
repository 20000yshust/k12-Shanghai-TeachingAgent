# 作者: Niles Yang，商用必究
"""月报：一个月过完了，教练写给孩子自己的一封长信。

账由代码从这个月的记录里数出来：练了多久、哪些知识点稳了、升降了几档、错题清了多少、录了几份
卷子、课外探索里问过什么。信由教练照这份账写，写给孩子的；信里每一条都要过得了关
（见 guards.check_letter）：不报数字、知识点照账上的写、说事不说人、对得回账上的一件事。
教练没写出来，就照账拼一封。一个月一封：过完那个月，下次打开应用时补（见 catch_up），
打开报告那一页时也会去补（见 routers/records.py）。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import dates
from app.agents.roles import monthly_letter_request
from app.agents.schemas import MonthlyLetter
from app.db.models import (
    DailyPlan,
    ExploreTopic,
    ItemStatus,
    MemoryKind,
    Mistake,
    MistakeStatus,
    Paper,
    PaperStatus,
    PracticeSession,
    Report,
    ReportKind,
    Review,
    ReviewStatus,
    SessionStatus,
    Student,
    TierChange,
)
from app.grades import grade_label
from app.harness import guards, memory, planning, student_model, weekly
from app.harness import subjects as subject_book
from app.harness.invoke import Fallback, Runtime, invoke
from app.harness.store import items_of
from app.kb import store as kb

# 过完的月，最多往前补这么多个。
MONTHS_BACK = 2
# 下个月先练的，最多点几个；账里最多列几个知识点、几件问过的事。
FOCUS_MOST = 5
LISTED_MOST = 12
WONDERED_MOST = 6
# 账上一次练习叫什么。周报里练习、复习的说法和这里一样，月报多算了盲测和课外探索。
MODE_WORDS = {
    "coach": "练习",
    "review": "错题复习",
    "photo": "解题辅导",
    "diagnose": "补漏诊断",
    "mix": "盲测",
    "explore": "课外探索",
    "paper": "试卷讲评",
}
SECTIONS = (
    ("proud", "这个月最值得说的"),
    ("grew", "你长进的地方"),
    ("still", "还没拿下、下个月接着来的"),
    ("curious", "你这个月问过的"),
    ("next_month", "下个月想请你试试的"),
)
PLAIN_NOTE = "教练这个月没能把信写出来，这一封是照记录拼的。"

_CLOSING: set[tuple[int, str]] = set()


# ---------- 日子 ----------


def month_start(day: date) -> date:
    return day.replace(day=1)


def month_end(start: date) -> date:
    """这个月的最后一天。"""
    if start.month == 12:
        following = date(start.year + 1, 1, 1)
    else:
        following = date(start.year, start.month + 1, 1)
    return dates.add_days(following, -1)


def month_days(start: date) -> list[date]:
    return [dates.add_days(start, offset) for offset in range((month_end(start) - start).days + 1)]


def month_span_utc(start: date) -> tuple[datetime, datetime]:
    """这个月从什么时候到什么时候（不带时区的 UTC），用来和数据库里的时间戳比。"""
    return (
        dates.bounds_utc(start)[0],
        dates.bounds_utc(dates.add_days(month_end(start), 1))[0],
    )


def earlier_months(today: date | None = None, *, back: int = MONTHS_BACK) -> list[date]:
    """已经过完的月的第一天，最近的在前，最多 back 个。"""
    year, month = (today or dates.today()).year, (today or dates.today()).month
    months = []
    for _ in range(back):
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        months.append(date(year, month, 1))
    return months


# ---------- 账 ----------


def sessions_of_month(db: Session, student_id: int, start: date) -> list[PracticeSession]:
    """这个月里结束的练习，按结束的先后。"""
    begin, end = month_span_utc(start)
    return list(
        db.scalars(
            select(PracticeSession)
            .where(
                PracticeSession.student_id == student_id,
                PracticeSession.status == SessionStatus.ENDED,
                PracticeSession.ended_at >= begin,
                PracticeSession.ended_at < end,
            )
            .order_by(PracticeSession.ended_at, PracticeSession.id)
        ).all()
    )


def month_facts(db: Session, student: Student, start: date) -> dict | None:
    """一个月的事实，全部由代码从记录里数出来。

    这个月既没练过、也没排过计划、也没探索过，就是 None：没有账，也就不写信。
    """
    sessions = sessions_of_month(db, student.id, start)
    begin, end = month_span_utc(start)
    planned = [
        entry
        for row in db.scalars(
            select(DailyPlan).where(
                DailyPlan.student_id == student.id,
                DailyPlan.day.in_([day.isoformat() for day in month_days(start)]),
            )
        ).all()
        for entry in (row.entries or [])
        if not entry.get("unplanned")
    ]
    wondered = list(
        db.scalars(
            select(ExploreTopic)
            .where(
                ExploreTopic.student_id == student.id,
                ExploreTopic.created_at >= begin,
                ExploreTopic.created_at < end,
            )
            .order_by(ExploreTopic.id)
        ).all()
    )
    if not sessions and not planned and not wondered:
        return None
    minutes: Counter[date] = Counter()
    subjects: Counter[str] = Counter()
    modes: Counter[str] = Counter()
    items = []
    for session in sessions:
        took = round((session.elapsed_seconds or 0) / 60)
        minutes[planning.local_day(session.ended_at)] += took
        subjects[session.subject or ""] += took
        modes[session.mode] += 1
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
                Review.done_at >= begin,
                Review.done_at < end,
                Review.mistake_id.in_(mine),
            )
        ).all()
    )
    moves = [
        {"kp_id": row.kp_id, "from": row.from_tier, "to": row.to_tier}
        for row in db.scalars(
            select(TierChange).where(
                TierChange.student_id == student.id,
                TierChange.created_at >= begin,
                TierChange.created_at < end,
                TierChange.from_tier != TierChange.to_tier,
            )
        ).all()
    ]
    notes = [
        item
        for item in memory.visible(db, student_id=student.id)
        if item.created_at is not None and begin <= item.created_at < end
    ]
    return {
        "sessions": sessions,
        "items": items,
        "minutes": minutes,
        "subjects": subjects,
        "modes": modes,
        "planned": planned,
        "wondered": [topic.question.strip() for topic in wondered if topic.question.strip()],
        "reviews": reviews,
        "moves": moves,
        # 这个月里复习都过了、从错题本里清掉的错题。
        "mastered": _count(
            db,
            Mistake.student_id == student.id,
            Mistake.status == MistakeStatus.MASTERED,
            Mistake.closed_at >= begin,
            Mistake.closed_at < end,
        ),
        "papers": list(
            db.scalars(
                select(Paper).where(
                    Paper.student_id == student.id,
                    Paper.status == PaperStatus.READY,
                    Paper.confirmed_at >= begin,
                    Paper.confirmed_at < end,
                )
            ).all()
        ),
        "interests": [item.text for item in notes if item.kind == MemoryKind.INTEREST][:4],
        "conclusions": [item.text for item in notes if item.kind == MemoryKind.CONCLUSION][:3],
    }


def _count(db: Session, *conditions) -> int:
    return db.scalar(select(func.count()).select_from(Mistake).where(*conditions)) or 0


def longest_run(days: list[date]) -> int:
    """连着练的最多几天。"""
    best = run = 0
    previous: date | None = None
    for day in sorted(days):
        run = run + 1 if previous is not None and day == dates.add_days(previous, 1) else 1
        best = max(best, run)
        previous = day
    return best


def month_numbers(db: Session, student: Student, facts: dict, conclusions: list[dict]) -> dict:
    """月报抬头的那一排数字。"""
    minutes = facts["minutes"]
    items = facts["items"]
    moves = facts["moves"]

    def clean(item) -> bool:
        return (item.grading or {}).get("score", 0) >= student_model.CLEAN_WIN

    statuses = Counter(row["status"] for row in conclusions)
    return {
        "sessions": len(facts["sessions"]),
        "minutes": sum(minutes.values()),
        "days": len(minutes),
        "practice": facts["modes"]["coach"],
        "review": facts["modes"]["review"],
        "help": facts["modes"]["photo"],
        "diagnosis": facts["modes"]["diagnose"],
        "mix": facts["modes"]["mix"],
        "explore": facts["modes"]["explore"],
        "items": len(items),
        "solved": sum(clean(item) for item in items),
        "top_tier": max((item.tier for item in items if clean(item)), default=0),
        "topics": len(conclusions),
        "mastered": statuses["mastered"],
        "shaky": statuses["shaky"],
        "missing": statuses["missing"],
        "ups": sum(1 for move in moves if move["to"] > move["from"]),
        "downs": sum(1 for move in moves if move["to"] < move["from"]),
        "reviews": len(facts["reviews"]),
        "reviews_passed": sum(review.status == ReviewStatus.DONE for review in facts["reviews"]),
        "reviews_failed": sum(review.status == ReviewStatus.SKIPPED for review in facts["reviews"]),
        "mistakes_mastered": facts["mastered"],
        "papers": len(facts["papers"]),
        "questions": len(facts["wondered"]),
        "planned": len(facts["planned"]),
        "planned_done": sum(bool(entry.get("done")) for entry in facts["planned"]),
        "longest": max(minutes.values(), default=0),
        "streak": longest_run(list(minutes)),
    }


def account(
    db: Session, facts: dict, conclusions: list[dict], numbers: dict, focus: list[str]
) -> str:
    """这个月的账，写给教练看的：数字由系统数，信照着它写。"""
    lines: list[str] = []
    modes = "、".join(
        f"{MODE_WORDS.get(mode, '练习')} {count} 次" for mode, count in facts["modes"].most_common()
    )
    lines.append(
        f"练了 {numbers['sessions']} 次，共 {numbers['minutes']} 分钟，{numbers['days']} 天。"
    )
    if modes:
        lines.append(f"其中：{modes}。")
    if len([subject for subject in facts["subjects"] if subject]) > 1:
        lines.append(
            "各科的时间："
            + "；".join(
                f"{subject_book.name(subject)} {count} 分钟"
                for subject, count in facts["subjects"].most_common()
                if subject
            )
            + "。"
        )
    if numbers["planned"]:
        lines.append(f"计划了 {numbers['planned']} 件，做完 {numbers['planned_done']} 件。")
    if numbers["items"]:
        lines.append(
            f"做了 {numbers['items']} 道题，独立做对 {numbers['solved']} 道"
            + (f"，做对的最高到第 {numbers['top_tier']} 档。" if numbers["top_tier"] else "。")
        )
    if numbers["streak"] >= 2:
        lines.append(f"最长连着练了 {numbers['streak']} 天。")
    if conclusions:
        lines.append("## 知识点（名字：状态。做了几道、对了几道；现在第几档）")
        lines += [f"- {row['text']}" for row in conclusions[:LISTED_MOST]]
    lines.append("## 错题")
    lines.append(
        f"复习了 {numbers['reviews']} 道错题，过关 {numbers['reviews_passed']} 道；"
        f"复习都过了、从错题本里清掉的 {numbers['mistakes_mastered']} 道。"
    )
    if facts["papers"]:
        lines.append("## 录进来的卷子")
        lines += [
            f"- 《{paper.title or '没起名字的卷子'}》"
            + (f"（{subject_book.name(paper.subject)}）" if paper.subject else "")
            for paper in facts["papers"][:5]
        ]
    if facts["wondered"]:
        lines.append("## 课外探索里问过的（照这个问法）")
        lines += [f"- {question}" for question in facts["wondered"][:WONDERED_MOST]]
    if facts["interests"]:
        lines.append("## 教练记下的、他想弄明白的")
        lines += [f"- {text}" for text in facts["interests"]]
    if facts["conclusions"]:
        lines.append("## 教练这个月记住的（长期结论）")
        lines += [f"- {text}" for text in facts["conclusions"]]
    if focus:
        lines.append("## 下个月先练的")
        lines.append("、".join(kb.kp_name(db, kp_id) for kp_id in focus) + "。")
    return "\n".join(lines)


# ---------- 信 ----------


def plain_letter(
    db: Session,
    student: Student,
    start: date,
    facts: dict,
    conclusions: list[dict],
    numbers: dict,
    focus: list[str],
) -> MonthlyLetter:
    """教练没写成的时候，照账拼的一封。数字是代码数的，可以直接写。"""
    who = student.nickname or student.name
    steady = [row for row in conclusions if row["status"] == "mastered"]
    weak = sorted(
        (row for row in conclusions if row["status"] != "mastered"),
        key=lambda row: row["status"] != "missing",
    )
    ups = [move for move in facts["moves"] if move["to"] > move["from"]]
    proud = [f"{kb.kp_name(db, row['kp_id'])}这个月你练稳了。" for row in steady[:3]]
    proud += [f"{kb.kp_name(db, move['kp_id'])}升到了第 {move['to']} 档。" for move in ups[:2]]
    if numbers["mistakes_mastered"]:
        proud.append(f"错题本里这个月清掉了 {numbers['mistakes_mastered']} 道题。")
    grew = []
    if numbers["top_tier"]:
        grew.append(f"做对的题里，最高的到了第 {numbers['top_tier']} 档。")
    if numbers["streak"] >= 2:
        grew.append(f"最长的一回，你连着练了 {numbers['streak']} 天。")
    if numbers["planned"]:
        grew.append(f"计划了 {numbers['planned']} 件，做完了 {numbers['planned_done']} 件。")
    still = [f"{kb.kp_name(db, row['kp_id'])}还没站稳，下个月接着练。" for row in weak[:3]]
    if numbers["reviews_failed"]:
        still.append(f"有 {numbers['reviews_failed']} 道错题复习还没过，过几天再来一遍。")
    curious = [
        f"你问过“{question}”。这个问题问得好，可以接着往底下想。"
        for question in facts["wondered"][:2]
    ]
    return MonthlyLetter(
        opening=(
            f"{who}，{start.month} 月你练了 {numbers['days']} 天，"
            f"共 {numbers['minutes']} 分钟。有几件事我想说给你听。"
        ),
        proud=proud[: guards.LETTER_MOST["proud"]],
        grew=grew[: guards.LETTER_MOST["grew"]],
        still=still[: guards.LETTER_MOST["still"]],
        curious=curious[: guards.LETTER_MOST["curious"]],
        next_month=[f"把{kb.kp_name(db, kp_id)}再练几道" for kp_id in focus[:3]],
        closing=f"下个月见。——{student.coach_name or '教练'}",
    )


def render(letter: MonthlyLetter) -> str:
    """信排成一段一段的文字：开头，几节各带一个小标题、一条一行，结尾。"""
    lines = [letter.opening] if letter.opening else []
    for part, heading in SECTIONS:
        items = getattr(letter, part)
        if items:
            lines += ["", f"{heading}：", *(f"· {text}" for text in items)]
    if letter.closing:
        lines += ["", letter.closing]
    return "\n".join(lines)


def build_month_report(
    db: Session,
    student: Student,
    start: date,
    letter: MonthlyLetter,
    *,
    plain: bool = False,
) -> Report | None:
    """月报：抬头一排数字，正文是信，每一条结论指向那几次练习。这个月什么都没有就是 None。"""
    facts = month_facts(db, student, start)
    if facts is None:
        return None
    conclusions, weak = weekly.kp_conclusions(
        db, student, facts["sessions"], facts["items"], facts["moves"], period="这个月", dated=True
    )
    numbers = month_numbers(db, student, facts, conclusions)
    ordered = sorted(weak, key=lambda pair: pair[0] != "missing")
    focus = [kp_id for _, kp_id in ordered[:FOCUS_MOST]]
    for row in conclusions:
        row["focus"] = row["kp_id"] in focus
    narrative = render(letter) + (f"\n\n{PLAIN_NOTE}" if plain else "")
    return Report(
        student_id=student.id,
        # 月报把这个月各科写在一起。
        subject=weekly.ALL_SUBJECTS,
        kind=ReportKind.MONTHLY,
        title="月报",
        period_start=start.isoformat(),
        period_end=month_end(start).isoformat(),
        numbers=numbers,
        conclusions=conclusions,
        narrative=narrative,
    )


def month_report(db: Session, student_id: int, start: date) -> Report | None:
    return db.scalars(
        select(Report).where(
            Report.student_id == student_id,
            Report.kind == ReportKind.MONTHLY,
            Report.period_start == start.isoformat(),
        )
    ).first()


def latest_letter(db: Session, student_id: int, *, within_days: int = 45) -> dict | None:
    """最近的一封月报，过完那个月不久才提醒：今日页最上面给个入口。"""
    report = db.scalars(
        select(Report)
        .where(Report.student_id == student_id, Report.kind == ReportKind.MONTHLY)
        .order_by(Report.period_start.desc())
    ).first()
    if report is None or not report.period_end:
        return None
    end = dates.parse(report.period_end)
    if not 0 <= (dates.today() - end).days <= within_days:
        return None
    return {"id": report.id, "period_start": report.period_start, "period_end": report.period_end}


# ---------- 收账：写信 ----------


async def close_month(runtime: Runtime, student_id: int, start: date) -> dict:
    """一个月过完了：数账，请教练写信，存成一份月报。写过的不重写。"""
    key = (student_id, start.isoformat())
    if key in _CLOSING:
        return {"skipped": "正在写"}
    _CLOSING.add(key)
    try:
        with runtime.db() as db:
            student = db.get(Student, student_id)
            if student is None or student.archived_at is not None:
                return {}
            old = month_report(db, student_id, start)
            if old is not None:
                return {"report": old.id}
            facts = month_facts(db, student, start)
            if facts is None:
                return {}
            conclusions, weak = weekly.kp_conclusions(
                db,
                student,
                facts["sessions"],
                facts["items"],
                facts["moves"],
                period="这个月",
                dated=True,
            )
            numbers = month_numbers(db, student, facts, conclusions)
            focus = [
                kp_id
                for _, kp_id in sorted(weak, key=lambda pair: pair[0] != "missing")[:FOCUS_MOST]
            ]
            request = monthly_letter_request(
                weekly._lead_pack(db, student),
                coach_name=student.coach_name or "教练",
                student_name=student.nickname or student.name,
                grade_label=grade_label(student.grade),
                account=account(db, facts, conclusions, numbers, focus),
            )
            plain = plain_letter(db, student, start, facts, conclusions, numbers, focus)
            # 信里每一条都得对得回账上的一件事：账上的知识点、问过的事、想知道的东西。
            names = {row["kp_id"]: kb.kp_name(db, row["kp_id"]) for row in conclusions}
            anchors = facts["wondered"] + facts["interests"]
        # 写信要等模型：这一段不开着数据库会话。
        outcome = await invoke(
            runtime.provider,
            request,
            student_id=student_id,
            log=runtime.log,
            fallback=Fallback(plain, PLAIN_NOTE),
            sleep=runtime.sleep,
        )
        if outcome.used_fallback:
            letter = plain
            written = False
        else:
            checked, changes = guards.check_letter(outcome.value, names=names, wondered=anchors)
            letter = outcome.finalise(checked, changes)
            # 哪一段一条都没留下来，就用照账拼的那一段顶上：一封信中间空着，不如照记录说几句。
            filled = {
                part: list(getattr(letter, part)) or list(getattr(plain, part))
                for part in guards.LETTER_MOST
            }
            letter = letter.model_copy(
                update={
                    **filled,
                    "opening": letter.opening or plain.opening,
                    "closing": letter.closing or plain.closing,
                }
            )
            # 一句都没留下来：整封都是照账拼的，信的最后写明。
            written = bool(
                letter.opening != plain.opening
                or any(filled[part] != list(getattr(plain, part)) for part in filled)
            )
        with runtime.db() as db:
            student = db.get(Student, student_id)
            if student is None:
                return {}
            report = build_month_report(db, student, start, letter, plain=not written)
            if report is None:
                return {}
            db.add(report)
            db.commit()
            db.refresh(report)
            return {"report": report.id}
    finally:
        _CLOSING.discard(key)


def pending_months(db: Session, student_id: int | None = None) -> list[tuple[int, date]]:
    """过完的月里还没写信的：(学生编号, 那个月的一号)。这个月什么都没发生的，不写。"""
    if student_id is not None:
        students = [db.get(Student, student_id)]
    else:
        students = list(db.scalars(select(Student).where(Student.archived_at.is_(None))).all())
    pending = []
    for student in students:
        if student is None or student.archived_at is not None:
            continue
        for start in earlier_months():
            if (
                month_report(db, student.id, start) is None
                and month_facts(db, student, start) is not None
            ):
                pending.append((student.id, start))
    return pending


def catch_up(db: Session, get_engine) -> dict:
    """应用打开时把漏掉的月报补上。没有要补的就不去建引擎。"""
    pending = pending_months(db)
    if pending:
        engine = get_engine()
        for student_id, start in pending:
            engine.launch(close_month(engine.runtime, student_id, start))
    return {"months": [(sid, day.isoformat()) for sid, day in pending]}
