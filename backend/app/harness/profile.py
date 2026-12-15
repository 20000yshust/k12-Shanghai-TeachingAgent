# 作者: Niles Yang，商用必究
"""学科画像：这一科现在大概什么水平、强在哪、这阵子涨了多少。全由代码按记录算，不问模型。

分数是 0–100，100 分是清北水平。每个练过的知识点有一段掌握度（1–6 档的尺度，见 student_model），
按一张换算表折成分：稳做哪一档的题，就是哪一档的分。一科的分是这些知识点的平均。

掌握度是按记录重新走出来的：每次练习、每份卷子上的每一道题都记着对错、第几档、用没用提示，
照学生模型的算法从头记一遍，就知道“到这一天为止他会什么”。所以画像不存：打开页面时现算，
练完一次、录完一份卷子，自己就更新了；增长曲线是每过完一天留下的那个分。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    Artifact,
    ArtifactKind,
    ExploreTopic,
    GradeMove,
    ItemSource,
    ItemStatus,
    KnowledgePoint,
    Mistake,
    Paper,
    PaperItem,
    PaperStatus,
    PracticeSession,
    Report,
    ReportKind,
    Review,
    ReviewStatus,
    SessionItem,
    SessionStatus,
    SessionTurn,
    Speaker,
    Student,
    StudentKpState,
    TurnKind,
)
from app.grades import grade_label, grade_name
from app.harness import memory, planning, progress, promotion, student_model
from app.harness import subjects as subject_book
from app.harness.papers import SCORES
from app.harness.sessions import BLANK_HANDIN
from app.kb import store as kb
from app.packs import StageConfig, stage_for_grade
from app.schemas import iso_z

# 稳做哪一档的题，折成多少分。100 分是清北水平，尺子和考试对齐：
# 60 是及格线，75 是良好，85 是优秀，95 往上才是清北水平。
# 中档题（综合应用）稳了，只到及格线上一点；较难的题（变式迁移）稳了才是良好；
# 压轴稳了才是优秀；拔高拓展（竞赛入门、自招、强基风格）也稳了，才是满分。
# 觉得偏严或偏松，改这张表就行：画像不存分数，改完再打开页面就是新的。
TIER_SCORES: dict[int, float] = {1: 35, 2: 50, 3: 65, 4: 80, 5: 92, 6: 100}
# 几分往上算哪一档：(下限, 名字, 这意味着什么)。
BANDS: tuple[tuple[float, str, str], ...] = (
    (35, "打基础", "识记这一档的题稳了"),
    (60, "扎实", "综合应用的题稳了，中档题拿得下，相当于考试的及格线"),
    (75, "良好", "变式迁移的题开始稳了，较难的题拿得下"),
    (85, "优秀", "变式迁移稳了，压轴题也动得了笔"),
    (95, "清北水平", "压轴题稳了，拔高拓展的题也能做"),
)
# 没练过的知识点先当他会“直接应用”，有记录了再按记录走。
# 学生模型出题时从最底下起算，那是给排档位用的；画像要的是“他大概会什么”，
# 刚做对一道题不该还被算成几乎什么都不会。
PRIOR_RATING = 2.0
# 样本比这还少的时候，分数只是初步的。
FRESH_KPS = 5
FRESH_ITEMS = 10
# 坚持：平均每个星期练几回算满。好奇：提问、探索、求助加起来满几次算满。
SESSIONS_A_WEEK = 3
CURIOUS_FULL = 10
# 近四个星期算“这阵子”。
RECENT_DAYS = 28
# 提分最快列几个知识点；教练的观察列几条。
MOVE_LIMIT = 3
NOTE_LIMIT = 3
NOTE_KINDS = ("observation", "conclusion", "interest")
NOTE_WORDS = {"observation": "教练的观察", "conclusion": "长期结论", "interest": "他想弄明白的"}
STATUS_WORDS = {"mastered": "稳", "shaky": "不稳", "missing": "不会"}

# 里程碑：编号、图标、名字、怎样才能拿到。
MILESTONES: tuple[tuple[str, str, str, str], ...] = (
    ("first", "🏁", "第一次练完", "做完一次练习就有了"),
    ("items10", "✏️", "做满 10 道题", "练习里累计做完 10 道题"),
    ("items50", "📚", "做满 50 道题", "练习里累计做完 50 道题"),
    ("kps10", "🗺️", "测到 10 个知识点", "做过题的知识点满 10 个"),
    ("tier4", "🧗", "敢啃硬骨头", "第一次独立做出变式迁移（第 4 档）的题"),
    ("tier5", "🏔️", "压轴登场", "第一次独立做出压轴（第 5 档）的题"),
    ("band75", "🥉", "上到良好", "画像分第一次到 75"),
    ("band85", "🥈", "上到优秀", "画像分第一次到 85"),
    ("band95", "🥇", "摸到清北线", "画像分第一次到 95"),
    ("week3", "📅", "进入节奏", "一个星期里练满 3 回"),
    ("reviews10", "🧹", "错题克星", "错题复习过关 10 次"),
    ("explore3", "🔍", "好奇心", "探索过 3 个课外话题"),
)
# 拿到哪个里程碑要看画像分：编号、分数线。
BAND_GOALS = (("band75", 75), ("band85", 85), ("band95", 95))


@dataclass(frozen=True)
class Piece:
    """一道做过的题：哪天做的、考哪些知识点、第几档、得了多少分，孩子是怎么做出来的。"""

    at: datetime
    subject: str
    kp_ids: tuple[str, ...]
    tier: int
    score: float
    # 这次最后做对了没有：练习里的题看批改结果，卷子上的题看老师的记号。
    solved: bool
    practice: bool  # 练习里做的；卷子上的题是 False
    session_id: int | None = None
    paper_id: int | None = None
    position: int = 0

    @property
    def clean(self) -> bool:
        """独立做对：一次做对，没要提示，没看解答。"""
        return self.score >= student_model.CLEAN_WIN

    @property
    def day(self) -> date:
        return planning.local_day(self.at)


@dataclass
class Record:
    """一个孩子做过的题（各科都有，按先后排好）、他的每一次练习。画像都从这里算。"""

    sessions: list[PracticeSession]
    pieces: list[Piece]
    kps: dict[str, KnowledgePoint]
    # 哪几份卷子是某一科的第一份（卷子编号 → 那一科）：它上面的题按起点算，
    # 见 student_model.calibrate。
    first_papers: dict[int, str]
    # 每一次练习里交了几回作业（打字、拍照、空着交）。交作业在对话记录里也占一句学生的话，
    # 可那不是在跟教练说话：算“说过几次话”时要扣掉。
    handed: dict[int, int]
    # 每一科有几道题没交就过去了（空着交、看了解答没做、换掉了、时间到了）：学科 → 道数。
    # 学生模型不记这些题，所以不进分数；画像里说一声。
    unfinished: dict[str, int]


# ---------- 读记录 ----------


def _belong(
    kp_ids: Sequence[str], subject: str, kps: Mapping[str, KnowledgePoint]
) -> tuple[str, tuple[str, ...]] | None:
    """这道题算哪一科的、考其中的哪些知识点：照练习（或卷子）记的学科，照原来的顺序，不重复。

    标的知识点一个都不是这一科的（标错了，或者拍来的题跨了科），就照知识点自己的学科算，
    不白白扔掉这道题。知识库里已经没有的编号不算。
    """
    own = tuple(dict.fromkeys(kp_id for kp_id in kp_ids if kp_id in kps))
    if not own:
        return None
    if not any(kps[kp_id].subject == subject for kp_id in own):
        subject = kps[own[0]].subject
    return subject, tuple(kp_id for kp_id in own if kps[kp_id].subject == subject)


def load(db: Session, student: Student) -> Record:
    """这个孩子做过的每一道题：结束过的练习里的，和入库了的卷子上的。按先后排好。"""
    sessions = list(
        db.scalars(
            select(PracticeSession)
            .where(
                PracticeSession.student_id == student.id,
                PracticeSession.status == SessionStatus.ENDED,
                PracticeSession.ended_at.is_not(None),
            )
            .order_by(PracticeSession.ended_at, PracticeSession.id)
        ).all()
    )
    session_ids = [session.id for session in sessions]
    by_session: dict[int, list[SessionItem]] = {}
    skipped: list[SessionItem] = []
    if sessions:
        # 批改过的题是证据。练习结束了还没批改的（空着交、看了解答没做、换掉了、时间到了）只记道数。
        for item in db.scalars(
            select(SessionItem)
            .where(SessionItem.session_id.in_(session_ids))
            .order_by(SessionItem.position, SessionItem.id)
        ).all():
            if item.status == ItemStatus.VOID:
                continue
            if item.grading:
                by_session.setdefault(item.session_id, []).append(item)
            else:
                skipped.append(item)
    papers = list(
        db.scalars(
            select(Paper)
            .where(Paper.student_id == student.id, Paper.status == PaperStatus.READY)
            .order_by(Paper.id)
        ).all()
    )
    by_paper: dict[int, list[PaperItem]] = {}
    if papers:
        for item in db.scalars(
            select(PaperItem)
            .where(PaperItem.paper_id.in_([paper.id for paper in papers]))
            .order_by(PaperItem.position, PaperItem.id)
        ).all():
            by_paper.setdefault(item.paper_id, []).append(item)
    wanted = (
        {
            kp_id
            for items in by_session.values()
            for item in items
            for kp_id in (item.grading or {}).get("kp_ids") or []
        }
        | {kp_id for items in by_paper.values() for item in items for kp_id in item.kp_ids or []}
        | {kp_id for item in skipped for kp_id in item.kp_ids or []}
    )
    kps = (
        {
            kp.id: kp
            for kp in db.scalars(select(KnowledgePoint).where(KnowledgePoint.id.in_(wanted))).all()
        }
        if wanted
        else {}
    )
    pieces: list[Piece] = []
    for session in sessions:
        for item in by_session.get(session.id, []):
            grading = item.grading or {}
            found = _belong(grading.get("kp_ids") or [], session.subject, kps)
            if found is None:
                continue
            subject, kp_ids = found
            pieces.append(
                Piece(
                    at=session.ended_at or session.updated_at,
                    subject=subject,
                    kp_ids=kp_ids,
                    tier=int(grading.get("tier") or item.tier),
                    score=float(grading.get("score") or 0.0),
                    solved=bool((grading.get("result") or {}).get("final_correct")),
                    practice=True,
                    session_id=session.id,
                    position=item.position,
                )
            )
    for paper in papers:
        for item in by_paper.get(paper.id, []):
            if item.mark not in SCORES:
                continue
            found = _belong(item.kp_ids or [], paper.subject, kps)
            if found is None:
                continue
            subject, kp_ids = found
            pieces.append(
                Piece(
                    at=paper.confirmed_at or paper.updated_at or paper.created_at,
                    subject=subject,
                    kp_ids=kp_ids,
                    tier=int(item.tier),
                    score=SCORES[item.mark],
                    solved=item.mark == "correct",
                    practice=False,
                    paper_id=paper.id,
                    position=item.position,
                )
            )
    # 收尾时才把一次练习的题记进学生模型，所以同一时刻先记练习，再记卷子。
    pieces.sort(key=lambda piece: (piece.at, 0 if piece.practice else 1, piece.position))
    owners = {session.id: session.subject for session in sessions}
    unfinished: dict[str, int] = {}
    for item in skipped:
        found = _belong(item.kp_ids or [], owners.get(item.session_id, "math"), kps)
        if found is not None:
            unfinished[found[0]] = unfinished.get(found[0], 0) + 1
    handed: dict[int, int] = {}
    if sessions:
        for session_id, times in db.execute(
            select(Artifact.session_id, func.count())
            .where(
                Artifact.student_id == student.id,
                Artifact.session_id.in_(session_ids),
                Artifact.item_id.is_not(None),
                Artifact.kind.in_([ArtifactKind.ANSWER_TEXT, ArtifactKind.WORK_PHOTO]),
            )
            .group_by(Artifact.session_id)
        ).all():
            handed[session_id] = times
        for session_id, times in db.execute(
            select(SessionTurn.session_id, func.count())
            .where(
                SessionTurn.session_id.in_(session_ids),
                SessionTurn.speaker == Speaker.STUDENT,
                SessionTurn.kind == TurnKind.MESSAGE,
                SessionTurn.text == BLANK_HANDIN,
            )
            .group_by(SessionTurn.session_id)
        ).all():
            handed[session_id] = handed.get(session_id, 0) + times
    first_papers = {
        paper_id: subject
        for paper_id, subject in db.execute(
            select(Report.source_id, Report.subject)
            .where(
                Report.student_id == student.id,
                Report.kind == ReportKind.BASELINE,
                Report.source_id.is_not(None),
            )
            .order_by(Report.id)
        ).all()
    }
    return Record(sessions, pieces, kps, first_papers, handed, unfinished)


# ---------- 把记录重新走一遍 ----------


def _settle(
    group: Sequence[Piece],
    ratings: dict[str, float],
    count: dict[str, int],
    *,
    prior: float,
) -> None:
    """把这一道题（或这几道题）按学生模型的算法记到它考的每个知识点上。"""
    for kp_id in dict.fromkeys(kp_id for piece in group for kp_id in piece.kp_ids):
        progress = student_model.KpProgress(rating=ratings.get(kp_id, prior))
        mine = [piece for piece in group if kp_id in piece.kp_ids]
        for piece in mine:
            progress = student_model.update(progress, tier=piece.tier, score=piece.score)
        ratings[kp_id] = progress.rating
        count[kp_id] = count.get(kp_id, 0) + len(mine)


def _first_paper(
    group: Sequence[Piece], ratings: dict[str, float], count: dict[str, int], *, prior: float
) -> None:
    """这一科的第一份卷子：上面没练过的知识点照卷面从头算（从起步档起算），练过的照常往下记。"""
    for kp_id in dict.fromkeys(kp_id for piece in group for kp_id in piece.kp_ids):
        mine = [piece for piece in group if kp_id in piece.kp_ids]
        if count.get(kp_id):
            _settle(mine, ratings, count, prior=prior)
            continue
        progress = student_model.KpProgress(rating=float(student_model.START_TIER))
        for piece in mine:
            progress = student_model.update(progress, tier=piece.tier, score=piece.score)
        ratings[kp_id] = progress.rating
        count[kp_id] = len(mine)


def _opening(piece: Piece, openings: Mapping[int, str]) -> bool:
    """这道题在不在某一科的第一份卷子上。"""
    return piece.paper_id is not None and openings.get(piece.paper_id) == piece.subject


def _units(pieces: Sequence[Piece], openings: Mapping[int, str]) -> list[tuple[list[Piece], bool]]:
    """记录分成一小块一小块：练习里的一道题一块；起点卷子上这一科的题挨在一起，合成一块。"""
    units: list[tuple[list[Piece], bool]] = []
    index = 0
    while index < len(pieces):
        piece = pieces[index]
        opening = _opening(piece, openings)
        if opening:
            group = [
                item
                for item in pieces[index:]
                if item.paper_id == piece.paper_id and item.subject == piece.subject
            ]
        else:
            group = [piece]
        units.append((group, opening))
        index += len(group)
    return units


def walk(
    pieces: Sequence[Piece],
    *,
    first_papers: Mapping[int, str] | None = None,
    prior: float = PRIOR_RATING,
) -> tuple[list[dict], dict[str, float], dict[str, int]]:
    """按先后把记录重新走一遍。返回每过完一天的画像分（连同那时每个知识点的掌握度）、
    此时每个知识点的掌握度、各做过几道题。

    某一天的分只用那一天及以前做过的题算。first_papers 说哪几份卷子是某一科的第一份。
    prior 换成学生模型的起算点（LOWEST_RATING），走出来的掌握度和库里存的应该是同一个数。
    """
    ratings: dict[str, float] = {}
    count: dict[str, int] = {}
    points: list[dict] = []
    day: date | None = None
    for group, opening in _units(pieces, first_papers or {}):
        when = group[0].day
        if day is not None and when != day:
            # 前一天过完了，先记下那时候的分，再记新的一天的题。
            points.append(_point(day, ratings, count))
        settle = _first_paper if opening else _settle
        settle(group, ratings, count, prior=prior)
        day = when
    if day is not None:
        points.append(_point(day, ratings, count))
    return points, ratings, count


def _point(day: date, ratings: Mapping[str, float], count: Mapping[str, int]) -> dict:
    """过完这一天的画像分。score 是页面上画的（按做过几道题打了折）；raw 是没打折的，
    算“涨了多少”时两头都用没打折的，涨的才是掌握度，不是证据变多了。
    """
    return {
        "day": day.isoformat(),
        "score": score_of(ratings, count),
        "raw": score_of(ratings),
        "ratings": dict(ratings),
    }


# ---------- 折成分 ----------


def level_score(rating: float) -> float:
    """一段掌握度折成分：整档照表，两档之间按比例。"""
    top = student_model.TOP_TIER
    rating = min(float(top), max(1.0, rating))
    low = int(rating)
    if low >= top:
        return TIER_SCORES[top]
    return TIER_SCORES[low] + (rating - low) * (TIER_SCORES[low + 1] - TIER_SCORES[low])


def held(rating: float, done: int) -> float:
    """这个知识点“稳做哪一档”，先按做过几道题打折。

    一道题的对错有运气。只做过一道的，掌握度往“还没练过”的起点收回一半；做过两道的收回三分之一；
    做得越多，越接近记录算出来的那个数。所以只做对一道，分数上不去多少。
    """
    return PRIOR_RATING + (rating - PRIOR_RATING) * done / (done + 1)


def score_of(
    ratings: Mapping[str, float] | Sequence[float],
    counts: Mapping[str, int] | None = None,
) -> float | None:
    """一科的画像分：每个练过的知识点的分取平均。一个都没练过就是 None。

    counts 是各做过几道题：给了就先按证据打折（见 held），没给就按记录算出来的掌握度直接折。
    """
    if not ratings:
        return None
    pairs = list(ratings.items()) if isinstance(ratings, Mapping) else [(None, r) for r in ratings]
    values = [
        level_score(held(rating, counts[kp_id]))
        if counts is not None and counts.get(kp_id)
        else level_score(rating)
        for kp_id, rating in pairs
    ]
    return round(sum(values) / len(values), 1)


def ruler(stage: StageConfig | None) -> dict:
    """画像分的尺子按学段怎么叫：85 分叫什么、满分是哪个水平、95 分那条线叫什么（见 stages.yaml）。

    六年级、初中生不该听高考的标准：初中满分说成“竞赛拓展水平”，85 分说成“校内优秀”。
    没给学段的按高中说。
    """
    return {
        "excellent": stage.scale_excellent if stage else "优秀",
        "top": stage.scale_top if stage else "清北水平",
        "line": stage.scale_line if stage else "清北线",
    }


def _bands(stage: StageConfig | None) -> tuple[tuple[float, str, str], ...]:
    """几档的名字：最上面两档跟着学段走。"""
    words = ruler(stage)
    return tuple(
        (floor, words["excellent"] if floor == 85 else words["top"] if floor == 95 else name, note)
        for floor, name, note in BANDS
    )


def band_of(score: float | None, stage: StageConfig | None = None) -> dict | None:
    """这个分在哪一档，离上一档还差多少。"""
    if score is None:
        return None
    bands = _bands(stage)
    floor, name, note = ([band for band in bands if band[0] <= score] or [bands[0]])[-1]
    ahead = [band for band in bands if band[0] > max(score, floor)]
    return {
        "name": name,
        "floor": floor,
        "note": note,
        "next": (
            {"name": ahead[0][1], "floor": ahead[0][0], "gap": round(ahead[0][0] - score, 1)}
            if ahead
            else None
        ),
    }


# ---------- 能力六边形 ----------


def ceiling(practice: Sequence[Piece], papers: int = 0) -> tuple[float, str]:
    """独立做到过第几档，折成掌握度；再给一句话说明是怎么算的。

    一次独立做对不算数，两回才算；比它高一档的独立做对过一回，往上算半档。
    每一档都只对过一回的，按对过的最高一档的低一档算。
    """
    clean = sorted(piece.tier for piece in practice if piece.clean)
    if not clean:
        return (
            0.0,
            "卷子是老师批的，看不出是不是自己想出来的；在这里做几道题就有了"
            if papers
            else "还没有独立做对过",
        )
    solid = [tier for tier in TIER_SCORES if sum(1 for own in clean if own >= tier) >= 2]
    if not solid:
        return (
            max(1.0, clean[-1] - 1.0),
            f"第 {clean[-1]} 档的题只独立做对过一回，先按低一档算",
        )
    top = max(solid)
    lone = top < student_model.TOP_TIER and sum(1 for own in clean if own >= top + 1) == 1
    word = f"第 {top} 档以上的题独立做对过两回以上"
    return top + (0.5 if lone else 0.0), word + ("，再高一档也做对过一回" if lone else "")


def _facets(
    practice: Sequence[Piece],
    sessions: Sequence[PracticeSession],
    states: Mapping[str, StudentKpState],
    *,
    turns: int,
    topics: int,
    helps: int,
    today: date,
    papers: int = 0,
) -> list[dict]:
    """能力六边形的六条边。准确、独立、挑战、稳定看做题；坚持、好奇看平常怎么学。

    papers 是只录过卷子、还没在这里做过题时卷子的份数：那几条边还是空的，可原因不是“没交过题”，
    是卷子上的作答看不出他怎么做题。说明里照实说。
    """
    total = len(practice)
    solved = sum(piece.solved for piece in practice)
    clean = sum(piece.clean for piece in practice)
    reach, word = ceiling(practice, papers)
    repeat = [row for row in states.values() if row.attempts >= 2]
    solid = sum(1 for row in repeat if row.streak >= 2)
    days = sorted(planning.local_day(session.ended_at) for session in sessions)
    recent = [day for day in days if (today - day).days < RECENT_DAYS]
    effort = None
    if days:
        # 刚开始练的按已经过的日子算，不按满四个星期算。
        weeks = max(0.5, min(RECENT_DAYS, (today - days[0]).days + 1) / 7)
        effort = round(min(100.0, 100.0 * len(recent) / (SESSIONS_A_WEEK * weeks)))
    units = turns + topics + helps
    return [
        {
            "id": "accuracy",
            "name": "准确",
            "value": round(100.0 * solved / total) if total else None,
            "note": (
                f"交上去的 {total} 道题，做出来 {solved} 道"
                if total
                else "卷子上的作答不算这一项，在这里做几道题就有了"
                if papers
                else "还没交过题"
            ),
        },
        {
            "id": "independence",
            "name": "独立",
            "value": round(100.0 * clean / solved) if solved else None,
            "note": (
                f"做出来的 {solved} 道里，{clean} 道没要提示、没看解答"
                if solved
                else "卷子是老师批的，看不出是不是自己想出来的；在这里做几道题就有了"
                if papers
                else "还没有自己做出来的题"
            ),
        },
        {
            "id": "challenge",
            "name": "挑战",
            "value": round(level_score(reach)) if clean else None,
            "note": word,
        },
        {
            "id": "steadiness",
            "name": "稳定",
            "value": round(100.0 * solid / len(repeat)) if repeat else None,
            "note": (
                f"练过两回以上的 {len(repeat)} 个知识点里，{solid} 个连着做对"
                if repeat
                else "练过两回以上才看得出稳不稳"
                if papers
                else "还没有知识点练到第二回"
            ),
        },
        {
            "id": "effort",
            "name": "坚持",
            "value": effort,
            "note": f"近四个星期练了 {len(recent)} 回" if days else "还没有练完过",
        },
        {
            "id": "curiosity",
            "name": "好奇",
            "value": round(min(100.0, 100.0 * units / CURIOUS_FULL)),
            "note": f"探索过 {topics} 个话题，练的时候说过 {turns} 次话，求助过 {helps} 次",
        },
    ]


# ---------- 强在哪、弱在哪 ----------


def _folded(ratings: Mapping[str, float], count: Mapping[str, int] | None, kp_id: str) -> float:
    """一个知识点现在折多少分：按做过几道题打过折的。"""
    rating = ratings[kp_id]
    return level_score(rating if count is None else held(rating, count.get(kp_id, 0)))


def _order(kp_id: str, kps: Mapping[str, KnowledgePoint]) -> tuple[int, str]:
    point = kps.get(kp_id)
    return (point.grade if point is not None else 0, kp_id)


def _chapter(point: KnowledgePoint | None) -> str:
    """这一章在图上叫什么：有册名的去掉册名（“必修第二册 第 5 章 …”太长）。"""
    if point is None:
        return "其他"
    volume = kb.chapter_volume(point.chapter)
    return point.chapter[len(volume) + 1 :] if volume else (point.chapter or "其他")


def _strands(
    kps: Mapping[str, KnowledgePoint],
    ratings: Mapping[str, float],
    count: Mapping[str, int] | None = None,
) -> list[dict]:
    """分板块看：每一板块练过的知识点平均多少分。练过的只落在一个板块里的，改按章看。"""
    ordered = sorted(ratings, key=lambda kp_id: _order(kp_id, kps))
    groups: dict[str, list[float]] = {}
    for kp_id in ordered:
        point = kps.get(kp_id)
        key = (point.strand or "其他") if point is not None else "其他"
        groups.setdefault(key, []).append(_folded(ratings, count, kp_id))
    if len(groups) < 2:
        groups = {}
        for kp_id in ordered:
            groups.setdefault(_chapter(kps.get(kp_id)), []).append(_folded(ratings, count, kp_id))
    rows = [
        {"name": name, "score": round(sum(scores) / len(scores), 1), "kps": len(scores)}
        for name, scores in groups.items()
    ]
    return sorted(rows, key=lambda row: -row["score"])


def _moves(
    db: Session,
    student: Student,
    kps: Mapping[str, KnowledgePoint],
    ratings: Mapping[str, float],
    count: Mapping[str, int],
    states: Mapping[str, StudentKpState],
) -> list[dict]:
    """提分最快的地方：离这一科在这个年级的最高档还远的知识点，按能涨多少排。"""
    rows = []
    for kp_id in ratings:
        point = kps.get(kp_id)
        cap = kb.tier_cap(db, kp_id, point.grade if point is not None else student.grade)
        score = round(_folded(ratings, count, kp_id), 1)
        gain = level_score(cap or student_model.TOP_TIER) - score
        if gain <= 0.5:
            continue
        status = promotion.status_of(states.get(kp_id))
        rows.append(
            {
                "kp_id": kp_id,
                "name": point.name if point is not None else kp_id,
                "score": score,
                "target": level_score(cap or student_model.TOP_TIER),
                "gain": round(gain, 1),
                "status": status,
                "status_word": STATUS_WORDS.get(status or "", ""),
                "attempts": count.get(kp_id, 0),
            }
        )
    rows.sort(key=lambda row: (-row["gain"], row["kp_id"]))
    picked = rows[:MOVE_LIMIT]
    for row in picked:
        # 这一个知识点练上去，一科的平均分能涨多少。
        row["lift"] = round(row["gain"] / len(ratings), 1)
    return picked


# ---------- 里程碑 ----------


def _reach(
    earned: dict[str, date], left: dict[str, list[int]], key: str, have: int, need: int, day: date
) -> None:
    """够数了就记下哪天够的；不够的记下现在到哪一步了。"""
    if have >= need:
        earned.setdefault(key, day)
    else:
        left[key] = [have, need]


def _milestones(
    practice: Sequence[Piece],
    points: Sequence[dict],
    sessions: Sequence[PracticeSession],
    reviews: Sequence[Review],
    topics: Sequence[ExploreTopic],
    *,
    line: str = "清北线",
) -> list[dict]:
    """哪些拿到了、哪天拿到的；没拿到的现在到哪一步了。line 是 95 分那条线叫什么。"""
    earned: dict[str, date] = {}
    left: dict[str, list[int]] = {}
    seen: set[str] = set()
    clean: Counter[int] = Counter()  # 第几档以上的题独立做对过几回
    items = 0
    for piece in practice:
        items += 1
        _reach(earned, left, "first", items, 1, piece.day)
        _reach(earned, left, "items10", items, 10, piece.day)
        _reach(earned, left, "items50", items, 50, piece.day)
        seen.update(piece.kp_ids)
        _reach(earned, left, "kps10", len(seen), 10, piece.day)
        if piece.clean:
            for tier in range(1, piece.tier + 1):
                clean[tier] += 1
            _reach(earned, left, "tier4", clean[4], 1, piece.day)
            _reach(earned, left, "tier5", clean[5], 1, piece.day)
    for point in points:
        day = date.fromisoformat(point["day"])
        for key, floor in BAND_GOALS:
            _reach(earned, left, key, int(point["score"]), floor, day)
    weeks: Counter[date] = Counter()
    for session in sessions:
        day = planning.local_day(session.ended_at)
        weeks[dates.week_start(day)] += 1
        _reach(earned, left, "week3", weeks[dates.week_start(day)], 3, day)
    passed = 0
    for review in reviews:
        passed += 1
        _reach(earned, left, "reviews10", passed, 10, planning.local_day(review.done_at))
    found = 0
    for topic in topics:
        found += 1
        _reach(earned, left, "explore3", found, 3, planning.local_day(topic.created_at))
    return [
        {
            "id": key,
            "icon": icon,
            "name": name,
            "note": note,
            "earned": earned[key].isoformat() if key in earned else None,
            "progress": left.get(key),
        }
        for key, icon, name, note in (
            (key, icon, f"摸到{line}", note) if key == "band95" else (key, icon, name, note)
            for key, icon, name, note in MILESTONES
        )
    ]


# ---------- 教练的观察 ----------


def _notes(
    db: Session, student: Student, kps: Mapping[str, KnowledgePoint], subject: str = ""
) -> list[dict]:
    """记忆里和这一科对得上的观察、结论、兴趣，新的在前。

    两种算对得上：挂着这一科知识点的；没挂知识点、可说的是这一科整体上的（这一科的学习习惯、
    长期结论）。以前只认前一种，整科的记忆在学科画像里一条都显示不出来。别的科的在那一科的画像里。
    """
    notes = []
    for item in memory.visible(db, student_id=student.id, kinds=NOTE_KINDS):
        mine = [kp_id for kp_id in item.kp_ids if kp_id in kps]
        if not mine and (item.kp_ids or memory.subject_of(db, item) != subject):
            continue
        notes.append(
            {
                "id": item.id,
                "kind": item.kind,
                "kind_word": NOTE_WORDS.get(item.kind, item.kind),
                "text": item.text,
                "kp_names": [kps[kp_id].name for kp_id in mine],
                "created_at": iso_z(item.created_at),
            }
        )
        if len(notes) == NOTE_LIMIT:
            break
    return notes


# ---------- 给界面看 ----------


def _growth(points: Sequence[dict], today: date) -> dict:
    """比以前涨了多少：只拿那时已经测到的知识点来比。

    总分是所有测到的知识点的平均。后来又测到新的（尤其是补漏诊断测出不会的），总分跟着变，
    可那不是退步，也不是进步。所以“涨了多少”按同一个篮子算：
    那时测到的那些知识点，那时的平均分和现在的平均分。
    """
    now = points[-1]["ratings"]

    def versus(was: dict | None) -> float | None:
        if was is None:
            return None
        return round(score_of([now[kp_id] for kp_id in was["ratings"]]) - was["raw"], 1)

    def latest(cutoff: date) -> dict | None:
        before = [point for point in points if point["day"] <= cutoff.isoformat()]
        return before[-1] if before else None

    return {
        "first_day": points[0]["day"],
        "first": points[0]["score"],
        # 刚开始那天测到几个知识点，后来又多测了几个。
        "kps": len(points[0]["ratings"]),
        "more": len(now) - len(points[0]["ratings"]),
        "gain": versus(points[0]),
        "gain_7": versus(latest(today - timedelta(days=7))),
        "gain_28": versus(latest(today - timedelta(days=RECENT_DAYS))),
    }


def aspects(
    ratings: Mapping[str, float],
    count: Mapping[str, int],
    scope: set[str],
    states: Mapping[str, StudentKpState],
) -> dict:
    """画像分的三个来历：覆盖率、掌握深度、保鲜度，和把它们乘起来的那个数。"""
    practised = list(ratings)
    coverage = round(100.0 * len(set(practised) & scope) / len(scope)) if scope else 0
    fresh = sum(1 for kp_id in practised if kp_id in states and student_model.fresh(states[kp_id]))
    freshness = round(100.0 * fresh / len(practised)) if practised else 0
    depths = []
    for kp_id in practised:
        row = states.get(kp_id)
        # 隔久了的按收回一截以后的掌握度算（见 student_model.effective）。
        rating = student_model.effective(row) if row is not None else ratings[kp_id]
        depths.append(
            level_score(held(rating, count[kp_id])) if count.get(kp_id) else level_score(rating)
        )
    depth = round(sum(depths) / len(depths), 1) if depths else 0.0
    return {
        "coverage": coverage,
        "depth": depth,
        "freshness": freshness,
        # 乘起来：学过的只练了两成，深度再高也只算两成。
        "overall": round(coverage * depth / 100, 1),
        "practised": len(practised),
        "fresh": fresh,
    }


def view(
    db: Session,
    student: Student,
    *,
    subject: str,
    record: Record | None = None,
    today: date | None = None,
) -> dict:
    """一科的学科画像。练完一次、录完一份卷子，记录变了，这里跟着变。"""
    today = today or dates.today()
    record = record or load(db, student)
    pieces = [piece for piece in record.pieces if piece.subject == subject]
    practice = [piece for piece in pieces if piece.practice]
    sessions = [session for session in record.sessions if session.subject == subject]
    points, ratings, count = walk(pieces, first_papers=record.first_papers)
    score = score_of(ratings, count)
    states: dict[str, StudentKpState] = {}
    if ratings:
        states = {
            row.kp_id: row
            for row in db.scalars(
                select(StudentKpState).where(
                    StudentKpState.student_id == student.id,
                    StudentKpState.kp_id.in_(list(ratings)),
                )
            ).all()
        }
    stage = stage_for_grade(student.grade)
    words = ruler(stage)
    session_ids = [session.id for session in sessions]
    said = (
        db.scalar(
            select(func.count())
            .select_from(SessionTurn)
            .where(
                SessionTurn.session_id.in_(session_ids),
                SessionTurn.speaker == Speaker.STUDENT,
                SessionTurn.kind == TurnKind.MESSAGE,
            )
        )
        or 0
        if session_ids
        else 0
    )
    # 交作业在对话记录里也占一句学生的话，可那不是在跟教练说话：扣掉。
    turns = max(0, said - sum(record.handed.get(session_id, 0) for session_id in session_ids))
    topics = list(
        db.scalars(
            select(ExploreTopic)
            .where(ExploreTopic.student_id == student.id, ExploreTopic.subject == subject)
            .order_by(ExploreTopic.created_at, ExploreTopic.id)
        ).all()
    )
    reviews = list(
        db.scalars(
            select(Review)
            .join(Mistake, Mistake.id == Review.mistake_id)
            .where(
                Mistake.student_id == student.id,
                Mistake.subject == subject,
                Review.status == ReviewStatus.DONE,
                Review.result == "correct",
                Review.done_at.is_not(None),
            )
            .order_by(Review.done_at, Review.id)
        ).all()
    )
    moves = list(
        db.scalars(
            select(GradeMove)
            .where(GradeMove.student_id == student.id)
            .order_by(GradeMove.created_at, GradeMove.id)
        ).all()
    )

    # 曲线的最后一点补到今天：这些天没练，分就是没变。这一点的 carried 是 True，界面上画成空心的。
    curve: list[dict] = [{key: point[key] for key in ("day", "score")} for point in points]
    if curve and curve[-1]["day"] < today.isoformat():
        curve.append({"day": today.isoformat(), "score": curve[-1]["score"], "carried": True})
    taught = progress.taught_kps(db, student, subject=subject)
    if taught is None:
        scope = set(
            db.scalars(
                select(KnowledgePoint.id).where(
                    KnowledgePoint.subject == subject, KnowledgePoint.grade <= student.grade
                )
            ).all()
        )
        scope_word = "本年级和以前年级的"
    else:
        scope = taught
        scope_word = "学过的"
    inside = len(set(ratings) & scope)
    pack = subject_book.pack(subject)
    since = min(piece.at for piece in pieces) if pieces else None
    until = max(piece.at for piece in pieces) if pieces else None
    stories = student_model.method_stats(db, student_id=student.id, subject=subject)
    return {
        "student_id": student.id,
        "subject": subject,
        "subject_name": subject_book.name(subject),
        "grade": student.grade,
        "grade_label": grade_label(student.grade),
        # 稳做哪一档折多少分，给界面讲清楚这个 100 分是什么意思。
        "scale": [
            {"tier": tier, "word": pack.tier_name(tier), "score": TIER_SCORES[tier]}
            for tier in TIER_SCORES
        ],
        "score": score,
        "band": band_of(score, stage),
        # 这个尺子按学段怎么叫：85 分叫什么、满分是哪个水平、95 分那条线叫什么。
        "ruler": words,
        "fresh": len(ratings) < FRESH_KPS or len(pieces) < FRESH_ITEMS,
        "coverage": {
            "practised": len(ratings),
            "scope": len(scope),
            "scope_word": scope_word,
            "inside": inside,
            "percent": round(100.0 * inside / len(scope)) if scope else 0,
        },
        # 画像分拆成三件事，免得只练过的那几个知识点把分撑高（分母的幸存者偏差）：
        # 覆盖率是学过的里练过的占几成，深度是练过的现在还站得住多高（隔久了往回收），
        # 保鲜是练过的里隔得不久的占几成。
        "aspects": aspects(ratings, count, scope, states),
        # 思想方法练得怎么样（分类讨论、数形结合……）：哪几种要留意。
        "methods": {
            "stories": [
                {**asdict(story), "name": pack.method_name(story.method_id)} for story in stories
            ],
            "weak": [
                {**asdict(story), "name": pack.method_name(story.method_id)}
                for story in student_model.weak_methods(stories)
            ],
        },
        # 平时单题用多久：考场配速看得出来个大概。
        "pacing": pacing_of(db, student.id, subject),
        "facts": {
            "sessions": len(sessions),
            "minutes": sum(round((session.elapsed_seconds or 0) / 60) for session in sessions),
            "items": len(practice),
            # 分是从哪来的：卷子上的题多少道、在这里做的题多少道。只有卷子的，画像上要说清楚。
            "paper_items": len(pieces) - len(practice),
            "papers": len({piece.paper_id for piece in pieces if piece.paper_id is not None}),
            "solved": sum(piece.solved for piece in practice),
            "clean": sum(piece.clean for piece in practice),
            # 没交就过去的题：学生模型不记它们，所以不进分数。
            "skipped": record.unfinished.get(subject, 0),
            "days": len(points),
            "since": iso_z(since) if since else None,
            "updated_at": iso_z(until) if until else None,
        },
        "facets": _facets(
            practice,
            sessions,
            states,
            turns=turns,
            topics=len(topics),
            helps=sum(1 for session in sessions if session.mode == str(ItemSource.PHOTO)),
            today=today,
            papers=len({piece.paper_id for piece in pieces if piece.paper_id is not None}),
        ),
        "strands": _strands(record.kps, ratings, count),
        "moves": _moves(db, student, record.kps, ratings, count, states),
        "curve": curve,
        "marks": [
            {
                "day": planning.local_day(move.created_at).isoformat(),
                "label": f"升{grade_name(move.to_grade)}",
            }
            for move in moves
        ],
        "growth": _growth(points, today) if points else None,
        "milestones": _milestones(practice, points, sessions, reviews, topics, line=words["line"]),
        # 只看这一科的：挂着这一科知识点的，和这一科整体上的。别的科的在那一科的画像里。
        "notes": _notes(
            db,
            student,
            {kp_id: kp for kp_id, kp in record.kps.items() if kp.subject == subject},
            subject,
        ),
    }


def overview(db: Session, student: Student, *, record: Record | None = None) -> dict:
    """这个孩子学的每一科各多少分，给档案卡片用。"""
    record = record or load(db, student)
    rows = []
    for subject in subject_book.of_student(db, student):
        pieces = [piece for piece in record.pieces if piece.subject == subject]
        _, ratings, count = walk(pieces, first_papers=record.first_papers)
        score = score_of(ratings, count)
        band = band_of(score, stage_for_grade(student.grade))
        rows.append(
            {
                "subject": subject,
                "name": subject_book.name(subject),
                "score": score,
                "band": band["name"] if band else "",
                "kps": len(ratings),
            }
        )
    return {"student_id": student.id, "subjects": rows}


def pacing_of(db: Session, student_id: int, subject: str) -> dict:
    """平时单题用多久（见 student_model.pacing），带上“不到多久算秒看”的那条线。"""
    return {
        **student_model.pacing(db, student_id=student_id, subject=subject),
        "quick_seconds": student_model.QUICK_SECONDS,
    }
