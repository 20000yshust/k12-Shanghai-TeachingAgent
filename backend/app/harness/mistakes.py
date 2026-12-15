# 作者: Niles Yang，商用必究
"""错题和到期复习。

一道错题按错因走两条路线中的一条（见 lane_of）：
- 手误一类的（算错、抄错、拼错）：3 天、10 天后各重做一次，两轮轻量复核。一次偶然的算错，
  不该绑着人做上一个月的变式题，把复习精力稀释了；
- 没学会一类的（概念、策略、分类……）：1、3、7、15、30 天各重做一次，共五轮。第一轮先退一档，
  把 basics 拆开练踏实；变式题换一个情境外壳，不只是换数字——五道同构换数题练出来的是“认题型背套路”。

哪一次没做出来，这一轮后面几次作废，从第一天另起一轮。
过了哪一次，这一轮后面几次从做完的这天起往后排，间隔照旧：晚了几天做，后面的不会挤到一起。
错题是学生私有的：这里的每个函数都只认传进来的 student_id。
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    Artifact,
    ArtifactKind,
    Mistake,
    MistakeStatus,
    PaperItem,
    Review,
    ReviewStatus,
    SessionItem,
    Student,
)
from app.harness import memory
from app.harness import subjects as subject_book
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack
from app.schemas import iso_z

# 每次复习隔几天（从记下这道错题的那天算）：没学会一类的，五轮。
INTERVALS = (1, 3, 7, 15, 30)
# 手误一类的，两轮轻量复核。
SLIP_INTERVALS = (1, 10)
# 两条路线：slip 手误，轻量复核；gap 没学会，降档拆解、异构变式。
SLIP, GAP = "slip", "gap"
LANE_WORDS = {SLIP: "轻量复核", GAP: "专项拆解"}
# 一次复习会话最多做几道。到期的再多，也分几次做。
REVIEW_BATCH = 5
# 复习到多少分算过关：一次做对，最多要过一级提示。
# 靠二级以上的提示做对、看了解答、第一次交错了再改对的，都不算。
REVIEW_PASS = 0.75
# 一道错题这一路线的复习都过了，挂着它的旧观察收起来时写的原因。
OVERCOME_WHY = "这道错题的复习都过关了，看样子已经好了，收起来了"
STATUS_WORDS = {
    MistakeStatus.OPEN: "在复习",
    MistakeStatus.MASTERED: "已掌握",
    MistakeStatus.RETIRED: "已收起",
}


def lane_of(error_type: str, subject: str) -> str:
    """这道错因走哪条复习路线：学科包里算手误的是 slip，别的（没写错因的也算）是 gap。"""
    return SLIP if load_subject_pack(subject).is_slip(error_type) else GAP


def plan_of(mistake: Mistake) -> tuple[int, ...]:
    """这道错题排在哪几天各重做一次。以前记的没写路线，都按五轮走。"""
    return SLIP_INTERVALS if mistake.lane == SLIP else INTERVALS


def tier_of(mistake: Mistake, sequence: int = 1) -> int:
    """这一次复习的变式题出第几档。

    没学会一类的第一轮先退一档：把基础拆开练踏实了，后面几轮再回到原来的档位。
    手误一类的照原档位：要验的就是细心，不是难度。
    """
    if mistake.lane == GAP and sequence <= 1:
        return max(1, mistake.tier - 1)
    return mistake.tier


def gap(sequence: int, intervals: tuple[int, ...] = INTERVALS) -> int:
    """第 sequence 次复习和上一次隔几天。"""
    return intervals[sequence - 1] - (intervals[sequence - 2] if sequence > 1 else 0)


def passed(score: float) -> bool:
    """这次复习算不算过关。"""
    return score >= REVIEW_PASS


def review_verdict(item) -> tuple[bool, str]:
    """一道复习题算不算过关，一句话说明为什么。

    批改完先照这个告诉学生，收尾时照同一个口径记进复习计划，教练也照这个说。
    """
    ok = passed(item.grading["score"])
    if ok:
        return True, ""
    if not item.grading["result"]["final_correct"]:
        return False, "还没做出来"
    if item.viewed_solution:
        return False, "看了解答"
    if item.max_hint_level >= 2:
        return False, "要了提示"
    return False, "第一遍没做对"


def add(
    db: Session,
    *,
    student_id: int,
    source: str,
    source_id: int,
    origin: str,
    stem: str,
    subject: str = "math",
    kp_ids: list[str] | None = None,
    error_type: str = "",
    tier: int = 3,
    student_answer: str = "",
    first_error_step: int | None = None,
    solution_steps: list[str] | None = None,
    final_answer: str = "",
    photo_artifact_id: int | None = None,
    today: date | None = None,
) -> Mistake | None:
    """记一道错题，并按错因排好复习。同一道题（同一个来源）只记一次；题干是空的不记。"""
    if not stem.strip():
        return None
    student = db.get(Student, student_id)
    if student is None:
        raise ValueError("错题必须属于一个学生")
    existing = db.scalars(
        select(Mistake).where(
            Mistake.student_id == student_id,
            Mistake.source == source,
            Mistake.source_id == source_id,
            Mistake.status != MistakeStatus.RETIRED,
        )
    ).first()
    if existing is not None:
        return existing
    mistake = Mistake(
        student_id=student_id,
        subject=subject,
        source=source,
        source_id=source_id,
        origin=origin,
        kp_ids=list(kp_ids or []),
        error_type=error_type,
        tier=tier,
        stem=stem.strip(),
        student_answer=student_answer.strip(),
        first_error_step=first_error_step,
        solution_steps=list(solution_steps or []),
        final_answer=final_answer,
        photo_artifact_id=photo_artifact_id,
        lane=lane_of(error_type, subject),
        status=MistakeStatus.OPEN,
    )
    db.add(mistake)
    db.flush()
    schedule(db, mistake, cycle=1, today=today)
    return mistake


def schedule(
    db: Session, mistake: Mistake, *, cycle: int, today: date | None = None
) -> list[Review]:
    """给一道错题排一轮复习：从今天起，按它的路线各在几天后一次。"""
    start = today or dates.today()
    student_id = mistake.student_id
    rows = [
        Review(
            student_id=student_id,
            mistake_id=mistake.id,
            cycle=cycle,
            sequence=sequence,
            interval_days=days,
            due_day=dates.add_days(start, days).isoformat(),
            status=ReviewStatus.PENDING,
        )
        for sequence, days in enumerate(plan_of(mistake), start=1)
    ]
    db.add_all(rows)
    db.flush()
    mistake.status = MistakeStatus.OPEN
    mistake.closed_at = None
    return rows


def _push_back(rows: list[Review], start: date, intervals: tuple[int, ...]) -> None:
    """把还没做的几次从 start 起往后排：每一次和上一次隔几天，照原来的间隔。

    只往后挪，不往前挪：晚了做，后面的顺延；提前做了（比如讲评卷子时顺手做了第一次），
    后面的几次不跟着提前。
    """
    anchor = start
    for row in sorted(rows, key=lambda row: row.sequence):
        anchor = max(dates.add_days(anchor, gap(row.sequence, intervals)), dates.parse(row.due_day))
        row.due_day = anchor.isoformat()


def settle(db: Session, review: Review, *, correct: bool) -> Mistake:
    """一次复习做完了。过了就等下一次；没过就把这一轮剩下的作废，从第一天另起一轮。

    过了的这一次要是晚了才做，这一轮后面几次从今天起往后排，间隔不变。
    这条路线的几次都过了，这道错题算掌握。
    """
    mistake = db.get(Mistake, review.mistake_id)
    assert mistake is not None
    today = dates.today()
    review.status = ReviewStatus.DONE if correct else ReviewStatus.SKIPPED
    review.result = "correct" if correct else "wrong"
    review.done_at = utcnow()
    mistake.times_reviewed += 1
    mistake.times_correct += int(correct)
    mistake.last_reviewed_at = review.done_at
    rest = db.scalars(
        select(Review).where(
            Review.mistake_id == mistake.id,
            Review.cycle == review.cycle,
            Review.id != review.id,
            Review.status == ReviewStatus.PENDING,
        )
    ).all()
    if not correct:
        for row in rest:
            row.status = ReviewStatus.SKIPPED
        schedule(db, mistake, cycle=review.cycle + 1, today=today)
        _remember_relapse(db, mistake, review)
    elif not rest:
        mistake.status = MistakeStatus.MASTERED
        mistake.closed_at = review.done_at
        # 这个地方练稳了：挂着它的旧观察（多半是“在这里卡住”那一类）收起来，教练不用再反复提醒。
        memory.overcome(
            db,
            student_id=mistake.student_id,
            kp_ids=mistake.kp_ids,
            why=OVERCOME_WHY,
            save=False,
        )
    else:
        _push_back(rest, today, plan_of(mistake))
    return mistake


def _remember_relapse(db: Session, mistake: Mistake, review: Review) -> None:
    """隔了几天再做又没做出来：记一条观察，下次教他这个知识点时教练知道这道坎还在。

    只记隔三天以上的那几次（第二轮以后）：头一天没过多半是还没记熟，不算规律。
    """
    if review.sequence < 2:
        return
    pack = load_subject_pack(mistake.subject)
    why = pack.error_type_name(mistake.error_type) if mistake.error_type else ""
    name = "、".join(kb.kp_name(db, kp_id) for kp_id in mistake.kp_ids) or "这道题"
    memory.add(
        db,
        student_id=mistake.student_id,
        kind="observation",
        text=f"{name}的错题隔了 {gap(review.sequence, plan_of(mistake))} 天重做又没做出来"
        + (f"，还是错在{why}" if why else ""),
        kp_ids=mistake.kp_ids,
        subject=mistake.subject,
    )


def of_paper_item(db: Session, paper_item_id: int) -> Mistake | None:
    """卷子上的一道题在错题本里的那一道。没记过错题（做对的题、空白卷）就是 None。"""
    return db.scalars(
        select(Mistake).where(
            Mistake.source == "paper_item",
            Mistake.source_id == paper_item_id,
            Mistake.status != MistakeStatus.RETIRED,
        )
    ).first()


def of_item(db: Session, item_id: int) -> Mistake | None:
    """解题辅导里的一道题在错题本里的那一道。没记过错题（他自己做出来了）就是 None。"""
    return db.scalars(
        select(Mistake).where(
            Mistake.source == "session_item",
            Mistake.source_id == item_id,
            Mistake.status != MistakeStatus.RETIRED,
        )
    ).first()


def open_review(db: Session, item: SessionItem) -> Review | None:
    """解题辅导里问完的这道题，接下来能做的那次复习：错题本里有它、还有没做的复习，
    而且这次辅导里还没拿它出过题。

    趁热做的那次复习要到收尾才结算，做完以后看上去还是“没做”。所以要排除这次会话里已经出过题的。
    """
    mistake = of_item(db, item.id)
    if mistake is None:
        return None
    review = pending_review(db, mistake)
    if review is None:
        return None
    used = db.scalars(
        select(SessionItem.id).where(
            SessionItem.session_id == item.session_id, SessionItem.review_id == review.id
        )
    ).first()
    return None if used is not None else review


def pending_review(db: Session, mistake: Mistake) -> Review | None:
    """这道错题接下来要做的那一次复习：还没做的里最早的一次。都做完了就是 None。"""
    return db.scalars(
        select(Review)
        .where(Review.mistake_id == mistake.id, Review.status == ReviewStatus.PENDING)
        .order_by(Review.id)
    ).first()


def _pending(db: Session, student_id: int, *, subject: str | None = None) -> list[Review]:
    """还在复习的错题上没做的复习，先到期的在前。说了 subject 就只看这一科的错题。"""
    query = (
        select(Review)
        .join(Mistake, Mistake.id == Review.mistake_id)
        .where(
            Review.student_id == student_id,
            Review.status == ReviewStatus.PENDING,
            Mistake.status == MistakeStatus.OPEN,
        )
        .order_by(Review.due_day, Review.id)
    )
    if subject:
        query = query.where(Mistake.subject == subject)
    return list(db.scalars(query).all())


def _next_of_each(rows: list[Review]) -> list[Review]:
    """每道错题只留最先到期的那一次：隔了太久没复习，也不能连着做好几道同一道错题的变式。"""
    kept, seen = [], set()
    for row in rows:
        if row.mistake_id not in seen:
            seen.add(row.mistake_id)
            kept.append(row)
    return kept


def due(
    db: Session,
    student_id: int,
    *,
    day: str | None = None,
    subject: str | None = None,
) -> list[Review]:
    """到期该复习的，先到期的在前。没到日期的不算。说了 subject 就只看这一科的。"""
    return _next_of_each(
        [
            row
            for row in _pending(db, student_id, subject=subject)
            if row.due_day <= (day or dates.today().isoformat())
        ]
    )


def next_reviews(db: Session, student_id: int, *, subject: str | None = None) -> list[Review]:
    """还在复习的每道错题的下一次复习，先到期的在前。过了日子没做的也在里面。"""
    return _next_of_each(_pending(db, student_id, subject=subject))


def upcoming(
    db: Session, student_id: int, *, day: str | None = None, subject: str | None = None
) -> list[dict]:
    """还没到期的复习：哪一天有几道。说了 subject 就只看这一科的。"""
    today = day or dates.today().isoformat()
    days: dict[str, dict] = {}
    for row in _next_of_each(_pending(db, student_id, subject=subject)):
        if row.due_day > today:
            entry = days.setdefault(row.due_day, {"due_day": row.due_day, "count": 0})
            entry["count"] += 1
    return list(days.values())


def retire(db: Session, mistake: Mistake, *, note: str = "") -> None:
    """家长把这道错题收起来：不再排复习。记录都留着，想起来了能恢复。"""
    mistake.status = MistakeStatus.RETIRED
    mistake.closed_at = utcnow()
    mistake.note = note.strip()[:200]


def pending_of(db: Session, mistake_id: int) -> list[Review]:
    """这道错题上还没做的复习，按先后。"""
    return list(
        db.scalars(
            select(Review)
            .where(Review.mistake_id == mistake_id, Review.status == ReviewStatus.PENDING)
            .order_by(Review.cycle, Review.sequence)
        ).all()
    )


def restore(db: Session, mistake: Mistake, *, today: date | None = None) -> None:
    """收起的错题放回复习。这一轮里还没做的几次从今天起接着排。"""
    mistake.status = MistakeStatus.OPEN
    mistake.closed_at = None
    mistake.note = ""
    _push_back(pending_of(db, mistake.id), today or dates.today(), plan_of(mistake))


def open_of(db: Session, student_id: int) -> list[Mistake]:
    """错题本里还在复习的错题，新记的在前。"""
    return list(
        db.scalars(
            select(Mistake)
            .where(Mistake.student_id == student_id, Mistake.status == MistakeStatus.OPEN)
            .order_by(Mistake.id.desc())
        ).all()
    )


def of_status(db: Session, student_id: int, status: str, *, subject: str = "") -> list[Mistake]:
    """某个状态的错题，新记的在前。说了 subject 就只看这一科的。"""
    query = select(Mistake).where(Mistake.student_id == student_id, Mistake.status == status)
    if subject:
        query = query.where(Mistake.subject == subject)
    return list(db.scalars(query.order_by(Mistake.id.desc())).all())


def counts(db: Session, student_id: int, *, subject: str = "") -> dict:
    """错题本上的几个数：在复习的、其中今天到期的、已掌握的、收起的。

    说了 subject 就只看这一科的。
    """
    only = Mistake.subject == subject if subject else True
    tally = {
        status: count
        for status, count in db.execute(
            select(Mistake.status, func.count())
            .where(Mistake.student_id == student_id, only)
            .group_by(Mistake.status)
        ).all()
    }
    return {
        "open": tally.get(MistakeStatus.OPEN, 0),
        "due": len(due(db, student_id, subject=subject or None)),
        "mastered": tally.get(MistakeStatus.MASTERED, 0),
        "retired": tally.get(MistakeStatus.RETIRED, 0),
    }


# ---------- 给界面看的 ----------


def _sources(db: Session, mistake: Mistake) -> dict:
    """这道错题是从哪儿来的：能点回去的练习或卷子，题目当时的照片。"""
    if mistake.source == "session_item":
        item = db.get(SessionItem, mistake.source_id)
        if item is None:
            return {}
        photo = db.scalars(
            select(Artifact.id).where(
                Artifact.item_id == item.id, Artifact.kind == ArtifactKind.QUESTION_PHOTO
            )
        ).first()
        return {"session_id": item.session_id, "question_photo_id": photo}
    if mistake.source == "paper_item":
        item = db.get(PaperItem, mistake.source_id)
        return {"paper_id": item.paper_id} if item is not None else {}
    return {}


def entry(db: Session, mistake: Mistake, pack) -> dict:
    """错题本里的一道题：题目、当时的作答、错因、复习排到哪一步、重做过的记录。"""
    reviews = list(
        db.scalars(
            select(Review)
            .where(Review.mistake_id == mistake.id)
            .order_by(Review.cycle, Review.sequence)
        ).all()
    )
    cycle = max((review.cycle for review in reviews), default=0)
    today = dates.today().isoformat()
    current = [review for review in reviews if review.cycle == cycle]
    upcoming = next((review for review in current if review.status == ReviewStatus.PENDING), None)
    history = []
    for review in reviews:
        # 这一轮没过关时，后面几次是作废的，孩子并没有做：不算重做记录。
        if review.status == ReviewStatus.PENDING or review.done_at is None:
            continue
        item = db.get(SessionItem, review.session_item_id) if review.session_item_id else None
        history.append(
            {
                "cycle": review.cycle,
                "sequence": review.sequence,
                "passed": review.result == "correct",
                "done_at": iso_z(review.done_at) if review.done_at else None,
                "session_id": item.session_id if item is not None else None,
            }
        )
    return {
        "id": mistake.id,
        "status": mistake.status,
        "status_word": STATUS_WORDS.get(mistake.status, mistake.status),
        "origin": mistake.origin,
        "created_at": iso_z(mistake.created_at),
        "subject": mistake.subject,
        "subject_name": subject_book.name(mistake.subject),
        "kp_ids": list(mistake.kp_ids),
        "kp_names": [kb.kp_name(db, kp_id) for kp_id in mistake.kp_ids],
        "tier": mistake.tier,
        "tier_name": pack.tier_name(mistake.tier),
        # 走哪条复习路线：轻量复核（手误）还是专项拆解（没学会）。
        "lane": mistake.lane or GAP,
        "lane_word": LANE_WORDS[mistake.lane or GAP],
        "stem": mistake.stem,
        "error_type": mistake.error_type,
        "error_name": pack.error_type_name(mistake.error_type) if mistake.error_type else "",
        "first_error_step": mistake.first_error_step,
        "student_answer": mistake.student_answer,
        "answer_photo_id": mistake.photo_artifact_id,
        "solution_steps": list(mistake.solution_steps),
        "final_answer": mistake.final_answer,
        "times_reviewed": mistake.times_reviewed,
        "times_correct": mistake.times_correct,
        "last_reviewed_at": iso_z(mistake.last_reviewed_at) if mistake.last_reviewed_at else None,
        "note": mistake.note,
        "cycle": cycle,
        # 这一轮的每一次：隔几天、哪天做、过了没。
        "schedule": [
            {
                "sequence": review.sequence,
                "interval_days": review.interval_days,
                "due_day": review.due_day,
                "status": review.status,
                "passed": review.result == "correct" if review.status != "pending" else None,
            }
            for review in current
        ],
        "next": (
            {
                "id": upcoming.id,
                "sequence": upcoming.sequence,
                "due_day": upcoming.due_day,
                "overdue": upcoming.due_day <= today,
            }
            if upcoming is not None
            else None
        ),
        "history": history,
        **_sources(db, mistake),
    }
