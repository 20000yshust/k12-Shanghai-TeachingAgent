"""学生模型：每个知识点练到哪一档、掌握得怎么样。数字全由代码算，模型报的一律不采信。

这个应用面向学有余力的学生，档位的走法按"拔高"来设计：
- 新知识点从"综合应用"起步，不在识记和直接应用上耗时间；
- 档位跟着学生实际做出来的最难一题走：一次会话最多升两档，降只降一档；
- 学不住的时候档位自然会落下来，所以起点高不会把人卡死。

掌握度用 Elo 的想法更新：把题目的难度档当成对手。
做对的比期望多，掌握度就涨；题越难，做对涨得越多，做错跌得越少。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    ItemSource,
    ItemStatus,
    KnowledgePoint,
    PracticeSession,
    SessionItem,
    SessionStatus,
    StudentKpState,
    TierChange,
)
from app.kb import store as kb
from app.llm.usage import utcnow
from app.schemas import iso_z

# 最高的难度档：拔高拓展（竞赛入门、自招、强基风格的题）。
TOP_TIER = 6
# 新知识点从"综合应用"起步。
START_TIER = 3
# 得分不低于这个算"独立做对"：一次做对，没要提示，没看解答。
CLEAN_WIN = 0.99
# 一次会话最多升几档。
MAX_CLIMB = 2
# 一个知识点退档时，沿先修关系往回找几层。
TRACE_DEPTH = 3

# Elo 的步长：一次完全的意外（期望做错却做对），掌握度最多挪 0.4 档。
K = 0.8
LOWEST_RATING = 1.0
HIGHEST_RATING = float(TOP_TIER)


def expected(rating: float, tier: int) -> float:
    """掌握度在 rating 档的学生，做档位 tier 的题，做对的期望。"""
    return 1.0 / (1.0 + 10.0 ** ((tier - rating) / 1.0))


def attempt_score(
    *,
    correct: bool,
    hint_level: int = 0,
    viewed_solution: bool = False,
    attempt: int = 1,
) -> float:
    """一次作答的得分：独立做对是 1，靠提示做对按提示多少给，看了解答或没做对更低。"""
    if not correct:
        return 0.0
    if viewed_solution or hint_level >= 4:
        return 0.2
    if hint_level == 3:
        return 0.4
    if hint_level == 2:
        return 0.6
    if hint_level == 1:
        return 0.75
    return 1.0 if attempt <= 1 else 0.7


def start_tier(tier_cap: int | None = None) -> int:
    """刚开始练一个知识点：从"综合应用"起步，不超过这个知识点在这个年级的最高档。"""
    return max(1, min(START_TIER, tier_cap or START_TIER))


def next_tier(tier: int, direction: str, *, tier_cap: int | None = None) -> int:
    """教练想调难度：一次最多动一档，不越过最高档，由代码执行。

    easier 退一档，harder 升一档，stay 和别的说法都是留在这一档（不越过最高档）。
    """
    ceiling = min(TOP_TIER, tier_cap or TOP_TIER)
    if direction == "easier":
        return max(1, tier - 1)
    if direction == "harder":
        return min(ceiling, tier + 1)
    return min(ceiling, max(1, tier))


def step_up(tier: int, *, tier_cap: int | None = None) -> int:
    """学生独立做对了：下一题上一个台阶。已经在最高档就留在那里。"""
    return min(TOP_TIER, tier_cap or TOP_TIER, tier + 1)


@dataclass(frozen=True)
class Attempt:
    """会话里的一次作答：涉及哪些知识点、第几档、得了多少分。"""

    kp_ids: tuple[str, ...]
    tier: int
    score: float

    @property
    def clean(self) -> bool:
        return self.score >= CLEAN_WIN


@dataclass(frozen=True)
class KpProgress:
    """一行学生知识点状态的纯数据样子，方便算，也算得明白。"""

    rating: float = LOWEST_RATING
    tier: int = 1
    attempts: int = 0
    correct: int = 0
    streak: int = 0

    @classmethod
    def of(cls, row: StudentKpState) -> KpProgress:
        return cls(
            rating=row.rating,
            tier=row.tier,
            attempts=row.attempts,
            correct=row.correct,
            streak=row.streak,
        )

    def write_back(self, row: StudentKpState) -> None:
        row.rating, row.tier = self.rating, self.tier
        row.attempts, row.correct, row.streak = self.attempts, self.correct, self.streak
        row.last_practised_at = utcnow()


def update(progress: KpProgress, *, tier: int, score: float) -> KpProgress:
    """做完一题之后的新状态。"""
    rating = progress.rating + K * (score - expected(progress.rating, tier))
    return replace(
        progress,
        rating=min(HIGHEST_RATING, max(LOWEST_RATING, rating)),
        attempts=progress.attempts + 1,
        correct=progress.correct + (1 if score > 0 else 0),
        streak=progress.streak + 1 if score >= 0.75 else 0,
    )


def tier_move(attempts: Sequence[Attempt], *, tier: int, tier_cap: int | None = None) -> int:
    """一次会话下来，这个知识点的档位动不动。

    - 至少两题，而且三分之二以上是独立做对的：升到独立做对过的最高一档，至少升一档，最多升两档；
    - 至少两题没做出来、而且三分之二以上没做出来：降一档；
    - 其余不动：练得少，或者扶着才做对的，都说明不了什么。
    """
    if len(attempts) < 2:
        return 0
    clean = [attempt.tier for attempt in attempts if attempt.clean]
    weak = sum(1 for attempt in attempts if attempt.score < 0.4)
    target = tier
    if len(clean) * 3 >= len(attempts) * 2:
        target = min(tier + MAX_CLIMB, max(tier + 1, max(clean)))
    elif weak * 3 >= len(attempts) * 2:
        target = tier - 1
    ceiling = min(TOP_TIER, tier_cap or TOP_TIER)
    return min(ceiling, max(1, target)) - tier


# ---------- 存取 ----------


def load(
    db: Session, *, student_id: int, kp_id: str, tier_cap: int | None = None
) -> StudentKpState:
    """这个学生在这个知识点上的状态，没有就按起步值新建（还没存盘）。"""
    row = db.scalars(
        select(StudentKpState).where(
            StudentKpState.student_id == student_id, StudentKpState.kp_id == kp_id
        )
    ).first()
    if row is None:
        # 新建的行还没存盘，列上的默认值此刻读不到，所以起步值在这里写明。
        row = StudentKpState(
            student_id=student_id,
            kp_id=kp_id,
            rating=LOWEST_RATING,
            tier=start_tier(tier_cap),
            attempts=0,
            correct=0,
            streak=0,
        )
    return row


def tier_for(db: Session, *, student_id: int, kp_id: str, tier_cap: int | None = None) -> int:
    """接下来该练第几档：学生在这个知识点上当前练的档位。"""
    return load(db, student_id=student_id, kp_id=kp_id, tier_cap=tier_cap).tier


def move_reason(move: int, attempts: Sequence[Attempt], *, before: int, after: int) -> str:
    """这次档位为什么动了：一句话，数字都是代码数出来的。"""
    clean = [attempt.tier for attempt in attempts if attempt.clean]
    weak = sum(1 for attempt in attempts if attempt.score < 0.4)
    if move > 0 and clean:
        return (
            f"这次 {len(attempts)} 题里 {len(clean)} 题独立做对，最难做到第 {max(clean)} 档："
            f"从第 {before} 档升到第 {after} 档"
        )
    if move < 0:
        return f"这次 {len(attempts)} 题里 {weak} 题没做出来：从第 {before} 档退到第 {after} 档"
    return ""


def trace_back(db: Session, *, student_id: int, kp_id: str, after: int) -> list[dict]:
    """一个知识点退档了，沿先修关系往回找：它要先会的知识点里，上一次也没做出来的，跟着退一档。

    退了的先修再往回找它的先修，最多 TRACE_DEPTH 层。没练过的、上次做对了的，都不动。
    返回跟着退的地方；档位已经改好，没存盘。
    """
    followed: list[dict] = []
    seen = {kp_id}
    frontier = [kp_id]
    for _ in range(TRACE_DEPTH):
        onward: list[str] = []
        for source in frontier:
            for prerequisite in kb.prerequisites(db, source):
                if prerequisite.id in seen:
                    continue
                seen.add(prerequisite.id)
                row = db.scalars(
                    select(StudentKpState).where(
                        StudentKpState.student_id == student_id,
                        StudentKpState.kp_id == prerequisite.id,
                    )
                ).first()
                if row is None or row.attempts == 0 or row.streak > 0 or row.tier <= 1:
                    continue
                row.tier -= 1
                followed.append(
                    {
                        "kp_id": prerequisite.id,
                        "from": row.tier + 1,
                        "to": row.tier,
                        "reason": (
                            f"「{kb.kp_name(db, source)}」退到了第 {after} 档，它要先会"
                            f"「{prerequisite.name}」；{prerequisite.name}上一次没做出来，跟着退一档"
                        ),
                    }
                )
                onward.append(prerequisite.id)
        frontier = onward
    return followed


def record(
    db: Session,
    *,
    student_id: int,
    moves: Sequence[dict],
    session_id: int | None = None,
    decided_by: str = "code",
) -> None:
    """把档位的变化记下来：从第几档到第几档、为什么、谁定的。每一次升降档都有一行。"""
    for move in moves:
        db.add(
            TierChange(
                student_id=student_id,
                session_id=session_id,
                kp_id=move["kp_id"],
                from_tier=move["from"],
                to_tier=move["to"],
                reason=move.get("reason", ""),
                decided_by=move.get("by", decided_by),
            )
        )
    db.commit()


def apply_session(
    db: Session,
    *,
    student_id: int,
    attempts: Sequence[Attempt],
    tier_caps: Mapping[str, int | None] | None = None,
    session_id: int | None = None,
) -> list[dict]:
    """会话结束时，把这次的每一次作答记进学生模型，并结算档位。

    放在收尾时一次算，是因为批改结果在会话结束前还可能被"读错了？"改正；
    收尾之前改正的都算数，收尾之后不再变。

    每一次升档、降档都记一行理由。退了档的知识点沿先修关系往回找（见 trace_back）：
    它要先会、上一次又没做出来的知识点跟着退一档。返回档位动了的地方，给家长看。
    """
    caps = tier_caps or {}
    order = list(dict.fromkeys(kp_id for attempt in attempts for kp_id in attempt.kp_ids))
    moves: list[dict] = []
    mine_of: dict[str, list[Attempt]] = {}
    for kp_id in order:
        mine = [attempt for attempt in attempts if kp_id in attempt.kp_ids]
        mine_of[kp_id] = mine
        row = load(db, student_id=student_id, kp_id=kp_id, tier_cap=caps.get(kp_id))
        progress = KpProgress.of(row)
        for attempt in mine:
            progress = update(progress, tier=attempt.tier, score=attempt.score)
        move = tier_move(mine, tier=progress.tier, tier_cap=caps.get(kp_id))
        before = progress.tier
        progress = replace(progress, tier=progress.tier + move)
        progress.write_back(row)
        db.add(row)
        if move:
            moves.append(
                {
                    "kp_id": kp_id,
                    "from": before,
                    "to": progress.tier,
                    "reason": move_reason(move, mine, before=before, after=progress.tier),
                }
            )
    for move in list(moves):
        if move["to"] < move["from"]:
            moves.extend(
                trace_back(db, student_id=student_id, kp_id=move["kp_id"], after=move["to"])
            )
    record(db, student_id=student_id, moves=moves, session_id=session_id)
    return moves


# 档位是谁定的：系统按作答算的、教练在练习里调的、孩子自己点的。
BY_WORDS = {"code": "系统", "coach": "教练", "student": "孩子"}


def tier_history(db: Session, *, student_id: int, limit: int = 60) -> list[dict]:
    """这个孩子最近的档位变化，新的在前。每一次升降档都在，带着是谁定的、为什么。"""
    rows = db.scalars(
        select(TierChange)
        .where(TierChange.student_id == student_id)
        .order_by(TierChange.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "kp_id": row.kp_id,
            "kp_name": kb.kp_name(db, row.kp_id),
            "from_tier": row.from_tier,
            "to_tier": row.to_tier,
            "reason": row.reason,
            "decided_by": row.decided_by,
            "by_word": BY_WORDS.get(row.decided_by, row.decided_by),
            "session_id": row.session_id,
            # 练习里下一道题的档位调整（教练可以调），还是练完时按表现定下来的档位。
            "in_session": row.item_id is not None,
            "created_at": iso_z(row.created_at),
        }
        for row in rows
    ]


def calibrate(
    db: Session,
    *,
    student_id: int,
    attempts: Sequence[Attempt],
    tier_caps: Mapping[str, int | None] | None = None,
) -> dict[str, int]:
    """拿第一份卷子当起点：按卷面上的对错，给每个知识点定起步练第几档。

    - 卷面上这个知识点的题全对：从做对过的最高一档再往上一档练，不超过这个年级的最高档；
    - 错过，或者只对了一部分：还是从起步档练起，不在低档位耗时间。
    掌握度从起步档起算，再按卷面上的每一题更新一次。
    在卷子的题记进学生模型之后调用。练过的知识点不动，以练习记录为准。返回每个知识点起步的档位。
    """
    caps = tier_caps or {}
    grouped: dict[str, list[Attempt]] = {}
    for attempt in attempts:
        for kp_id in attempt.kp_ids:
            grouped.setdefault(kp_id, []).append(attempt)
    start = {}
    for kp_id, mine in grouped.items():
        cap = caps.get(kp_id)
        row = load(db, student_id=student_id, kp_id=kp_id, tier_cap=cap)
        # 记录比这份卷子还多的知识点是练过的，以练习记录为准。
        if row.attempts > len(mine):
            continue
        clean = [attempt.tier for attempt in mine if attempt.score >= CLEAN_WIN]
        if len(clean) == len(mine):
            tier = min(TOP_TIER, cap or TOP_TIER, max(START_TIER, max(clean) + 1))
        else:
            tier = start_tier(cap)
        # 从头数一遍：上面的 row 里已经记过这些题，再在它上面加就重复了。
        progress = KpProgress(rating=float(START_TIER), tier=tier)
        for attempt in mine:
            progress = update(progress, tier=attempt.tier, score=attempt.score)
        progress.write_back(row)
        db.add(row)
        start[kp_id] = tier
    db.commit()
    lifted = [
        {
            "kp_id": kp_id,
            "from": START_TIER,
            "to": tier,
            "reason": f"第一份卷子上这个知识点的题全对（做到第 {tier - 1} 档），从第 {tier} 档练起",
        }
        for kp_id, tier in start.items()
        if tier > START_TIER
    ]
    record(db, student_id=student_id, moves=lifted)
    return start


# ---------- 近况和习惯：给教练的学习卡用，数字全由代码算 ----------

# 算做题习惯看最近多少道题。少了说明不了什么，多了又是好久以前的事。
HABBIT_WINDOW = 30
HABBIT_LEAST = 5
# 学习卡上带最近几次练习；一个知识点带最近几次的对错和最常见的两个错因。
RECENT_SESSIONS = 3
RECENT_TRIES = 5
ERROR_TYPES_SHOWN = 2
# 要先会的知识点里，最多点名几个不稳的。
SHAKY_SHOWN = 3


@dataclass(frozen=True)
class Solved:
    """一道他自己动手做过、批改过的练习题，学习卡要用的几项。"""

    kp_ids: tuple[str, ...]
    tier: int
    correct: bool
    clean: bool  # 独立做对：没点提示，没看解答
    hint_level: int
    viewed_solution: bool
    attempts: int
    error_type: str = ""
    day: str = ""


def solved_items(
    db: Session,
    *,
    student_id: int,
    subject: str = "",
    limit: int = HABBIT_WINDOW,
    kp_id: str = "",
) -> list[Solved]:
    """最近做过的练习题，新的在前。

    只算自己动手做的题：教练出的和错题的变式。讲评卷子时对错是老师判的，解题辅导的题本来就是
    他不会才带来的（那些另算，见 asked_items），补漏诊断不给提示，都说明不了他平时怎么做题。
    说了 kp_id 就只留涉及这个知识点的题，所以要多翻一些才凑得够。
    """
    conditions = [
        PracticeSession.student_id == student_id,
        SessionItem.status == ItemStatus.GRADED,
        SessionItem.grading.is_not(None),
        SessionItem.paper_item_id.is_(None),
        SessionItem.source.in_([str(ItemSource.COACH), str(ItemSource.REVIEW)]),
        PracticeSession.mode != "diagnose",
    ]
    if subject:
        conditions.append(PracticeSession.subject == subject)
    rows = db.execute(
        select(SessionItem, PracticeSession)
        .join(PracticeSession, SessionItem.session_id == PracticeSession.id)
        .where(*conditions)
        .order_by(PracticeSession.id.desc(), SessionItem.position.desc())
        .limit(limit * (8 if kp_id else 1))
    ).all()
    found: list[Solved] = []
    for item, practice in rows:
        if kp_id and kp_id not in (item.kp_ids or []):
            continue
        grading = item.grading or {}
        result = grading.get("result") or {}
        found.append(
            Solved(
                kp_ids=tuple(grading.get("kp_ids") or item.kp_ids or ()),
                tier=int(grading.get("tier") or item.tier),
                correct=bool(result.get("final_correct")),
                clean=float(grading.get("score") or 0) >= CLEAN_WIN,
                hint_level=item.max_hint_level,
                viewed_solution=item.viewed_solution,
                attempts=item.attempts,
                error_type=result.get("error_type") or "",
                day=dates.local_day(practice.ended_at or practice.created_at).isoformat(),
            )
        )
        if len(found) >= limit:
            break
    return found


def habits_of(items: Sequence[Solved]) -> dict[str, int]:
    """最近这批题上数得出来的几件事。"""
    return {
        "count": len(items),
        "clean": sum(1 for item in items if item.clean),
        # 靠提示或者自己改了一遍才做对的；看解答的那类单独数。
        "helped": sum(
            1 for item in items if item.correct and not item.clean and not item.viewed_solution
        ),
        "viewed": sum(1 for item in items if item.viewed_solution),
        "wrong": sum(1 for item in items if not item.correct),
        # 没做出来，提示也没点、解答也没看：一声不吭。
        "silent": sum(
            1
            for item in items
            if not item.correct and not item.hint_level and not item.viewed_solution
        ),
    }


@dataclass(frozen=True)
class KpHistory:
    """一个知识点的练习历史，学习卡要用的。"""

    row: StudentKpState | None
    started: int | None  # 第一次记下的档位；一次也没动过档位就是 None
    recent: list[Solved]  # 最近的几次，新的在前
    errors: list[tuple[str, int]]  # 做错时的错因和次数，多的在前


def kp_history(db: Session, *, student_id: int, kp_id: str, tries: int = RECENT_TRIES) -> KpHistory:
    """这个学生在这个知识点上练过什么、对错过什么。没有记录就都是空的。"""
    row = db.scalars(
        select(StudentKpState).where(
            StudentKpState.student_id == student_id, StudentKpState.kp_id == kp_id
        )
    ).first()
    first = db.scalars(
        select(TierChange)
        .where(TierChange.student_id == student_id, TierChange.kp_id == kp_id)
        .order_by(TierChange.id)
    ).first()
    mine = solved_items(db, student_id=student_id, kp_id=kp_id, limit=50)
    counted: dict[str, int] = {}
    for item in mine:
        if item.error_type and not item.correct:
            counted[item.error_type] = counted.get(item.error_type, 0) + 1
    return KpHistory(
        row=row,
        started=first.from_tier if first is not None else None,
        recent=mine[:tries],
        errors=sorted(counted.items(), key=lambda entry: (-entry[1], entry[0])),
    )


# 学习卡上带他带这个知识点的题来问过几回，最多列最近几回。
ASKED_SHOWN = 3


@dataclass(frozen=True)
class Asked:
    """他带来问过的一道题，学习卡要用的几项。"""

    day: str
    correct: bool  # 最后交的那份作答对不对；没交过是 False
    graded: bool  # 交没交过作答
    clean: bool  # 自己想出来的：没点提示，没看解答
    hint_level: int
    viewed_solution: bool
    error_type: str = ""
    first_error_step: int | None = None


def asked_items(
    db: Session, *, student_id: int, kp_id: str, limit: int = ASKED_SHOWN, skip: int = 0
) -> list[Asked]:
    """他带着考这个知识点的题来问过的记录，新的在前。

    只算真的问下去过的：交过作答、点过提示，或者看过讲解。一上来就说“不做了”的不算。
    skip 是手上正在问的那一道：它不是“以前问过”。
    """
    rows = db.execute(
        select(SessionItem, PracticeSession)
        .join(PracticeSession, SessionItem.session_id == PracticeSession.id)
        .where(
            PracticeSession.student_id == student_id,
            SessionItem.source == str(ItemSource.PHOTO),
            SessionItem.status != ItemStatus.VOID,
            SessionItem.id != skip,
            or_(
                SessionItem.grading.is_not(None),
                SessionItem.viewed_solution.is_(True),
                SessionItem.max_hint_level > 0,
            ),
        )
        .order_by(PracticeSession.id.desc(), SessionItem.position.desc())
        .limit(60)
    ).all()
    found: list[Asked] = []
    for item, practice in rows:
        grading = item.grading or {}
        if kp_id not in (grading.get("kp_ids") or item.kp_ids or []):
            continue
        result = grading.get("result") or {}
        found.append(
            Asked(
                day=dates.local_day(practice.ended_at or practice.created_at).isoformat(),
                correct=bool(result.get("final_correct")),
                graded=item.grading is not None,
                clean=bool(result.get("final_correct"))
                and float(grading.get("score") or 0) >= CLEAN_WIN,
                hint_level=item.max_hint_level,
                viewed_solution=item.viewed_solution,
                error_type=result.get("error_type") or "",
                first_error_step=result.get("first_error_step"),
            )
        )
        if len(found) >= limit:
            break
    return found


def shaky_prerequisites(
    db: Session, *, student_id: int, kp_ids: Sequence[str], limit: int = SHAKY_SHOWN
) -> list[tuple[str, StudentKpState]]:
    """练这几个知识点要先会的里面，他练过、可最近一次没做出来的。

    返回（名字，状态），最多 limit 个。
    """
    found: list[tuple[str, StudentKpState]] = []
    seen: set[str] = set()
    for kp_id in kp_ids:
        for prerequisite in kb.prerequisites(db, kp_id):
            if prerequisite.id in seen:
                continue
            seen.add(prerequisite.id)
            row = db.scalars(
                select(StudentKpState).where(
                    StudentKpState.student_id == student_id,
                    StudentKpState.kp_id == prerequisite.id,
                )
            ).first()
            # streak 大于 0 是最近连着做对；一次都没练过的 row 不存在。
            if row is None or row.attempts == 0 or row.streak > 0:
                continue
            found.append((prerequisite.name, row))
            if len(found) == limit:
                return found
    return found


@dataclass(frozen=True)
class Recent:
    """一次练完的练习，学习卡用。"""

    day: str
    practised: list[str]  # 练了哪些知识点
    items: int
    solved: int
    moves: list[str]  # 档位动了的知识点和动到了第几档，一句话一条
    mood: str = ""  # 那次收尾时记下的状态
    suggestion: str = ""  # 那次留给下次的建议


def _moved(move: Mapping) -> str:
    return f"「{move['name']}」{'升' if move['to'] > move['from'] else '退'}到第 {move['to']} 档"


def recent_sessions(
    db: Session, *, student_id: int, subject: str, limit: int = RECENT_SESSIONS
) -> list[Recent]:
    """这一科最近几次练完的练习，新的在前。只看有小结的；课外探索不算练习。"""
    rows = db.scalars(
        select(PracticeSession)
        .where(
            PracticeSession.student_id == student_id,
            PracticeSession.subject == subject,
            PracticeSession.status == SessionStatus.ENDED,
            PracticeSession.mode != "explore",
            PracticeSession.summary.is_not(None),
        )
        .order_by(PracticeSession.id.desc())
        .limit(limit)
    ).all()
    found = []
    for row in rows:
        summary = row.summary or {}
        stats = summary.get("stats") or {}
        moves = []
        for move in summary.get("moves") or []:
            name = kb.kp_name(db, move.get("kp_id", ""))
            moves.append(_moved({**move, "name": name}))
        found.append(
            Recent(
                day=dates.local_day(row.ended_at or row.created_at).isoformat(),
                practised=list(summary.get("what_practised") or []),
                items=int(stats.get("items") or 0),
                solved=int(stats.get("solved") or 0),
                moves=moves,
                mood=" ".join((summary.get("student_mood") or "").split()),
                suggestion=" ".join((summary.get("next_suggestion") or "").split()),
            )
        )
    return found


# 练稳和不稳的口径：至少练两次；八成做对算稳，一半不到算不稳。
LEAST_TRIES = 2


def steady(row: StudentKpState) -> bool:
    """这个知识点他练稳了没有：做对的占八成以上。练没练够次数由调用方看。"""
    return row.correct * 5 >= row.attempts * 4


def unsteady(row: StudentKpState) -> bool:
    return row.correct * 2 < row.attempts


def strong_and_weak(
    db: Session, *, student_id: int, subject: str, skip: Sequence[str] = (), limit: int = 3
) -> tuple[list[str], list[str]]:
    """这一科里他已经练稳的、还不稳的知识点名字，各最多 limit 个。

    只练过一次的什么都说明不了，不放进来。
    """
    names = dict(
        db.execute(
            select(KnowledgePoint.id, KnowledgePoint.name).where(KnowledgePoint.subject == subject)
        ).all()
    )
    rows = db.scalars(
        select(StudentKpState).where(
            StudentKpState.student_id == student_id,
            StudentKpState.kp_id.in_(list(names)),
        )
    ).all()
    tried = [row for row in rows if row.kp_id not in set(skip) and row.attempts >= LEAST_TRIES]
    strong = sorted((row for row in tried if steady(row)), key=lambda row: -row.rating)
    weak = sorted(
        (row for row in tried if unsteady(row)), key=lambda row: row.correct / row.attempts
    )
    return (
        [names[row.kp_id] for row in strong[:limit]],
        [names[row.kp_id] for row in weak[:limit]],
    )
