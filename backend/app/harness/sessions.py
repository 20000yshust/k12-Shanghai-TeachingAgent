# 作者: Niles Yang，商用必究
"""会话引擎：学生做的每个动作进来，流程往下走一步。

学生能做的事：开始练习、说话、点提示、看解答、交作业、换一题、确认读图、结束。
模型能决定的只有"回什么话、建议下一步做什么"，而且要过了关卡；
真正改动流程的是这里的代码：换题、调难度、结束、暂停。
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, aliased

from app import plugins
from app.agents.schemas import CoachAction, CoachTurn, GradingResult
from app.db.models import (
    Artifact,
    ArtifactKind,
    Confirmation,
    ConfirmationKind,
    ConfirmationStatus,
    DecisionRow,
    ItemSource,
    ItemStatus,
    Mistake,
    Paper,
    PaperItem,
    PaperStatus,
    PipelineRun,
    PipelineStep,
    PracticeSession,
    Review,
    RunStatus,
    SessionItem,
    SessionStatus,
    Speaker,
    Student,
    TierChange,
    TurnKind,
    Worksheet,
)
from app.figures.markers import item_marker, marker, strip
from app.grades import grade_label
from app.harness import active as active_time
from app.harness import coach as coach_turns
from app.harness import (
    combos,
    crops,
    drawing,
    exams,
    explore,
    guards,
    invoke,
    mistakes,
    paper_review,
    papers,
    pipelines,
    planning,
    progress,
    student_model,
    subjects,
)
from app.harness import help as helping
from app.harness.coach import CoachInput, CoachStep
from app.harness.guards import HINT_LEVELS, is_proof, safe_sentence, valid_box
from app.harness.help import HelpError
from app.harness.invoke import Runtime
from app.harness.store import (
    add_artifact,
    add_item,
    add_turn,
    artifacts_of_item,
    create_session,
    current_item,
    fail_run,
    finish_step,
    focus_kps,
    get_confirmation,
    get_run,
    get_session,
    items_of,
    list_turns,
    pending_confirmation,
    pending_confirmations,
    resolve_confirmation,
    sessions_of,
    set_run_status,
    start_run,
    turns_of_item,
)
from app.kb import store as kb
from app.llm.images import load_page
from app.llm.usage import utcnow
from app.packs import list_subject_packs, load_subject_pack
from app.schemas import iso_z

log = logging.getLogger(__name__)

PAUSED_NOTE = "教练这会儿有点累，我们先停一下。休息一会儿再回来接着练。"
STILL_WORKING = "还在准备题目，稍等一下。"
PAPER_WORKING = "这份卷子正在录入，稍等一下。"
PAPER_IS_READY = "这份卷子已经入库了"
PAPER_NEEDS_CHECK = "这份卷子在等你核对"
NO_PAPER_CHECK = "这份卷子现在不需要核对"
CARD_HANDLED = "这张确认卡已经处理过了"
UNCHECKED = "老师批改过的题要对一下对错，还有 {count} 道没核对"
READ_FAILED = "这几页没能读出题目。换清楚一点的照片，或者重新读一遍。"
INTAKE_FAILED = "录入中途出了点问题，点“继续”接着来。"
REPORT_PENDING = "卷子入库了，报告还没写完。点“接着写报告”补上。"
STAGE_WORDS = {
    "read": "读卷面",
    "prepare": "备题",
    "confirm": "等你核对",
    "grade": "批改",
    "store": "入库",
    "diagnose": "写报告",
}
RESUMED_NOTE = "我们接着练。"
NEXT_PHOTO_NOTE = "拍下一道题吧。"
INTERRUPTED = "应用关闭时中断"
# 解题辅导里，验题员没能先解出来的题：孩子点了“看解答”，教练讲的是它自己的解法。
UNSOLVED_NOTE = "这道题没有核对过的参考解答。下面是{coach}自己的讲法，答案没有经过验题员核对。"
NO_REVIEWS_DUE = "今天没有到期的错题复习"
REVIEW_OPEN_NOTE = "今天有 {count} 道错题到期，一道一道来。"
REVIEW_BATCH_NOTE = "今天有 {count} 道错题到期，这一次先做 {batch} 道，剩下的回头再练。"
ALL_REVIEWED = "到期的错题今天都复习过了。"
REVIEW_TITLE = "错题复习"
# 补漏诊断：学过、可还没练过的知识点，每个做一道题。交一次就定，不给提示。
MODE_DIAGNOSE = "diagnose"
DIAGNOSIS_TITLE = "补漏诊断"
NO_GAPS = "现在没有要补漏诊断的知识点：学过的都练过了，或者卷子上考过"
DIAGNOSIS_OPEN_NOTE = (
    "下面 {count} 个知识点各做一道题，都是学校讲过的。会就做出来，不会就空着交。"
    "这里教练不说话，也不给提示。"
)
DIAGNOSIS_DONE = "这次诊断做完了。"
# 换下一个知识点时系统说的话。诊断里教练不出声：这是在测孩子自己会不会。
GAP_NEXT_NOTE = "下一个知识点：{name}。会就做出来，不会就空着交。"
NO_HINTS = "诊断的时候不给提示。会就做出来，不会就空着，直接交。"
BLANK_HANDIN = "（这题空着交了）"
# 学生给教练看做到一半的照片时，对话里记的那一句。
DRAFT_PHOTO = "（我做到一半，先给你看看这张照片）"
# 讲评试卷：卷子上的题不用再交，也不用点提示。
NO_SUBMIT_IN_REVIEW = "这是讲评，不用再交这道题。想自己试一遍，点“做一道变式题”。"
NO_HINTS_IN_REVIEW = "讲评里不用点提示：哪里没听懂，直接跟教练说。"
NO_VARIANT = "这道题没有排着的复习，做不了变式题"
NOT_ON_PAPER = "现在不是在讲卷子上的题"
NOT_HELPED = "这道题现在做不了类似的题：还没问完，或者你自己做出来了"
# 混合盲测：一章里（或者几章里）练稳了的几个知识点混在一起，不亮考点，一道一道做，
# 考的是“看着条件，认得出该用学过的哪一样”。见 student_model.mix_groups、Engine.begin(mix=True)。
MIX_TITLE = "混合盲测"
NO_MIX = "现在还没有能合起来盲测的知识点：先在一章里把两个以上练稳"
MIX_OPEN_NOTE = (
    "下面 {count} 道题考的都是学过的东西，可我不说是哪一节。先看条件，想想该用学过的哪一样。"
)
MIX_NEXT_NOTE = "下一道，还是自己看条件。"
MIX_DONE_NOTE = "这次盲测做完了。"
# 热身题（题上的角色见 coach.WARM_ROLE）：今天要练的知识点，它要先会的里面有隔太久没练的，
# 先各做一道。见 student_model.stale_prerequisites。
WARM_OPEN_NOTE = "先热一下身：「{name}」有 {days} 天没练了，先做一道，再练今天的。"
WARM_NEXT_NOTE = "热身好了，练今天的：「{name}」。"
# 最近受挫了（见 student_model.struggle）：下一题退一档给道顺手的；做对了也先不升。
STRUGGLE_EASIER = "最近连着几道没做出来，先给一道顺手的"
STRUGGLE_STAY = "最近连着几道没做出来，做对了也先不升，稳一稳"

# 确认卡对应的流水线步骤名。两种确认在各自的流水线里都叫 confirm。
CONFIRM_STEP = "confirm"

# 换题时最多等后台备题多久（秒）。高档位的题，出题加验题常要一分多钟。
STOCK_WAIT_SECONDS = 150


class EngineError(Exception):
    """流程现在走不下去。话是说给学生或家长听的，界面直接显示。"""


# 一场练习孩子离开多久就替他收尾（写小结、记下值得记的）。他常常直接关了网页，不点“结束”；
# 一场里最要紧的卡点和讲法，不该因为这样全丢了。
IDLE_WRAP = timedelta(hours=2)
# 解题辅导一次最多同时开几道（一道题一个标签）。开了这么多的，先结束几道再录。
MAX_TABS = 8
# 开着应用的时候多久看一回有没有离开太久的练习（秒）。
SWEEP_EVERY = 600


def idle_sessions(db: Session, *, now: datetime | None = None) -> list[int]:
    """开着没人练的练习：最后一回有动静（人在页面里、说话、交题）到了 IDLE_WRAP 以前，还没收尾的。

    正在跑流程的（出题、批改）不算：那是系统在忙，不是孩子走了。
    """
    now = now or utcnow()
    last = func.max(
        func.coalesce(PracticeSession.active_since, PracticeSession.updated_at),
        PracticeSession.updated_at,
    )
    running = select(PipelineRun.session_id).where(PipelineRun.status == RunStatus.RUNNING)
    # 解题辅导可以同时开着好几道（一道题一个标签）：孩子在其中一道上，别的几道也算还在。
    # 不然他在一道上聊得久，另外几道会被当成走了收掉。
    other = aliased(PracticeSession)
    other_last = func.max(func.coalesce(other.active_since, other.updated_at), other.updated_at)
    somewhere = (
        select(other.id)
        .where(
            other.student_id == PracticeSession.student_id,
            other.status != SessionStatus.ENDED,
            other.mode == str(ItemSource.PHOTO),
            other_last >= now - IDLE_WRAP,
        )
        .exists()
    )
    return list(
        db.scalars(
            select(PracticeSession.id)
            .where(
                PracticeSession.status != SessionStatus.ENDED,
                last < now - IDLE_WRAP,
                PracticeSession.id.not_in(running),
                or_(PracticeSession.mode != str(ItemSource.PHOTO), ~somewhere),
            )
            .order_by(PracticeSession.id)
        ).all()
    )


@dataclass
class _Stock:
    """一次后台备题：在备第几档的题、给哪一次复习备的，以及它的任务。"""

    tier: int
    task: asyncio.Task
    review_id: int | None = None  # 错题复习备的是哪一道错题的变式；教练出题的练习没有
    kp_id: str = ""  # 补漏诊断备的是哪个知识点的题；别的模式按档位对号就行


class Engine:
    def __init__(
        self, runtime: Runtime, *, max_coach_fallbacks: int = 2, stock_next: bool = True
    ) -> None:
        self.runtime = runtime
        self._tasks: set[asyncio.Task] = set()
        # 教练连续几次没回话就暂停会话。两次：一次可能是网络抖动，连续两次说明模型真的不行了。
        self.max_coach_fallbacks = max_coach_fallbacks
        # 学生做题的时候，后台先把下一道题备好。测试里按剧本对号，关掉它。
        self.stock_next = stock_next
        self._stock: dict[int, _Stock] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        # 卷子的锁和会话的锁分开记：卷子的编号和会话的编号会撞。
        self._paper_locks: dict[int, asyncio.Lock] = {}
        self._coach_fallbacks: dict[int, int] = {}

    # ---------- 开一次练习 ----------

    def begin(
        self,
        *,
        student_id: int,
        kp_id: str = "",
        artifact_id: int | None = None,
        text: str = "",
        review: bool = False,
        diagnose: bool = False,
        paper_id: int | None = None,
        exploring: bool = False,
        subject: str = "",
        kp_ids: list[str] | None = None,
        mix: bool = False,
    ) -> int:
        """开一次练习，记下第一道题。题目本身还没准备好，见 prepare。

        kp_ids 是组合题：把这几个知识点（同一科，两到三个）串在一道题里出。只给一个的，当单独练它。
        mix 是混合盲测：kp_ids 是合起来测的几个知识点（都练稳过的），不给就挑一组。
        题卡上不写考哪个。

        带了照片（artifact_id）或者题目文字（text）就是解题辅导：孩子带了一道自己不会做的题来。
        review 是错题复习：到期的错题一道一道做变式题，没有到期的就开不了。
        diagnose 是补漏诊断：学过、可还没练过的知识点，每个做一道题，没有这样的知识点就开不了。
        paper_id 是讲评一份入库的卷子：卷面上没拿到分的题一道一道讲，没有要讲的就开不了。
        exploring 是课外探索：孩子带着一个好奇的问题（text）来聊，没有题目，不练掌握度。
        subject 是这次算哪一科的：解题辅导、探索、复习、诊断要孩子选；选了知识点、讲评卷子的
        跟着知识点、卷子走，不用给。
        """
        text = text.strip()
        with self.runtime.db() as db:
            student = db.get(Student, student_id)
            if student is None:
                raise EngineError("没有这个学生档案")
            # 这两个功能家长可以关（顶层目录里的“关闭-”文件夹，见 app/plugins.py）。
            if kp_ids and len(set(kp_ids)) > 1 and not plugins.on("combo"):
                raise EngineError(plugins.refusal("combo"))
            if exploring and not plugins.on("explore"):
                raise EngineError(plugins.refusal("explore"))
            subject = self._subject_of(
                db, student, subject, kp_id=kp_id or next(iter(kp_ids or []), "")
            )
            if paper_id is not None:
                paper = papers.get_paper(db, paper_id, student_id=student_id)
                if paper is None:
                    raise EngineError("没有这份卷子")
                if paper.status != PaperStatus.READY:
                    raise EngineError("这份卷子还没入库，讲不了")
                subject = paper.subject
                if not paper_review.targets(db, paper):
                    raise EngineError(paper_review.NOTHING_TO_REVIEW)
                practice = create_session(
                    db,
                    student_id=student_id,
                    mode=paper_review.MODE,
                    title=paper.title,
                    subject=subject,
                )
                practice.paper_id = paper.id
                db.commit()
                return practice.id
            if review:
                due = mistakes.due(db, student_id, subject=subject)
                if not due:
                    raise EngineError(NO_REVIEWS_DUE)
                practice = create_session(
                    db,
                    student_id=student_id,
                    mode=str(ItemSource.REVIEW),
                    title=REVIEW_TITLE,
                    subject=subject,
                )
                self._review_item(db, practice, due[0])
                note = (
                    REVIEW_BATCH_NOTE.format(count=len(due), batch=mistakes.REVIEW_BATCH)
                    if len(due) > mistakes.REVIEW_BATCH
                    else REVIEW_OPEN_NOTE.format(count=len(due))
                )
                add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=note)
                db.commit()
                return practice.id
            if diagnose:
                targets = planning.gap_targets(db, student, subject=subject)
                if not targets:
                    raise EngineError(NO_GAPS)
                practice = create_session(
                    db,
                    student_id=student_id,
                    mode=MODE_DIAGNOSE,
                    title=DIAGNOSIS_TITLE,
                    subject=subject,
                )
                self._diagnose_item(db, practice, targets[0])
                add_turn(
                    db,
                    practice,
                    speaker=Speaker.SYSTEM,
                    kind=TurnKind.NOTE,
                    text=DIAGNOSIS_OPEN_NOTE.format(count=len(targets)),
                )
                db.commit()
                return practice.id
            if exploring:
                if not text:
                    raise EngineError("先说说你想弄明白什么")
                practice = create_session(
                    db,
                    student_id=student_id,
                    mode=explore.MODE,
                    title=text[:30],
                    subject=subject,
                )
                explore.open_topic(db, practice, text)
                db.commit()
                return practice.id
            if artifact_id is not None or text:
                # 先验照片是不是这个学生的，再建会话：验不过不能留下一个空会话。
                artifact = (
                    self._own_artifact(db, artifact_id, student_id, ArtifactKind.QUESTION_PHOTO)
                    if artifact_id is not None
                    else None
                )
                self._check_tabs(db, student_id)  # 拍的、打字的都算
                if artifact is not None:
                    artifact = self._fresh_photo(db, artifact)
                practice = create_session(
                    db, student_id=student_id, mode=str(ItemSource.PHOTO), subject=subject
                )
                item = self._blank_item(db, practice, tier=student_model.start_tier())
                if artifact is not None:
                    artifact.session_id = practice.id
                    artifact.item_id = item.id
                else:
                    item.stem = text
            elif mix:
                group = self._mix_group(db, student, subject, kp_ids or [])
                practice = create_session(
                    db,
                    student_id=student_id,
                    mode=coach_turns.MODE_MIX,
                    title=MIX_TITLE,
                    subject=subject,
                    kp_ids=group,
                )
                self._mix_item(db, practice, group[0])
                add_turn(
                    db,
                    practice,
                    speaker=Speaker.SYSTEM,
                    kind=TurnKind.NOTE,
                    text=MIX_OPEN_NOTE.format(count=len(group)),
                )
                db.commit()
                return practice.id
            else:
                try:
                    kps = combos.check(db, kp_id, kp_ids or [])
                except combos.ComboError as error:
                    raise EngineError(str(error)) from error
                if len(kps) > 1:
                    # 组合题：这次围着这几个知识点转，档位从他练得最低的那一个起步。
                    practice = create_session(
                        db,
                        student_id=student_id,
                        mode=str(ItemSource.COACH),
                        kp_ids=kps,
                        title=combos.title(db, kps),
                        subject=subject,
                    )
                    self._blank_item(
                        db,
                        practice,
                        source=str(ItemSource.COACH),
                        kp_ids=kps,
                        tier=combos.starting_tier(db, student, kps),
                    )
                    db.commit()
                    return practice.id
                kp_id = kps[0] if kps else ""
                if not kp_id or kb.get_kp(db, kp_id) is None:
                    raise EngineError("先选一个知识点")
                practice = create_session(
                    db,
                    student_id=student_id,
                    mode=str(ItemSource.COACH),
                    focus_kp_id=kp_id,
                    subject=subject,
                )
                # 隔太久的先退一档（今天要练的，和它要先会的）：练到过的东西人会忘，
                # 下次从低一档热身，做对了自然会升回去。要先会的里面生疏了的，
                # 开头先各做一道热身题，再出今天的。
                stale = student_model.stale_prerequisites(db, student_id=student_id, kp_id=kp_id)
                student_model.cool_down(
                    db,
                    student_id=student_id,
                    kp_ids=[kp_id, *(row.kp_id for _, row in stale)],
                    session_id=practice.id,
                )
                tier = self._main_tier(db, practice)
                if self._warm_items(db, practice, stale, tier):
                    name, row = stale[0]
                    add_turn(
                        db,
                        practice,
                        speaker=Speaker.SYSTEM,
                        kind=TurnKind.NOTE,
                        text=WARM_OPEN_NOTE.format(name=name, days=student_model.idle_days(row)),
                    )
                else:
                    self._blank_item(
                        db, practice, source=str(ItemSource.COACH), kp_ids=[kp_id], tier=tier
                    )
            db.commit()
            return practice.id

    async def start(
        self,
        *,
        student_id: int,
        kp_id: str = "",
        artifact_id: int | None = None,
        text: str = "",
        review: bool = False,
        diagnose: bool = False,
        paper_id: int | None = None,
        exploring: bool = False,
        subject: str = "",
        kp_ids: list[str] | None = None,
        mix: bool = False,
    ) -> int:
        """开始练习并当场把第一道题准备好。拍了自己的题就给 artifact_id，打了题目就给 text；
        组合几个知识点就给 kp_ids；混合盲测给 mix 和 kp_ids。"""
        await self.close_open(student_id)
        practice_id = self.begin(
            student_id=student_id,
            kp_id=kp_id,
            kp_ids=kp_ids,
            mix=mix,
            artifact_id=artifact_id,
            text=text,
            review=review,
            diagnose=diagnose,
            paper_id=paper_id,
            exploring=exploring,
            subject=subject,
        )
        await self.prepare(practice_id)
        return practice_id

    async def close_open(self, student_id: int) -> list[int]:
        """这个孩子上回没点结束就走了的练习，先收尾。

        一次只练一次。收了尾，练过的题才记进学生模型，今天练了多久也算得清。
        解题辅导（孩子带来的题）不在内：它们各走各的，可以同时开着好几道（一道题一个标签，
        见 tabs），只在孩子点结束、或者太久没人的时候收尾（见 idle_sessions）。
        """
        with self.runtime.db() as db:
            ids = [
                practice.id
                for practice in sessions_of(db, student_id)
                if practice.status != SessionStatus.ENDED and practice.mode != str(ItemSource.PHOTO)
            ]
        for practice_id in ids:
            await self.end(practice_id, reason="replaced")
        return ids

    async def prepare(self, practice_id: int) -> None:
        """给会话里最新那道还没出好的题走准备流程。

        讲评试卷的会话没有要出的题：这里做的是定清单、请教练开讲第一道。
        """
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice = get_session(db, practice_id)
                if practice.mode == explore.MODE:
                    # 课外探索没有要出的题：挂知识点、挑材料、请教练说第一句。
                    if practice.status == SessionStatus.ENDED or self._busy(db, practice):
                        return
                    await self._pipeline(db, practice, explore.OPEN_STEPS, {}, explore.open_explore)
                    return
                if practice.mode == paper_review.MODE:
                    if practice.status == SessionStatus.ENDED or self._busy(db, practice):
                        return
                    await self._pipeline(
                        db, practice, paper_review.OPEN_STEPS, {}, paper_review.open_paper
                    )
                    return
                await self._prepare_current(db, practice)

    async def _prepare_current(self, db: Session, practice: PracticeSession) -> None:
        item = current_item(db, practice)
        if item is None or item.status != ItemStatus.PREPARING:
            return
        if item.source == str(ItemSource.PHOTO):
            context = {"item_id": item.id}
            # 题是从一页上挑出来的：先裁下来，才有题目照片。
            if any(row.kind == ArtifactKind.SOURCE_PAGE for row in artifacts_of_item(db, item.id)):
                await self._cut_out(db, practice, item)
                if item.status == ItemStatus.VOID:
                    return
            photo = next(
                (
                    row
                    for row in artifacts_of_item(db, item.id)
                    if row.kind == ArtifactKind.QUESTION_PHOTO
                ),
                None,
            )
            # 题目是打字打进来的时没有照片，把文字交给流水线。
            if photo is not None:
                context["artifact_id"] = photo.id
            else:
                context["text"] = item.stem
            steps, body = pipelines.READ_STEPS, pipelines.read_own_question
        elif item.source == str(ItemSource.REVIEW):
            context = {"item_id": item.id}
            steps, body = pipelines.REVIEW_STEPS, pipelines.prepare_review_item
            # 后台备过这道题：备好了就用，没备好或者还在备就重做原题，不让孩子再干等。
            if await self._stock_ready(practice.id, tier=item.tier, review_id=item.review_id):
                context["stocked"] = True
        else:
            context = {"item_id": item.id}
            steps, body = pipelines.prepare_steps(practice), pipelines.prepare_coach_item
            # 补漏诊断、盲测备的是“下一个知识点”的题，按知识点对号；
            # 练习备的是下一档的题，按档位对号。
            keyed = practice.mode in (MODE_DIAGNOSE, coach_turns.MODE_MIX)
            kp_id = item.kp_ids[0] if keyed and item.kp_ids else ""
            await self._stock_ready(practice.id, tier=item.tier, kp_id=kp_id)
        await self._pipeline(db, practice, steps, context, body)

    async def _stock_ready(
        self, practice_id: int, *, tier: int, review_id: int | None = None, kp_id: str = ""
    ) -> bool:
        """出下一道题之前：后台正好在备这道题，就等它备完。等太久就不等了，当场出。

        返回后台管没管过这道题。错题复习里管过却没备出来的，不再当场出题（见 prepare_review_item）。
        """
        stock = self._stock.get(practice_id)
        if (
            stock is None
            or stock.tier != tier
            or stock.review_id != review_id
            or stock.kp_id != kp_id
        ):
            return False
        if not stock.task.done():
            try:
                await asyncio.wait_for(asyncio.shield(stock.task), timeout=STOCK_WAIT_SECONDS)
            except TimeoutError:
                log.info("会话 %s 等后台备题超时，改为当场出题", practice_id)
        return True

    async def close(self) -> None:
        """应用要关了：放在后台的事（备题、落选的稿子）不做了。"""
        await pipelines.abandon()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._stock.clear()

    async def stock_wait(self, practice_id: int) -> None:
        """等这个会话的后台备题结束。试跑脚本和测试用，等于学生做完题的那一刻。"""
        stock = self._stock.get(practice_id)
        if stock is not None:
            await asyncio.gather(stock.task, return_exceptions=True)

    def _stop_stock(self, practice_id: int) -> None:
        """练习收尾了，后台还在备的下一道题不要了：备了也没人做，白花时间和 token。"""
        stock = self._stock.pop(practice_id, None)
        if stock is not None and not stock.task.done():
            stock.task.cancel()

    def _restock(self, db: Session, practice: PracticeSession) -> None:
        """学生手上有一道题在做：趁这个空当，让后台把下一道题备好。

        教练出题的练习：独立做对就升一档，所以先备难一档的；扶着做对的在同一档再练，备同一档的。
        错题复习：备下一道到期的错题的变式题。
        补漏诊断：备下一个知识点的题。诊断里每个知识点都是头一回见，不备的话换一个就要干等一分钟。
        题库里已经有他没见过的题就不出。一次只备一道。
        """
        stock = self._stock.get(practice.id)
        if stock is not None and stock.task.done():
            self._stock.pop(practice.id)
        modes = (
            str(ItemSource.COACH),
            str(ItemSource.REVIEW),
            MODE_DIAGNOSE,
            coach_turns.MODE_MIX,
            paper_review.MODE,
        )
        if not self.stock_next or practice.mode not in modes:
            return
        if practice.status != SessionStatus.ACTIVE or self._busy(db, practice):
            return
        if stock is not None:
            return
        item = current_item(db, practice)
        if item is None or item.status not in (ItemStatus.READY, ItemStatus.GRADED):
            return
        if practice.mode == coach_turns.MODE_MIX:
            # 盲测：备下一个知识点的那道，档位按他在那个知识点上的记录来。
            left = self._mix_left(db, practice)
            if not left:
                return
            kp_id = left[0]
            tier = self._mix_tier(db, practice, kp_id)
            if pipelines.unseen_question(db, practice, kp_ids=[kp_id], tier=tier) is not None:
                return
            task = self.launch(
                pipelines.stock_question(self.runtime, practice.id, tier, kp_id=kp_id)
            )
            self._stock[practice.id] = _Stock(tier=tier, task=task, kp_id=kp_id)
            return
        if self._warm_left(db, practice):
            # 热身题一道接一道，档位各按各的，不提前备。
            return
        if practice.mode == paper_review.MODE:
            # 讲评：趁教练和孩子聊这道题，把这道题的变式题先备好。他要试一遍时是现成的；
            # 不试，这道题留给它排着的复习用，不白出。
            review = self._paper_review_of(db, item)
            if review is None or review.question_id is not None:
                return
            mistake = db.get(Mistake, review.mistake_id)
            task = self.launch(pipelines.stock_variant(self.runtime, practice.id, review.id))
            self._stock[practice.id] = _Stock(tier=mistake.tier, task=task, review_id=review.id)
            # 讲评里换题不是流水线，没人替它触发下一次备题：这道备完了接着看下一道。
            task.add_done_callback(lambda _: self.launch(self._stock_again(practice.id)))
            return
        if practice.mode == MODE_DIAGNOSE:
            coming = self._remaining_gaps(db, practice)
            if not coming:
                return
            kp_id = coming[0]
            tier = self._gap_tier(db, practice, kp_id)
            if pipelines.unseen_question(db, practice, kp_ids=[kp_id], tier=tier) is not None:
                return
            task = self.launch(
                pipelines.stock_question(self.runtime, practice.id, tier, kp_id=kp_id)
            )
            self._stock[practice.id] = _Stock(tier=tier, task=task, kp_id=kp_id)
            return
        if practice.mode == str(ItemSource.REVIEW):
            review = self._next_review(db, practice)
            if review is None or review.question_id is not None:
                return
            mistake = db.get(Mistake, review.mistake_id)
            task = self.launch(pipelines.stock_variant(self.runtime, practice.id, review.id))
            self._stock[practice.id] = _Stock(tier=mistake.tier, task=task, review_id=review.id)
            return
        kps = focus_kps(practice)
        if item.role == coach_turns.WARM_ROLE:
            # 最后一道热身题：备的是今天要练的那道，档位按他的记录来，不看热身题做得怎么样。
            tier = self._main_tier(db, practice)
        else:
            helped = item.status == ItemStatus.GRADED
            tier = (
                item.tier
                if helped
                else student_model.step_up(item.tier, tier_cap=self._tier_cap(db, practice))
            )
        if (
            pipelines.unseen_question(db, practice, kp_ids=kps, tier=tier, whole=len(kps) > 1)
            is not None
        ):
            return
        task = self.launch(pipelines.stock_question(self.runtime, practice.id, tier))
        self._stock[practice.id] = _Stock(tier=tier, task=task)

    async def _stock_again(self, practice_id: int) -> None:
        """后台备完一道题：看看手上这道要不要备。"""
        with self.runtime.db() as db:
            practice = get_session(db, practice_id)
            if practice is not None and practice.status == SessionStatus.ACTIVE:
                self._restock(db, practice)

    def check(self, practice_id: int, action: str) -> None:
        """界面发来一个动作之前，当场看一眼它现在能不能做。能做再放到后台去跑。"""
        with self.runtime.db() as db:
            practice, item = self._load(db, practice_id)
            if action == "confirm":
                if practice.status != SessionStatus.WAITING:
                    raise EngineError("现在没有等你确认的事")
            elif action == "resume":
                if practice.status != SessionStatus.PAUSED:
                    raise EngineError("这次练习没有暂停")
            elif action == "end":
                self._require_open(db, practice)
            elif action == "prepare":
                # 题目还没出是正常的，这个动作就是去出题。只看这次练习有没有别的流程在跑。
                self._require_open(db, practice)
            elif action == "variant":
                # 讲评时做一道变式题：手上得是卷子上的一道题。
                self._require_open(db, practice)
                self._ensure_active(db, practice, item)
            elif action in ("feedback", "view"):
                if practice.status != SessionStatus.ENDED:
                    raise EngineError("练习结束后才能评价")
            else:
                self._require_open(db, practice)
                needs_item = action not in ("say", "next_question", "add_own_question")
                self._ensure_active(db, practice, item, need_item=needs_item)
                if self._busy(db, practice):
                    raise EngineError(STILL_WORKING)

    def _require_open(self, db: Session, practice: PracticeSession) -> None:
        if practice.status == SessionStatus.ENDED:
            raise EngineError("这次练习已经结束了")
        if practice.status == SessionStatus.PAUSED:
            raise EngineError("练习暂停着，先点继续")
        if self._busy(db, practice):
            raise EngineError(STILL_WORKING)

    def launch(self, action: Coroutine) -> asyncio.Task:
        """把一个动作放到后台跑。界面不用等它，轮询状态就行。"""
        task = asyncio.create_task(self._quietly(action))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _quietly(self, action: Coroutine) -> None:
        try:
            await action
        except EngineError as error:
            log.info("后台动作没有做成：%s", error)
        except Exception:
            log.exception("后台动作出错")

    def history(self, student_id: int) -> list[dict]:
        """一个孩子练过哪些次，新的在前。给"接着上次练"和历史小结用。"""
        with self.runtime.db() as db:
            sessions = sessions_of(db, student_id)
            return [
                {
                    "id": practice.id,
                    "status": practice.status,
                    "mode": practice.mode,
                    "subject": practice.subject,
                    "focus_kp_id": practice.focus_kp_id,
                    # 这次围着哪几个知识点转：单独练是一个，组合题是几个，别的练习是空的。
                    # 盲测还没做完的不说：题卡上不亮考点，“接着练”的卡上也不亮。
                    "kp_ids": []
                    if practice.mode == coach_turns.MODE_MIX
                    and practice.status != SessionStatus.ENDED
                    else focus_kps(practice),
                    "title": practice.title,
                    "started_at": iso_z(practice.created_at),
                    "ended_at": iso_z(practice.ended_at) if practice.ended_at else None,
                    "end_reason": practice.end_reason,
                    "summary": practice.summary,
                }
                for practice in sessions
            ]

    def tabs(self, student_id: int) -> list[dict]:
        """解题辅导开着的几道题（一道题一个标签）：各有各的进度、谁在等谁。先录的在前。"""
        with self.runtime.db() as db:
            if db.get(Student, student_id) is None:
                raise EngineError("没有这个学生档案")
            open_now = [
                practice
                for practice in sessions_of(db, student_id)
                if practice.status != SessionStatus.ENDED and practice.mode == str(ItemSource.PHOTO)
            ]
            return [
                {
                    **_tab_view(
                        db, practice, self._runs(db, practice.id), invoke.at_work(practice.id)
                    ),
                    # 此刻谁在想、想了多久（解题员、画图员、教练）：界面的标签上写着。
                    "seconds": max(
                        (thought["seconds"] for thought in invoke.thinking_of(practice.id)),
                        default=None,
                    ),
                }
                for practice in reversed(open_now)
            ]

    async def add_own_question(
        self, practice_id: int, artifact_id: int | None = None, text: str = ""
    ) -> None:
        """解题辅导换一道题：再拍一张，或者再打一道。"""
        text = text.strip()
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item, need_item=False)
                if practice.mode != str(ItemSource.PHOTO):
                    raise EngineError("这次练习是教练出题的")
                if item is not None and item.status not in (ItemStatus.GRADED, ItemStatus.SKIPPED):
                    raise EngineError("先把手上这道题做完")
                fresh = self._blank_item(db, practice, tier=student_model.start_tier())
                if artifact_id is not None:
                    artifact = self._own_artifact(
                        db, artifact_id, practice.student_id, ArtifactKind.QUESTION_PHOTO
                    )
                    artifact.session_id = practice.id
                    artifact.item_id = fresh.id
                elif text:
                    fresh.stem = text
                else:
                    raise EngineError("拍一张照片，或者把题目打出来")
                db.commit()
                await self._prepare_current(db, practice)

    # ---------- 学生的话、提示、解答 ----------

    async def say(self, practice_id: int, text: str) -> None:
        """学生对教练说了一句话。"""
        text = text.strip()
        if not text:
            return
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item, need_item=False)
                # 诊断里跟教练说话也是要提示：教练不出声，测的才是孩子自己会不会。
                self._refuse_help(practice)
                add_turn(db, practice, speaker=Speaker.STUDENT, kind=TurnKind.MESSAGE, text=text)
                step = await self._coach(db, practice, item)
                self._notice_coach_fallbacks(db, practice, step)
                await self._apply(db, practice, step.turn)

    async def hint(self, practice_id: int, level: int) -> None:
        """学生点了一级提示。一级一级解锁，不能跳级。补漏诊断里不给提示。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item)
                self._refuse_help(practice, item)
                await self._hint(db, practice, item, level, asked="（你点了第 {level} 级提示）")

    async def _hint(
        self, db: Session, practice: PracticeSession, item: SessionItem, level: int, *, asked: str
    ) -> None:
        """给出下一级提示，最多到 level 这一级。asked 是记在对话里的一句：他是怎么要的提示。"""
        level = max(1, min(HINT_LEVELS, level))
        # 逐级解锁。解题辅导里看过解答的，三级提示都开着：
        # 问完了还想请教练把关键一步再讲一遍。
        unlocked = item.max_hint_level
        again = practice.mode == str(ItemSource.PHOTO) and item.viewed_solution
        if again:
            unlocked = max(unlocked, HINT_LEVELS - 1)
        level = min(level, unlocked + 1)
        item.max_hint_level = max(item.max_hint_level, level)
        item.viewed_solution = item.viewed_solution or level >= HINT_LEVELS
        db.commit()
        if level >= HINT_LEVELS:
            # 第四级就是完整解答，由代码直接给出，不用等模型。
            self._show_solution(db, practice, item, level=level)
            self._question_done(db, practice, item)
        else:
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                # 看过解答以后的提示不是往前走，是回头再听一遍。
                text="（你想把关键一步再听一遍）" if again else asked.format(level=level),
                meta={"level": level},
            )
        step = await coach_turns.turn(
            self.runtime,
            db,
            practice,
            item=item,
            coaching=CoachInput(requested_hint_level=level, default_next="give_hint"),
        )
        self._notice_coach_fallbacks(db, practice, step)
        await self._apply(db, practice, step.turn)

    async def draft(
        self, practice_id: int, *, artifact_id: int | None = None, text: str = ""
    ) -> None:
        """学生给教练看做到一半的过程，或者问教练一句。不是交作业：不批改，不算一次作答。

        拍照的先请录入员认字。打字的话是在要提示（“不会”“给点提示”），就当点了一次提示：
        一级一级来，提示里的图也跟着画。
        """
        text = text.strip()
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item)
                self._refuse_help(practice, item)
                unread = False
                if artifact_id is not None:
                    artifact = self._own_artifact(
                        db, artifact_id, practice.student_id, ArtifactKind.WORK_PHOTO
                    )
                    artifact.session_id = practice.id
                    artifact.item_id = item.id
                    db.commit()
                    read = await pipelines.read_work(self.runtime, db, practice, artifact)
                    unread = not read
                    text = DRAFT_PHOTO if unread else f"{DRAFT_PHOTO}\n{read}"
                elif not text:
                    raise EngineError("打几个字，或者拍一张照片")
                if not unread and guards.wants_hint(text):
                    # 他开口要提示：和点提示按钮是一回事，给下一级。
                    add_turn(
                        db, practice, speaker=Speaker.STUDENT, kind=TurnKind.MESSAGE, text=text
                    )
                    await self._hint(
                        db,
                        practice,
                        item,
                        HINT_LEVELS - 1,
                        asked="（你开口要了提示，这是第 {level} 级）",
                    )
                    return
                add_turn(db, practice, speaker=Speaker.STUDENT, kind=TurnKind.MESSAGE, text=text)
                step = await coach_turns.turn(
                    self.runtime,
                    db,
                    practice,
                    item=item,
                    coaching=CoachInput(draft=True, unread=unread),
                )
                self._notice_coach_fallbacks(db, practice, step)
                await self._apply(db, practice, step.turn)

    async def view_solution(self, practice_id: int) -> None:
        """学生点了"看解答"。补漏诊断里不给看。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item)
                self._refuse_help(practice, item)
                first_time = not item.viewed_solution
                item.viewed_solution = True
                db.commit()
                if first_time:
                    self._show_solution(db, practice, item)
                    self._question_done(db, practice, item)
                if item.paper_item_id is not None:
                    # 讲评时点“看解答”：把核对过的参考解答摆出来就行，不用教练再说一轮。
                    return
                step = await coach_turns.turn(
                    self.runtime,
                    db,
                    practice,
                    item=item,
                    coaching=CoachInput(requested_hint_level=HINT_LEVELS, default_next="give_hint"),
                )
                self._notice_coach_fallbacks(db, practice, step)
                await self._apply(db, practice, step.turn)

    # ---------- 交作业 ----------

    async def submit(
        self, practice_id: int, *, artifact_id: int | None = None, text: str = ""
    ) -> None:
        """学生交了一次作答：一张照片，或者打的过程。

        补漏诊断里可以空着交：那就是“这个不会”，记一笔就换下一个知识点，不批改。
        """
        text = text.strip()
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item)
                if item.paper_item_id is not None:
                    raise EngineError(NO_SUBMIT_IN_REVIEW)
                if item.status not in (ItemStatus.READY, ItemStatus.GRADED):
                    raise EngineError("现在还不能交")
                if artifact_id is None and not text:
                    if practice.mode != MODE_DIAGNOSE:
                        raise EngineError("拍一张照片，或者把过程打出来")
                    item.status = ItemStatus.SKIPPED
                    db.commit()
                    add_turn(
                        db,
                        practice,
                        speaker=Speaker.STUDENT,
                        kind=TurnKind.MESSAGE,
                        text=BLANK_HANDIN,
                    )
                    await self._next(db, practice, item)
                    return
                if artifact_id is not None:
                    artifact = self._own_artifact(
                        db, artifact_id, practice.student_id, ArtifactKind.WORK_PHOTO
                    )
                    artifact.session_id = practice.id
                    artifact.item_id = item.id
                    db.commit()
                    shown = "（交了一张照片）"
                elif text:
                    artifact = add_artifact(
                        db,
                        practice=practice,
                        item_id=item.id,
                        kind=ArtifactKind.ANSWER_TEXT,
                        text=text,
                    )
                    shown = text
                item.attempts += 1
                item.status = ItemStatus.GRADING
                db.commit()
                add_turn(db, practice, speaker=Speaker.STUDENT, kind=TurnKind.MESSAGE, text=shown)
                context = {"item_id": item.id, "artifact_id": artifact.id}
                await self._pipeline(
                    db,
                    practice,
                    pipelines.grade_steps(practice),
                    context,
                    pipelines.grade_submission,
                )

    async def reopen_reading(self, practice_id: int) -> None:
        """学生说"读错了？"：把上次的转写拿出来让他改，改完重批。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item)
                artifact_id = (item.grading or {}).get("artifact_id")
                if item.status != ItemStatus.GRADED or not artifact_id:
                    raise EngineError("这题不是拍照交的")
                if db.get(Artifact, artifact_id) is None:
                    raise EngineError("找不到当时的照片")
                item.status = ItemStatus.GRADING
                db.commit()
                context = {"item_id": item.id, "artifact_id": artifact_id, "reopen": True}
                await self._pipeline(
                    db, practice, pipelines.GRADE_STEPS, context, pipelines.grade_submission
                )

    # ---------- 换题、确认、结束 ----------

    async def next_question(self, practice_id: int, *, direction: str = "") -> None:
        """换一题。direction 是 easier 或 harder 时调一档难度。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item, need_item=False)
                await self._next(
                    db,
                    practice,
                    item,
                    direction=direction,
                    decided_by="student" if direction else "code",
                    reason="孩子点了“太难了”"
                    if direction == "easier"
                    else "孩子点了“太简单了”"
                    if direction == "harder"
                    else "",
                )

    async def confirm(
        self,
        practice_id: int,
        confirmation_id: int,
        *,
        status: str,
        lines: list[str] | None = None,
        stem: str = "",
        figure_note: str = "",
    ) -> None:
        """学生处理了一张确认卡：看过了、改过了，或者说读错了。流程从停下的地方接着跑。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, _ = self._load(db, practice_id)
                if practice.status != SessionStatus.WAITING:
                    raise EngineError("现在没有等你确认的事")
                confirmation = get_confirmation(db, confirmation_id, student_id=practice.student_id)
                if confirmation is None or confirmation.status != ConfirmationStatus.PENDING:
                    raise EngineError("这张确认卡已经处理过了")
                run = get_run(db, confirmation.run_id)
                rejected = status == ConfirmationStatus.REJECTED
                payload = confirmation.payload or {}

                if confirmation.kind == ConfirmationKind.QUESTION_READ:
                    new_stem = stem.strip() or ("" if rejected else payload.get("stem", ""))
                    if not rejected and not new_stem:
                        raise EngineError("题目不能是空的")
                    edited = new_stem != payload.get("stem", "")
                    resolution = {
                        "status": status,
                        "stem": new_stem,
                        "figure_note": figure_note or payload.get("figure_note", ""),
                    }
                else:
                    new_lines = [line.strip() for line in (lines or []) if line.strip()]
                    if not rejected and not new_lines:
                        raise EngineError("作答不能是空的；读错了就点重新来")
                    edited = new_lines != payload.get("lines", [])
                    resolution = {"status": status, "lines": new_lines}
                if edited and not rejected:
                    status = ConfirmationStatus.EDITED
                    resolution["status"] = status
                resolve_confirmation(db, confirmation, status=status, resolution=resolution)
                finish_step(db, run, CONFIRM_STEP, resolution)
                practice.status = SessionStatus.ACTIVE
                practice.waiting_for = ""
                set_run_status(db, run, RunStatus.RUNNING)
                db.commit()
                body = (
                    pipelines.read_own_question
                    if confirmation.kind == ConfirmationKind.QUESTION_READ
                    else pipelines.grade_submission
                )
                await self._drive(db, practice, run, body)

    async def end(self, practice_id: int, reason: str = "student") -> None:
        """结束练习并收尾。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, _ = self._load(db, practice_id)
                if practice.status == SessionStatus.ENDED:
                    return
                await self._wrap_up(db, practice, reason)

    async def sweep_idle(self) -> list[int]:
        """孩子离开太久的练习，替他收尾：写小结、把值得记的记下来。返回收了哪几场。"""
        with self.runtime.db() as db:
            left = idle_sessions(db)
        for practice_id in left:
            await self.end(practice_id, reason="idle")
        return left

    async def resume(self, practice_id: int) -> None:
        """暂停之后接着练。"""
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                if practice.status != SessionStatus.PAUSED:
                    return
                practice.status = SessionStatus.ACTIVE
                db.commit()
                add_turn(
                    db,
                    practice,
                    speaker=Speaker.SYSTEM,
                    kind=TurnKind.NOTE,
                    text=RESUMED_NOTE,
                )
                self._coach_fallbacks[practice.id] = 0
                step = await self._coach(db, practice, item)
                self._notice_coach_fallbacks(db, practice, step)

    def feedback(self, practice_id: int, *, rating: int, note: str = "") -> None:
        """练完之后学生点的一键评价。"""
        with self.runtime.db() as db:
            practice = get_session(db, practice_id)
            if practice is None:
                raise EngineError("没有这次练习")
            practice.feedback_rating = rating
            practice.feedback_note = note.strip()
            db.commit()

    # ---------- 讲评试卷 ----------

    async def variant(self, practice_id: int) -> None:
        """刚讲完一道题，马上做一道它的变式题：讲评卷子时，或者解题辅导问完一道题时。

        这道变式题就是这道错题排着的第一次复习，挪到现在做：做对了，那一次复习算过了。
        """
        async with self._lock(practice_id):
            with self.runtime.db() as db:
                practice, item = self._load(db, practice_id)
                self._ensure_active(db, practice, item)
                if item is None:
                    raise EngineError(NOT_ON_PAPER)
                if item.paper_item_id is not None:
                    await self._variant(db, practice, item)
                elif practice.mode == str(ItemSource.PHOTO) and item.source == str(
                    ItemSource.PHOTO
                ):
                    await self._help_variant(db, practice, item)
                else:
                    raise EngineError(NOT_ON_PAPER)

    async def _help_variant(
        self, db: Session, practice: PracticeSession, item: SessionItem
    ) -> None:
        """解题辅导里，学生点了“再练一道类似的”：趁热做一道类似的，当场出题。

        它就是这道错题排着的第一次复习，挪到现在做。不提前备：这一步要不要，由学生自己点，
        点了才花出题和验题的功夫。
        """
        review = mistakes.open_review(db, item)
        if review is None:
            raise EngineError(NOT_HELPED)
        self._review_item(db, practice, review)
        await self._prepare_current(db, practice)

    def _question_done(self, db: Session, practice: PracticeSession, item: SessionItem) -> None:
        """解题辅导里学生看了讲解：这道题就问完了。

        没能独立做出来的现在就记进错题本，不等收尾：他要是点“再练一道类似的”，用的就是它排着的
        第一次复习。记错题不调模型。
        """
        if practice.mode != str(ItemSource.PHOTO) or item.source != str(ItemSource.PHOTO):
            return
        pipelines.remember(db, practice, item)

    async def _variant(self, db: Session, practice: PracticeSession, item: SessionItem) -> None:
        """教练提议或者学生点了“做一道变式题”。没有排着的复习，就当是换下一道。"""
        review = self._paper_review_of(db, item)
        if review is None:
            raise EngineError(NO_VARIANT)
        self._leave_paper_item(db, practice, item)
        self._review_item(db, practice, review)
        await self._prepare_current(db, practice)

    def _paper_review_of(self, db: Session, item: SessionItem) -> Review | None:
        """卷子上这道题在错题本里的那一道，接下来要做的那次复习。"""
        if item is None or item.paper_item_id is None:
            return None
        mistake = mistakes.of_paper_item(db, item.paper_item_id)
        return mistakes.pending_review(db, mistake) if mistake is not None else None

    def _leave_paper_item(self, db: Session, practice: PracticeSession, item: SessionItem) -> None:
        """卷子上的一道题讲到这里为止：说一声是讲完了还是跳过了，卷子上记成“讲过”。"""
        paper_item = db.get(PaperItem, item.paper_item_id or 0)
        skipped = not coach_turns.talked(db, item)
        number = paper_item.number if paper_item is not None else ""
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=(paper_review.SKIPPED_NOTE if skipped else paper_review.EXPLAINED_NOTE).format(
                number=number
            ),
            meta={"outcome": paper_review.SKIPPED if skipped else paper_review.EXPLAINED},
        )
        if paper_item is not None:
            paper_item.reviewed = True
            db.commit()

    async def _next_paper(
        self, db: Session, practice: PracticeSession, item: SessionItem | None
    ) -> None:
        """讲评换下一道：卷子上这道题记下讲到哪了，再从清单里取下一道。清单上的都讲过了，收工。"""
        if item is not None and item.paper_item_id is not None:
            self._leave_paper_item(db, practice, item)
        elif item is not None and item.status not in (ItemStatus.GRADED, ItemStatus.SKIPPED):
            # 插进来的变式题没做完就走了：那一次复习还留着，到期再做。
            item.status = ItemStatus.SKIPPED
            db.commit()
        done = {row.paper_item_id for row in items_of(db, practice) if row.paper_item_id}
        left = [
            paper_item_id
            for paper_item_id in paper_review.order_of(db, practice)
            if paper_item_id not in done
        ]
        if not left:
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=paper_review.DONE_NOTE,
            )
            await self._wrap_up(db, practice, "paper_done")
            return
        paper_review.add_paper_item(db, practice, db.get(PaperItem, left[0]))
        await self._pipeline(db, practice, paper_review.GREET_STEPS, {}, paper_review.next_paper)

    # ---------- 解题辅导：从一页上挑题 ----------

    async def read_source_page(self, student_id: int, artifact_id: int, subject: str = "") -> dict:
        """这一页上有哪几道题：题号、题干开头、大概的位置。只读不存，孩子点了哪一道才开始辅导。"""
        with self.runtime.db() as db:
            artifact = self._own_artifact(db, artifact_id, student_id, ArtifactKind.SOURCE_PAGE)
            path = Path(self.runtime.data_dir) / artifact.path
            chosen = self._subject_of(db, db.get(Student, student_id), subject)
        return await helping.read_page(
            self.runtime, student_id=student_id, path=path, subject=chosen
        )

    def begin_from_page(
        self,
        *,
        student_id: int,
        artifact_id: int,
        box: list[int],
        number: str = "",
        head: str = "",
        uploaded: list[int] | None = None,
        subject: str = "",
    ) -> int:
        """孩子从这一页上点了一道题，开一次解题辅导。

        题目还没裁：见 _cut_out，它跑在后台。number、head 是录入员读出来的题号和题干开头，
        裁之前照着把上下沿定位准；孩子自己拖过框的不带。
        uploaded 是同一批传进来、用来挑题的页。选中的这一页留作这道题的出处，其余没用上的删掉。
        """
        if not valid_box(box):
            raise EngineError("框不对：在图上把整道题框进去")
        with self.runtime.db() as db:
            student = db.get(Student, student_id)
            if student is None:
                raise EngineError("没有这个学生档案")
            subject = self._subject_of(db, student, subject)
            source = self._own_artifact(db, artifact_id, student_id, ArtifactKind.SOURCE_PAGE)
            self._check_tabs(db, student_id)
            source = self._fresh_photo(db, source)
            practice = create_session(
                db, student_id=student_id, mode=str(ItemSource.PHOTO), subject=subject
            )
            item = self._blank_item(db, practice, tier=student_model.start_tier())
            source.session_id = practice.id
            source.item_id = item.id
            source.transcription = {"box": box, "number": number.strip(), "head": head.strip()}
            for page_id in uploaded or []:
                self._drop_page(db, page_id, student_id)
            db.commit()
            return practice.id

    def _check_tabs(self, db: Session, student_id: int) -> None:
        """开着的解题辅导太多了：先结束几道再录。"""
        open_now = sum(
            1
            for practice in sessions_of(db, student_id)
            if practice.status != SessionStatus.ENDED and practice.mode == str(ItemSource.PHOTO)
        )
        if open_now >= MAX_TABS:
            raise EngineError(f"开着的题太多了（一次最多 {MAX_TABS} 道），先结束几道再录")

    def _fresh_photo(self, db: Session, artifact: Artifact) -> Artifact:
        """这道题的照片（或者挑出它的那一页）已经挂在另一道题上了：另记一行、指向同一个文件，
        不去抢那一道的。解题辅导可以同时开着好几道，同一张照片、同一页可以先后带来两次。
        """
        if artifact.session_id is None:
            return artifact
        return add_artifact(
            db,
            kind=artifact.kind,
            student_id=artifact.student_id,
            path=artifact.path,
            media_type=artifact.media_type,
        )

    async def _cut_out(self, db: Session, practice: PracticeSession, item: SessionItem) -> None:
        """把挑中的题从这一页上裁下来，存成这道题的题目照片。

        是录入员读出来的题，就先把上下沿定位准（见 papers.locate_box）；孩子自己框的照框裁。
        裁不出来这道题就作废，请孩子回去重新框。
        """
        source = next(
            (row for row in artifacts_of_item(db, item.id) if row.kind == ArtifactKind.SOURCE_PAGE),
            None,
        )
        if source is None:
            return
        info = source.transcription or {}
        box = list(info.get("box") or [])
        path = Path(self.runtime.data_dir) / source.path
        try:
            number, head = str(info.get("number") or ""), str(info.get("head") or "")
            if number and box:
                box, located = await papers.locate_box(
                    self.runtime,
                    student_id=practice.student_id,
                    number=number,
                    head=head,
                    box=box,
                    page_image=crops.Page(load_page(path)),
                    pack=load_subject_pack(practice.subject),
                )
            photo_id = helping.crop_question(
                db,
                student_id=practice.student_id,
                path=path,
                box=box,
                data_dir=Path(self.runtime.data_dir),
            )
        except HelpError as error:
            item.status = ItemStatus.VOID
            db.commit()
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=f"这道题没能从页上裁出来（{error}）。回到解题辅导，重新框一下。",
            )
            return
        photo = db.get(Artifact, photo_id)
        photo.session_id = practice.id
        photo.item_id = item.id
        db.commit()

    def _drop_page(self, db: Session, artifact_id: int, student_id: int) -> None:
        """删掉一页传来挑题、没用上的页：文件和记录一起删。已经挂在某道题上的不动。"""
        artifact = db.get(Artifact, artifact_id)
        if (
            artifact is None
            or artifact.student_id != student_id
            or artifact.kind != ArtifactKind.SOURCE_PAGE
            or artifact.session_id is not None
        ):
            return
        (Path(self.runtime.data_dir) / artifact.path).unlink(missing_ok=True)
        db.delete(artifact)

    # ---------- 试卷 ----------

    def start_paper(
        self,
        *,
        student_id: int,
        artifact_ids: list[int],
        subject: str = "math",
        title: str = "",
        exam_date: str = "",
    ) -> int:
        """建一份卷子的档，记下每一页的照片。读卷是模型的事，见 intake。"""
        with self.runtime.db() as db:
            student = db.get(Student, student_id)
            if student is None or student.archived_at is not None:
                raise EngineError("没有这个学生档案")
            if not artifact_ids or len(artifact_ids) > papers.MAX_PAGES:
                raise EngineError(f"一份卷子传 1 到 {papers.MAX_PAGES} 页")
            if subject not in list_subject_packs():
                raise EngineError("还没有这个学科")
            for artifact_id in artifact_ids:
                self._own_artifact(db, artifact_id, student_id, ArtifactKind.PAPER_PAGE)
            return papers.create_paper(
                db,
                student_id=student_id,
                subject=subject,
                artifact_ids=artifact_ids,
                title=title,
                exam_date=exam_date,
            ).id

    async def intake(self, paper_id: int, *, fresh: bool = False) -> None:
        """读一份卷子：读卷面、备题，然后停下来等家长核对。

        出过错的从头接不上的地方接着来；fresh 是从头重读（比如一页都没读出来）。
        """
        async with self._paper_lock(paper_id):
            with self.runtime.db() as db:
                paper = papers.get_paper(db, paper_id)
                if paper is None:
                    raise EngineError("没有这份卷子")
                if paper.status == PaperStatus.CONFIRMING:
                    raise EngineError(PAPER_NEEDS_CHECK)
                if self._paper_busy(db, paper):
                    raise EngineError(PAPER_WORKING)
                # 入了库的卷子，只有流水线停在半路上没跑完的（多半是写报告那一步关了应用，
                # 或者出了错）才许接着来。入库那一步重复调用不会入两遍，
                # 所以从停下的那一步接着跑就是了。
                run = None if fresh else self._resumable_run(db, paper)
                if paper.status == PaperStatus.READY and run is None:
                    raise EngineError(PAPER_IS_READY)
                if run is None:
                    run = start_run(
                        db,
                        kind="intake_paper",
                        steps=papers.INTAKE_STEPS,
                        student_id=paper.student_id,
                        paper_id=paper.id,
                    )
                else:
                    set_run_status(db, run, RunStatus.RUNNING)
                    run.error = ""
                if paper.status != PaperStatus.READY:
                    paper.status = PaperStatus.IMPORTING
                    paper.note = ""
                db.commit()
                await self._drive_paper(db, paper, run)

    def _resumable_run(self, db: Session, paper) -> PipelineRun | None:
        """上次没跑完、还能接着跑的那条流水线。读卷就失败的那条不算，那种要从头重读。"""
        run = papers.latest_run(db, paper)
        if run is None or run.status != RunStatus.FAILED or run.error == papers.READ_FAILED:
            return None
        return run

    async def _drive_paper(self, db: Session, paper, run: PipelineRun) -> None:
        """跑录入流水线。中途出错就记下来，卷子留在录入中，界面上给出"继续"。

        自己出的练习卷回填进来的，跑的是回填那一条（不用读卷面、不用核对）。
        """
        body = papers.fill_paper if run.kind == "fill_paper" else papers.intake_paper
        try:
            await body(self.runtime, db, paper, run)
        except Exception as error:
            log.exception("卷子 %s 的录入流水线出错", paper.id)
            fail_run(db, run, f"{type(error).__name__}: {error}")
            return
        if run.status == RunStatus.RUNNING:
            set_run_status(db, run, RunStatus.DONE)

    async def confirm_paper(
        self,
        paper_id: int,
        confirmation_id: int,
        *,
        status: str,
        items: list | None = None,
        title: str = "",
        total_score: float | None = None,
        score: float | None = None,
        exam_date: str | None = None,
    ) -> None:
        """家长交回了卷子的确认卡。说读错了就整份作废；核对过的入库、诊断、写报告。

        exam_date 没提（None）就不动它；提了空的，是家长在核对卡上把它去掉了。
        """
        async with self._paper_lock(paper_id):
            with self.runtime.db() as db:
                paper = papers.get_paper(db, paper_id)
                if paper is None:
                    raise EngineError("没有这份卷子")
                if paper.status != PaperStatus.CONFIRMING:
                    raise EngineError(NO_PAPER_CHECK)
                confirmation = get_confirmation(db, confirmation_id, student_id=paper.student_id)
                if (
                    confirmation is None
                    or confirmation.paper_id != paper.id
                    or confirmation.status != ConfirmationStatus.PENDING
                ):
                    raise EngineError(CARD_HANDLED)
                run = get_run(db, confirmation.run_id)
                draft = (run.context.get("items") or []) if run else []
                rejected = status == ConfirmationStatus.REJECTED
                resolution = {
                    "status": ConfirmationStatus.REJECTED
                    if rejected
                    else ConfirmationStatus.ACCEPTED,
                    "items": [],
                    "title": title.strip(),
                    "total_score": total_score,
                    "score": score,
                }
                if exam_date is not None:
                    resolution["exam_date"] = exam_date.strip()
                if not rejected:
                    missing = papers.unchecked(draft, items)
                    if missing:
                        raise EngineError(UNCHECKED.format(count=len(missing)))
                    known = {
                        kp_id
                        for kp_id, _ in kb.catalogue_upto(db, paper.grade, subject=paper.subject)
                    }
                    try:
                        cleaned = papers.clean_items(items, known)
                    except ValueError as error:
                        raise EngineError(str(error)) from error
                    if not cleaned:
                        raise EngineError(papers.NEED_ITEMS)
                    resolution["items"] = cleaned
                    resolution["status"] = (
                        ConfirmationStatus.EDITED
                        if _was_edited(draft, items)
                        else ConfirmationStatus.ACCEPTED
                    )
                papers.resolve(db, paper, run, confirmation, resolution)
                await self._drive_paper(db, paper, run)

    def paper_view(self, paper_id: int) -> dict:
        """一份卷子现在的全貌：到哪一步了、等不等核对、核对用的稿子、入库后的题。"""
        with self.runtime.db() as db:
            paper = papers.get_paper(db, paper_id)
            if paper is None:
                raise EngineError("没有这份卷子")
            student = db.get(Student, paper.student_id)
            pack = load_subject_pack(paper.subject)
            pages = papers.pages_of(db, paper)
            run = papers.latest_run(db, paper)
            report = papers.report_of(db, paper)
            items = papers.items_of_paper(db, paper)
            confirmation = papers.pending_confirmation(db, paper)
            state = intake_state(db, paper, run)
            return {
                "paper": {
                    "id": paper.id,
                    "student_id": paper.student_id,
                    "subject": paper.subject,
                    "title": paper.title,
                    "grade": paper.grade,
                    "exam_date": paper.exam_date,
                    "total_score": paper.total_score,
                    "score": paper.score,
                    "status": paper.status,
                    "note": paper.note,
                    # 自己出的练习卷回填进来的：来源是哪张卷子、做了多久。
                    "worksheet_id": paper.worksheet_id,
                    "minutes_taken": paper.minutes_taken,
                    "created_at": iso_z(paper.created_at),
                    "confirmed_at": iso_z(paper.confirmed_at) if paper.confirmed_at else None,
                },
                "student": {
                    "id": student.id,
                    "name": student.name,
                    "nickname": student.nickname,
                    "grade_label": grade_label(student.grade),
                    "coach_name": student.coach_name,
                    "share_questions": student.share_questions,
                    "onboarding_state": student.onboarding_state,
                },
                "pages": [
                    {"id": artifact.id, "url": f"/api/files/{artifact.id}", "number": number}
                    for number, artifact in enumerate(pages, 1)
                ],
                "busy": self._paper_busy(db, paper),
                "stage": state["stage"],
                "stage_word": STAGE_WORDS.get(state["stage"], ""),
                "progress": (run.context.get("progress") if run else None),
                "draft": (
                    papers.draft_view(run, db, pack)
                    if paper.status == PaperStatus.CONFIRMING and run is not None
                    else None
                ),
                "items": [papers.item_view(item, db, pack) for item in items],
                "confirmation": {"id": confirmation.id} if confirmation else None,
                "report": (
                    {"id": report.id, "kind": report.kind, "title": report.title}
                    if report
                    else None
                ),
                "error": state["error"],
                # 读不出来只能重读；别处出错可以从停下的一步接着来。
                "can_reread": state["can_reread"],
                "can_resume": state["can_resume"],
                "runs": self._runs(db, paper.id, paper=True),
            }

    def paper_overview(self, student_id: int) -> dict:
        """“试卷”页最上面那块汇总：各科到现在的状况、每一次考试、要家长处理的卷子。"""
        with self.runtime.db() as db:
            if db.get(Student, student_id) is None:
                raise EngineError("没有这个学生档案")
            found = exams.overview(db, student_id)
        attention = []
        for row in self.paper_list(student_id):
            what, word = _needs_parent(row)
            if what:
                attention.append(
                    {
                        "paper_id": row["id"],
                        "title": row["title"],
                        "subject": row["subject"],
                        "what": what,
                        "word": word,
                    }
                )
        found["attention"] = attention
        return found

    def paper_review_view(self, paper_id: int) -> dict:
        """一份卷子的讲评：还有哪几道要讲，讲过的每道题上说了什么、做了什么变式题。"""
        with self.runtime.db() as db:
            paper = papers.get_paper(db, paper_id)
            if paper is None:
                raise EngineError("没有这份卷子")
            student = db.get(Student, paper.student_id)
            pack = load_subject_pack(paper.subject)
            todo = paper_review.order_by_code(
                paper_review.targets(db, paper),
                progress.taught_kps(db, student, subject=paper.subject),
            )
            numbers = {item.id: item.number for item in papers.items_of_paper(db, paper)}
            practices = db.scalars(
                select(PracticeSession)
                .where(
                    PracticeSession.paper_id == paper.id,
                    PracticeSession.student_id == paper.student_id,
                )
                .order_by(PracticeSession.id)
            ).all()
            sessions = []
            for practice in practices:
                current, entries = None, []
                for item in items_of(db, practice):
                    if item.paper_item_id is not None:
                        current = {
                            "paper_item_id": item.paper_item_id,
                            "number": numbers.get(item.paper_item_id, ""),
                            "state": paper_review.state_of(db, item),
                            "turns": [_turn_view(turn) for turn in turns_of_item(db, item.id)],
                            "variant": None,
                        }
                        entries.append(current)
                    elif current is not None and item.review_id is not None:
                        # 变式题紧跟在它所属的那道题后面。
                        current["variant"] = {
                            "id": item.id,
                            "stem": item.stem,
                            "figure_note": item.figure_note,
                            "status": item.status,
                            "grading": _item_view(item, pack, db)["grading"],
                            "passed": mistakes.review_verdict(item)[0] if item.grading else None,
                            "turns": [_turn_view(turn) for turn in turns_of_item(db, item.id)],
                        }
                sessions.append(
                    {
                        "id": practice.id,
                        "status": practice.status,
                        "started_at": iso_z(practice.created_at),
                        "ended_at": iso_z(practice.ended_at) if practice.ended_at else None,
                        "notes": [
                            _turn_view(turn)
                            for turn in list_turns(db, practice)
                            if turn.item_id is None
                        ],
                        "items": entries,
                    }
                )
            return {
                "paper_id": paper.id,
                "title": paper.title,
                "todo": [
                    {
                        "paper_item_id": item.id,
                        "number": item.number,
                        "mark": item.mark,
                        "mark_word": papers.MARK_WORDS.get(item.mark, item.mark),
                    }
                    for item in todo
                ],
                "active": next(
                    (
                        practice.id
                        for practice in practices
                        if practice.status != SessionStatus.ENDED
                    ),
                    None,
                ),
                "sessions": sessions,
            }

    def paper_list(self, student_id: int) -> list[dict]:
        """一个孩子的卷子，新的在前。"""
        with self.runtime.db() as db:
            rows = []
            for paper in papers.papers_of(db, student_id):
                row = papers.summary(db, paper)
                row["created_at"] = iso_z(paper.created_at)
                row["confirmed_at"] = iso_z(paper.confirmed_at) if paper.confirmed_at else None
                state = intake_state(db, paper, papers.latest_run(db, paper))
                # 录到一半断了、还没入库：列表里得叫人回来接着录，不能一直写着“录入中”。
                row["stalled"] = state["can_reread"] or (
                    state["can_resume"] and paper.status != PaperStatus.READY
                )
                # 入了库、报告没写完的也一样：卷子在，报告得补上。
                row["report_pending"] = state["can_resume"] and paper.status == PaperStatus.READY
                rows.append(row)
            return rows

    def update_paper(
        self,
        paper_id: int,
        *,
        title: str | None = None,
        exam_date: str | None = None,
        total_score: float | None = None,
        score: float | None = None,
        note: str | None = None,
    ) -> None:
        """改一份卷子的标题、考试日期、分数、备注。"""
        with self.runtime.db() as db:
            paper = papers.get_paper(db, paper_id)
            if paper is None:
                raise EngineError("没有这份卷子")
            if title is not None:
                paper.title = title.strip()[:120]
            if exam_date is not None:
                paper.exam_date = exam_date.strip()[:20]
            if total_score is not None:
                paper.total_score = total_score
            if score is not None:
                paper.score = score
            if note is not None:
                paper.note = note.strip()[:500]
            db.commit()

    def start_fill(self, worksheet_id: int, payload: dict) -> int:
        """自己出的练习卷做完了：立一份卷子的档，回填的流水线在后台跑（见 papers.fill_paper）。"""
        with self.runtime.db() as db:
            sheet = db.get(Worksheet, worksheet_id)
            if sheet is None:
                raise EngineError("没有这张练习卷")
            pending = sum(1 for row in papers.sheet_items(db, sheet.id) if row.status == "pending")
            if pending:
                raise EngineError(f"这张练习卷还有 {pending} 道题没出出来，先点“接着出”")
            if not payload.get("items"):
                raise EngineError("至少回填一道题的对错或得分")
            # 一张练习卷只录一份卷子：手滑交了两遍，不能记成考了两回。
            filled = db.scalars(select(Paper).where(Paper.worksheet_id == sheet.id)).first()
            if filled is not None:
                raise EngineError("这张练习卷已经回填过了，卷子在“试卷”里")
            paper = papers.create_fill_paper(db, sheet=sheet, payload=payload)
            db.commit()
            return paper.id

    async def fill_sheet(self, worksheet_id: int, payload: dict) -> None:
        """跑回填的流水线（见 start_fill）：开一条流水线，批主观题、入库、写报告。"""
        with self.runtime.db() as db:
            paper = db.scalars(
                select(Paper).where(Paper.worksheet_id == worksheet_id).order_by(Paper.id.desc())
            ).first()
            if paper is None:
                raise EngineError("没有这份卷子")
            paper_id = paper.id
            run = papers.latest_run(db, paper)
            if run is None:
                run = start_run(
                    db,
                    kind="fill_paper",
                    steps=papers.FILL_STEPS,
                    student_id=paper.student_id,
                    paper_id=paper.id,
                    context={"fill": payload},
                )
            else:
                set_run_status(db, run, RunStatus.RUNNING)
                run.error = ""
            db.commit()
        async with self._paper_lock(paper_id):
            with self.runtime.db() as db:
                paper = papers.get_paper(db, paper_id)
                run = papers.latest_run(db, paper)
                await self._drive_paper(db, paper, run)

    async def revise_paper_item(self, paper_id: int, item_id: int, text: str) -> dict:
        """卷子上一道按采分点批过的主观题：学生改了第二稿，再批一遍
        （升格，见 papers.revise_item）。"""
        async with self._paper_lock(paper_id):
            with self.runtime.db() as db:
                paper = papers.get_paper(db, paper_id)
                if paper is None:
                    raise EngineError("没有这份卷子")
                if paper.status != PaperStatus.READY:
                    raise EngineError("卷子还没入库")
                item = db.get(PaperItem, item_id)
                if item is None or item.paper_id != paper.id:
                    raise EngineError("这份卷子上没有这道题")
                try:
                    return await papers.revise_item(self.runtime, db, paper, item, text)
                except ValueError as error:
                    raise EngineError(str(error)) from error

    async def solve_paper_item(self, paper_id: int, item_id: int) -> dict:
        """让验题员解一份入库卷子上的一道题（老师判对、录卷时先没解的）。解不出来，原话告诉家长。"""
        async with self._paper_lock(paper_id):
            with self.runtime.db() as db:
                paper = papers.get_paper(db, paper_id)
                if paper is None:
                    raise EngineError("没有这份卷子")
                if paper.status != PaperStatus.READY:
                    raise EngineError("卷子还没入库：核对的时候看")
                item = db.get(PaperItem, item_id)
                if item is None or item.paper_id != paper.id:
                    raise EngineError("这份卷子上没有这道题")
                if not item.solution_steps:
                    try:
                        await papers.solve_item(
                            self.runtime, db, paper, item, load_subject_pack(paper.subject)
                        )
                    except ValueError as error:
                        raise EngineError(f"验题员没能解出这道题：{error}") from error
        return self.paper_view(paper_id)

    def correct_solution(
        self,
        paper_id: int,
        item_id: int,
        *,
        solution_steps: list[str],
        final_answer: str,
        key_idea: str,
    ) -> None:
        """改一份入库卷子上的一道题的参考解答。

        讲评和出变式题都以它为准，录卷子时核对漏了的，之后在这里改。错题本里那一道跟着改。
        卷面上这道题的对错不跟着变：那是老师批的。
        """
        with self.runtime.db() as db:
            paper = papers.get_paper(db, paper_id)
            if paper is None:
                raise EngineError("没有这份卷子")
            if paper.status != PaperStatus.READY:
                raise EngineError("卷子还没入库：核对的时候改")
            item = db.get(PaperItem, item_id)
            if item is None or item.paper_id != paper.id:
                raise EngineError("这份卷子上没有这道题")
            steps = [step.strip() for step in solution_steps if step.strip()]
            answer = final_answer.strip()
            if not steps:
                raise EngineError("参考解答不能是空的")
            if not answer and not is_proof(item.stem):
                raise EngineError("写上最终答案：讲评时拿它核对教练说的对不对")
            # 存在库里的列表不能就地改：换一份新的，写盘时才看得出变了。
            item.solution_steps = steps
            item.final_answer = answer
            item.key_idea = key_idea.strip()
            mistake = mistakes.of_paper_item(db, item.id)
            if mistake is not None:
                mistake.solution_steps = list(steps)
                mistake.final_answer = answer
            db.commit()

    def discard_paper(self, paper_id: int) -> None:
        """扔掉一份没入库的卷子（读不出来的、核对时发现不对的）。入库的不能删：错题和报告都连着它。"""
        with self.runtime.db() as db:
            paper = papers.get_paper(db, paper_id)
            if paper is None:
                raise EngineError("没有这份卷子")
            if paper.status == PaperStatus.READY:
                raise EngineError("已经入库的卷子不能删，错题和报告都连着它")
            if self._paper_busy(db, paper):
                raise EngineError(PAPER_WORKING)
            for confirmation in db.scalars(
                select(Confirmation).where(Confirmation.paper_id == paper.id)
            ).all():
                db.delete(confirmation)
            for run in db.scalars(
                select(PipelineRun).where(PipelineRun.paper_id == paper.id)
            ).all():
                for step in db.scalars(
                    select(PipelineStep).where(PipelineStep.run_id == run.id)
                ).all():
                    db.delete(step)
                db.flush()  # 步骤的外键指着流水线，要先删掉并落库
                db.delete(run)
            for artifact in papers.pages_of(db, paper):
                (Path(self.runtime.data_dir) / artifact.path).unlink(missing_ok=True)
                db.delete(artifact)
            db.delete(paper)
            db.commit()

    def check_paper(self, paper_id: int, action: str) -> None:
        """试卷的某个动作现在能不能做。"""
        with self.runtime.db() as db:
            paper = papers.get_paper(db, paper_id)
            if paper is None:
                raise EngineError("没有这份卷子")
            if self._paper_busy(db, paper):
                raise EngineError(PAPER_WORKING)
            if action == "confirm":
                if paper.status != PaperStatus.CONFIRMING:
                    raise EngineError(NO_PAPER_CHECK)
            elif paper.status == PaperStatus.CONFIRMING:
                raise EngineError(PAPER_NEEDS_CHECK)
            elif (
                paper.status == PaperStatus.READY
                and not intake_state(db, paper, papers.latest_run(db, paper))["can_resume"]
            ):
                # 入了库、可流水线还停在半路上（报告没写完）的，许接着来。
                raise EngineError(PAPER_IS_READY)

    def _paper_busy(self, db: Session, paper) -> bool:
        running = db.scalar(
            select(func.count())
            .select_from(PipelineRun)
            .where(PipelineRun.paper_id == paper.id, PipelineRun.status == RunStatus.RUNNING)
        )
        return bool(running)

    def _paper_lock(self, paper_id: int) -> asyncio.Lock:
        return self._paper_locks.setdefault(paper_id, asyncio.Lock())

    # ---------- 界面要看的东西 ----------

    def touch(self, practice_id: int) -> None:
        """孩子做了一个动作：也算一声“还在”（见 harness/active.py）。"""
        with self.runtime.db() as db:
            practice = get_session(db, practice_id)
            if practice is not None and practice.status != SessionStatus.ENDED:
                active_time.tick(practice)
                db.commit()

    def present(self, practice_id: int, *, active: bool = True) -> dict:
        """练习页报一声“孩子还在”（active 是假：页面切到后台，或者离开了）。

        顺便把练习现在的状态给他。
        """
        with self.runtime.db() as db:
            practice = get_session(db, practice_id)
            if practice is None:
                raise EngineError("没有这次练习")
            if practice.status != SessionStatus.ENDED:
                active_time.tick(practice, active=active)
                db.commit()
        return self.view(practice_id)

    def view(self, practice_id: int) -> dict:
        """一次练习现在的全貌。参考解答在学生点"看解答"之前不发出去。"""
        with self.runtime.db() as db:
            practice = get_session(db, practice_id)
            if practice is None:
                raise EngineError("没有这次练习")
            student = db.get(Student, practice.student_id)
            item = current_item(db, practice)
            turns = list_turns(db, practice)
            confirmation = pending_confirmation(db, practice)
            runs = self._runs(db, practice.id)
            busy = self._busy(db, practice)
            elapsed = self._elapsed(practice)
            pack = load_subject_pack(practice.subject)
            review = practice.mode == str(ItemSource.REVIEW)
            item_view = (
                None
                if item is None or item.status == ItemStatus.VOID
                else _item_view(item, pack, db, practice)
            )
            confirmation_view = _confirmation_view(confirmation) if confirmation else None
            # 盲测：没做完之前不说这一组考哪几个，一道一道交了才逐道说。
            blind = practice.mode == coach_turns.MODE_MIX and practice.status != SessionStatus.ENDED
            session_view = {
                "id": practice.id,
                "student_id": practice.student_id,
                "status": practice.status,
                "waiting_for": practice.waiting_for,
                "mode": practice.mode,
                "subject": practice.subject,
                "focus_kp_id": practice.focus_kp_id,
                # 这次围着哪几个知识点转：单独练是一个，组合题是几个，别的练习是空的。
                "kp_ids": [] if blind else focus_kps(practice),
                "title": practice.title,
                # 盲测：做到第几道，一共几道。
                "mix": self._mix_progress(db, practice)
                if practice.mode == coach_turns.MODE_MIX
                else None,
                # 错题复习：这是第几道，后面还有几道到期的。
                "reviews": self._review_progress(db, practice) if review else None,
                # 补漏诊断：做到第几个知识点，后面还有几个。
                "diagnosis": (
                    self._diagnosis_progress(db, practice)
                    if practice.mode == MODE_DIAGNOSE
                    else None
                ),
                # 讲评试卷：清单，每道题讲到哪了。
                "paper": (
                    paper_review.progress_of(db, practice)
                    if practice.mode == paper_review.MODE
                    else None
                ),
                # 课外探索：他问了什么、挂了哪些知识点、可以看的材料。
                "explore": (explore.view(db, practice) if practice.mode == explore.MODE else None),
                # 从这次练的知识点往下走：先补什么、把这个练熟、接着学什么。见 _where_next。
                "next": self._where_next(db, practice, item, student),
                "started_at": iso_z(practice.created_at),
                "ended_at": iso_z(practice.ended_at) if practice.ended_at else None,
                "end_reason": practice.end_reason,
                "elapsed_seconds": elapsed,
                "summary": practice.summary,
                "feedback_rating": practice.feedback_rating,
                "feedback_note": practice.feedback_note,
            }
            student_view = {
                "id": student.id,
                "name": student.name,
                "nickname": student.nickname,
                "coach_name": student.coach_name,
                "grade_label": grade_label(student.grade),
                "avatar": student.avatar,
            }
            turn_views = _turns_view(turns, item, db)
        return {
            "session": session_view,
            "student": student_view,
            "item": item_view,
            "turns": turn_views,
            "confirmation": confirmation_view,
            "busy": busy,
            "runs": runs,
            "at_work": invoke.at_work(practice.id),
            # 此刻谁在想、想到哪了：界面摆一块缩略的“在想……”，点开才看。
            "thinking": invoke.thinking_of(practice.id),
        }

    def _where_next(
        self, db: Session, practice: PracticeSession, item: SessionItem | None, student: Student
    ) -> list[dict] | None:
        """从这次练的知识点往下走（怎么排的见 planning.after）。

        解题辅导：手上这道题问完了才有，收尾以后按这次问过的所有知识点算。
        教练出题的练习：收尾以后有，已经练稳的知识点不再提。
        """
        ended = practice.status == SessionStatus.ENDED
        if practice.mode == str(ItemSource.PHOTO):
            if ended:
                asked = [
                    kp_id
                    for row in items_of(db, practice)
                    if row.source == str(ItemSource.PHOTO)
                    for kp_id in row.kp_ids
                ]
            elif item is not None and coach_turns.finished(item):
                asked = list(item.kp_ids)
            else:
                return None
            return planning.after(db, student, asked) or None
        if ended and practice.mode in (str(ItemSource.COACH), coach_turns.MODE_MIX):
            return planning.after(db, student, focus_kps(practice), again=False) or None
        return None

    def _review_progress(self, db: Session, practice: PracticeSession) -> dict:
        """这次复习做到第几道，后面还有几道。"""
        used = {item.review_id for item in items_of(db, practice) if item.status != ItemStatus.VOID}
        left = sum(
            1
            for row in mistakes.due(db, practice.student_id, subject=practice.subject)
            if row.id not in used
        )
        return {"index": len(used), "left": left}

    # ---------- 里面的事 ----------

    def _lock(self, practice_id: int) -> asyncio.Lock:
        return self._locks.setdefault(practice_id, asyncio.Lock())

    def _load(self, db: Session, practice_id: int) -> tuple[PracticeSession, SessionItem | None]:
        practice = get_session(db, practice_id)
        if practice is None:
            raise EngineError("没有这次练习")
        item = current_item(db, practice)
        if item is not None and item.status == ItemStatus.VOID:
            item = None
        return practice, item

    def _ensure_active(
        self,
        db: Session,
        practice: PracticeSession,
        item: SessionItem | None,
        *,
        need_item: bool = True,
    ) -> None:
        """动作能不能做。不能做就说一句学生看得懂的话。"""
        if practice.status == SessionStatus.ENDED:
            raise EngineError("这次练习已经结束了")
        if practice.status == SessionStatus.PAUSED:
            raise EngineError("练习暂停着，先点继续")
        if practice.status == SessionStatus.WAITING:
            raise EngineError("先看一下确认卡")
        if need_item and item is None:
            raise EngineError("现在没有题目")
        if item is not None and item.status in (ItemStatus.PREPARING, ItemStatus.GRADING):
            raise EngineError(STILL_WORKING)

    def _own_artifact(
        self, db: Session, artifact_id: int, student_id: int, kind: ArtifactKind
    ) -> Artifact:
        artifact = db.get(Artifact, artifact_id)
        if artifact is None or artifact.student_id != student_id:
            raise EngineError("这张照片不是这个学生的")
        if artifact.kind != kind:
            wrong = {
                ArtifactKind.QUESTION_PHOTO: "这张照片不是题目",
                ArtifactKind.WORK_PHOTO: "这张照片不是作答",
                ArtifactKind.PAPER_PAGE: "这张照片不是试卷的一页",
                ArtifactKind.SOURCE_PAGE: "这一页不是用来挑题的",
            }
            raise EngineError(wrong.get(kind, "照片的类型不对"))
        return artifact

    def _blank_item(
        self,
        db: Session,
        practice: PracticeSession,
        *,
        tier: int,
        source: str = str(ItemSource.PHOTO),
        kp_ids: list[str] | None = None,
        role: str = "",
    ) -> SessionItem:
        return add_item(
            db,
            practice,
            source=source,
            kp_ids=kp_ids or [],
            tier=tier,
            status=ItemStatus.PREPARING,
            role=role,
        )

    async def _apply(self, db: Session, practice: PracticeSession, turn: CoachTurn) -> None:
        """执行教练的决定。能改流程的只有这里，而且范围由代码定。"""
        if practice.mode == explore.MODE:
            # 课外探索里教练只有一个决定能改流程：聊完了。
            if turn.next_action is CoachAction.END_SESSION:
                await self._wrap_up(db, practice, "coach")
            return
        current = current_item(db, practice)
        if (
            practice.mode == MODE_DIAGNOSE
            and current is not None
            and (current.status == ItemStatus.GRADED)
        ):
            # 补漏诊断：一道题交过一次就定。教练说什么都不展开，换下一个知识点。
            await self._next(db, practice, current)
            return
        action = turn.next_action
        if action is CoachAction.TRY_VARIANT:
            current = current_item(db, practice)
            if (
                practice.mode == str(ItemSource.PHOTO)
                and current is not None
                and current.paper_item_id is None
            ):
                await self._help_variant(db, practice, current)
            else:
                await self._variant(db, practice, current)
        elif action in (CoachAction.NEXT_PROBLEM, CoachAction.CHANGE_DIFFICULTY):
            item = current_item(db, practice)
            nudged = action is CoachAction.CHANGE_DIFFICULTY
            await self._next(
                db,
                practice,
                item,
                direction=turn.target if nudged else "",
                decided_by="coach" if nudged else "code",
                reason=turn.reason if nudged else "",
            )
        elif action is CoachAction.END_SESSION:
            await self._wrap_up(db, practice, "coach")
        elif action is CoachAction.TAKE_BREAK:
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text="休息一下。想继续了，跟教练说一声。",
            )

    def _show_solution(
        self, db: Session, practice: PracticeSession, item: SessionItem, *, level: int | None = None
    ) -> None:
        """学生点了“看解答”。

        有核对过的参考解答就由代码直接给出来。验题员没能先解出来的题没有：先说明没有核对过，
        接下来由教练讲它自己的解法。
        """
        meta = {"level": level} if level is not None else None
        if item.solution_steps:
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.SOLUTION,
                text=pipelines.solution_text(item),
                meta=meta,
            )
            return
        coach_name = db.get(Student, practice.student_id).coach_name
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=UNSOLVED_NOTE.format(coach=coach_name),
            meta=meta,
        )

    async def _coach(
        self, db: Session, practice: PracticeSession, item: SessionItem | None
    ) -> CoachStep:
        """教练说一轮。课外探索里没有题目，局面是探索的说明。"""
        if practice.mode == explore.MODE:
            return await explore.reply(self.runtime, db, practice)
        return await coach_turns.turn(self.runtime, db, practice, item=item)

    def _notice_coach_fallbacks(
        self, db: Session, practice: PracticeSession, step: CoachStep
    ) -> None:
        """教练连续没回话就暂停会话，不让学生对着一个不吭声的教练。"""
        count = (self._coach_fallbacks.get(practice.id, 0) + 1) if step.used_fallback else 0
        self._coach_fallbacks[practice.id] = count
        if count < self.max_coach_fallbacks:
            return
        practice.status = SessionStatus.PAUSED
        db.commit()
        add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=PAUSED_NOTE)

    async def _next(
        self,
        db: Session,
        practice: PracticeSession,
        item: SessionItem | None,
        *,
        direction: str = "",
        decided_by: str = "code",
        reason: str = "",
    ) -> None:
        """换到下一题。

        教练给了方向就照方向动一档。没给方向时由代码定：上一题独立做对了，下一题上一个台阶；
        扶着做对的，同一档再练。都不超过这次练习的最高档：单个知识点是它在年级要求的最高档，
        组合题是这几个里要求最高的那一个。
        下一道题的档位要是变了（或者教练让它先不升），记下是谁定的、为什么。
        """
        if item is not None and item.status not in (ItemStatus.GRADED, ItemStatus.SKIPPED):
            item.status = ItemStatus.SKIPPED
            db.commit()
        if practice.mode == paper_review.MODE:
            await self._next_paper(db, practice, item)
            return
        if practice.mode == str(ItemSource.PHOTO):
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=NEXT_PHOTO_NOTE,
            )
            return
        if practice.mode == MODE_DIAGNOSE:
            await self._next_gap(db, practice)
            return
        if practice.mode == str(ItemSource.REVIEW):
            review = self._next_review(db, practice)
            if review is None:
                # 到期的都做过了：这次复习收工。
                add_turn(
                    db,
                    practice,
                    speaker=Speaker.SYSTEM,
                    kind=TurnKind.NOTE,
                    text=ALL_REVIEWED,
                )
                await self._wrap_up(db, practice, "reviews_done")
                return
            self._review_item(db, practice, review)
            await self._prepare_current(db, practice)
            return
        if practice.mode == coach_turns.MODE_MIX:
            await self._next_mix(db, practice)
            return
        if item is not None and item.role == coach_turns.WARM_ROLE:
            await self._next_warm(db, practice)
            return
        kps = focus_kps(practice)
        cap = self._tier_cap(db, practice)
        # 最近受挫了（连着没做出来、不吭声、题一出来就看解答，见 student_model.struggle）：没做出来
        # 就先退一档给道顺手的，做对了也先不升。教练说了方向的照教练的。
        stung = not direction and bool(
            student_model.struggle(
                db, student_id=practice.student_id, subject=practice.subject, kp_ids=kps
            )
        )
        if item is None:
            tier = student_model.start_tier(cap)
        elif direction:
            tier = student_model.next_tier(item.tier, direction, tier_cap=cap)
        elif _clean_win(item):
            tier = item.tier if stung else student_model.step_up(item.tier, tier_cap=cap)
            reason = reason or (STRUGGLE_STAY if stung else "")
        else:
            tier = student_model.next_tier(item.tier, "easier" if stung else "", tier_cap=cap)
            reason = reason or (STRUGGLE_EASIER if stung and tier < item.tier else "")
        fresh = self._blank_item(db, practice, source=str(ItemSource.COACH), kp_ids=kps, tier=tier)
        self._log_tier(db, practice, item, tier, decided_by=decided_by, reason=reason)
        await self._stock_ready(practice.id, tier=tier)
        context = {"item_id": fresh.id}
        await self._pipeline(
            db, practice, pipelines.PREPARE_STEPS, context, pipelines.prepare_coach_item
        )

    def _log_tier(
        self,
        db: Session,
        practice: PracticeSession,
        previous: SessionItem | None,
        tier: int,
        *,
        decided_by: str,
        reason: str,
    ) -> None:
        """练习里下一道题的档位和上一道不一样了，记一行：谁定的、为什么。

        教练说“这次先不升”（stay）档位没变，也记：那是它定的时机。
        教练写的理由里有评判学生的词或者报了数字的，不照抄，换成“没有写理由”。
        组合题是围着几个知识点出的：这次调档对这几个都算，每个知识点记一行，理由里说明是组合题。
        """
        if previous is None or previous.role == coach_turns.WARM_ROLE:
            # 热身题和今天要练的不是一个知识点，档位不连着。
            return
        moved = previous.tier != tier
        if not moved and decided_by != "coach":
            return
        text, change = safe_sentence(reason, "调难度的理由")
        if change is not None:
            text = ""
        kps = focus_kps(practice) or [""]
        where = "组合题里" if len(kps) > 1 else ""
        if not text:
            if decided_by == "coach":
                text = "教练没有写理由"
            elif moved:
                text = (
                    f"{where}独立做对了第 {previous.tier} 档的题，下一题升一档"
                    if tier > previous.tier
                    else f"{where}第 {previous.tier} 档的题没能独立做出来，下一题退到第 {tier} 档"
                )
            else:
                text = f"{where}第 {previous.tier} 档的题没能独立做出来，下一题还按第 {tier} 档"
        for kp_id in kps:
            db.add(
                TierChange(
                    student_id=practice.student_id,
                    session_id=practice.id,
                    item_id=previous.id,
                    kp_id=kp_id,
                    from_tier=previous.tier,
                    to_tier=tier,
                    reason=text,
                    decided_by=decided_by,
                )
            )
        db.commit()

    def _subject_of(self, db: Session, student: Student, chosen: str, kp_id: str = "") -> str:
        """这次练习算哪一科的：选了知识点就跟着知识点走；否则看孩子选的；都没说就是他学的第一科。"""
        if student is None:
            return chosen or "math"
        if kp_id:
            kp = kb.get_kp(db, kp_id)
            if kp is not None:
                return kp.subject
        if chosen and chosen not in subjects.known():
            raise EngineError("还没有这个学科")
        return chosen or subjects.of_student(db, student)[0]

    def _review_item(self, db: Session, practice: PracticeSession, review: Review) -> SessionItem:
        """往这次复习里加一道：这道错题的变式题，档位照原题。题目还没出，见 prepare。"""
        mistake = db.get(Mistake, review.mistake_id)
        assert mistake is not None
        item = self._blank_item(
            db,
            practice,
            source=str(ItemSource.REVIEW),
            kp_ids=list(mistake.kp_ids),
            tier=mistake.tier,
        )
        item.review_id, item.mistake_id = review.id, mistake.id
        db.commit()
        return item

    def _refuse_help(self, practice: PracticeSession, item: SessionItem | None = None) -> None:
        if practice.mode == MODE_DIAGNOSE:
            raise EngineError(NO_HINTS)
        if item is not None and item.paper_item_id is not None:
            raise EngineError(NO_HINTS_IN_REVIEW)

    def _gap_tier(self, db: Session, practice: PracticeSession, kp_id: str) -> int:
        """诊断里的题从起步档出：这个知识点在这个年级的最高档不到第 3 档，就是最高档。"""
        student = db.get(Student, practice.student_id)
        return student_model.start_tier(kb.tier_cap(db, kp_id, student.grade))

    def _diagnose_item(self, db: Session, practice: PracticeSession, kp_id: str) -> SessionItem:
        """往这次诊断里加一个知识点的题：从起步档出。题目还没出，见 prepare。"""
        item = self._blank_item(
            db,
            practice,
            tier=self._gap_tier(db, practice, kp_id),
            source=str(ItemSource.COACH),
            kp_ids=[kp_id],
        )
        db.commit()
        return item

    def _remaining_gaps(self, db: Session, practice: PracticeSession) -> list[str]:
        """这次诊断还没出过题的知识点，按轮到的次序。

        出坏了作废的那道不算出过，同一个知识点重来。
        """
        done = {
            kp_id
            for row in items_of(db, practice)
            if row.status != ItemStatus.VOID
            for kp_id in row.kp_ids
        }
        student = db.get(Student, practice.student_id)
        return [
            kp_id
            for kp_id in planning.gap_targets(db, student, subject=practice.subject)
            if kp_id not in done
        ]

    async def _next_gap(self, db: Session, practice: PracticeSession) -> None:
        """补漏诊断换下一个知识点。都出过了，这次诊断收工。"""
        left = self._remaining_gaps(db, practice)
        if not left:
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=DIAGNOSIS_DONE,
            )
            await self._wrap_up(db, practice, "diagnosis_done")
            return
        # 换下一个知识点说一声：对话记录里看得出上一道到此为止。
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=GAP_NEXT_NOTE.format(name=kb.kp_name(db, left[0])),
        )
        self._diagnose_item(db, practice, left[0])
        await self._prepare_current(db, practice)

    def _diagnosis_progress(self, db: Session, practice: PracticeSession) -> dict:
        """这次诊断做到第几个知识点，后面还有几个。"""
        items = [row for row in items_of(db, practice) if row.status != ItemStatus.VOID]
        done = {kp_id for row in items[:-1] for kp_id in row.kp_ids}
        student = db.get(Student, practice.student_id)
        after = [
            kp_id
            for kp_id in planning.gap_targets(db, student, subject=practice.subject)
            if kp_id not in done
        ]
        return {"index": len(items), "left": max(0, len(after) - 1)}

    def _next_review(self, db: Session, practice: PracticeSession) -> Review | None:
        """这次复习里下一道该做的：到期的错题里，还没在这次复习里出过题的。

        出坏了作废的那道不算出过，同一道错题重来。一次复习最多做五道，
        到期的再多也分几次做。
        """
        used = {item.review_id for item in items_of(db, practice) if item.status != ItemStatus.VOID}
        if len(used) >= mistakes.REVIEW_BATCH:
            return None
        return next(
            (
                row
                for row in mistakes.due(db, practice.student_id, subject=practice.subject)
                if row.id not in used
            ),
            None,
        )

    def _mix_group(
        self, db: Session, student: Student, subject: str, wanted: list[str]
    ) -> list[str]:
        """这次盲测测哪几个知识点：周计划上排的那一组（wanted）就用它；没排的挑一组练稳得最多的。

        排的那一组这会儿有的生疏了，照排的来：都是他练过的，测一回不碍事。排的只有一个是这一科的，
        就当没排。一组也没有就开不了。
        """
        groups = student_model.mix_groups(db, student_id=student.id, subject=subject)
        picked = next(
            (group["kp_ids"] for group in groups if set(group["kp_ids"]) == set(wanted)), None
        )
        if picked is not None:
            return picked
        known = [
            kp_id
            for kp_id in dict.fromkeys(wanted)
            if (point := kb.get_kp(db, kp_id)) is not None and point.subject == subject
        ]
        if len(known) >= student_model.MIX_LEAST:
            return known[: student_model.MIX_MOST]
        if not groups:
            raise EngineError(NO_MIX)
        return list(groups[0]["kp_ids"])

    def _mix_tier(self, db: Session, practice: PracticeSession, kp_id: str) -> int:
        """盲测里一个知识点的题从第几档出：按他练到的档位。"""
        student = db.get(Student, practice.student_id)
        return student_model.tier_for(
            db,
            student_id=practice.student_id,
            kp_id=kp_id,
            tier_cap=kb.tier_cap(db, kp_id, student.grade),
        )

    def _mix_item(self, db: Session, practice: PracticeSession, kp_id: str) -> SessionItem:
        """往这次盲测里加一道：考一个知识点，题卡上不写是哪个。题目还没出，见 prepare。"""
        return self._blank_item(
            db,
            practice,
            source=str(ItemSource.COACH),
            kp_ids=[kp_id],
            tier=self._mix_tier(db, practice, kp_id),
        )

    def _mix_left(self, db: Session, practice: PracticeSession) -> list[str]:
        """这次盲测还没出过题的知识点，按排定的次序。出坏了作废的那道不算出过。"""
        done = {
            row.kp_ids[0]
            for row in items_of(db, practice)
            if row.status != ItemStatus.VOID and row.kp_ids
        }
        return [kp_id for kp_id in practice.kp_ids if kp_id not in done]

    def _mix_progress(self, db: Session, practice: PracticeSession) -> dict:
        """这次盲测做到第几道，一共几道。"""
        total = len(practice.kp_ids)
        return {"index": total - len(self._mix_left(db, practice)), "total": total}

    async def _next_mix(self, db: Session, practice: PracticeSession) -> None:
        """盲测换下一道：下一个知识点，档位按他在那个知识点上的记录来。每个都出过了，收工。"""
        left = self._mix_left(db, practice)
        if not left:
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=MIX_DONE_NOTE,
            )
            await self._wrap_up(db, practice, "mix_done")
            return
        add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=MIX_NEXT_NOTE)
        self._mix_item(db, practice, left[0])
        await self._prepare_current(db, practice)

    def _main_tier(self, db: Session, practice: PracticeSession) -> int:
        """今天要练的那个知识点从第几档出（退过档的按退过的算，见 student_model.cool_down）。"""
        student = db.get(Student, practice.student_id)
        kp_id = practice.focus_kp_id
        return student_model.tier_for(
            db,
            student_id=practice.student_id,
            kp_id=kp_id,
            tier_cap=kb.tier_cap(db, kp_id, student.grade),
        )

    def _warm_items(
        self,
        db: Session,
        practice: PracticeSession,
        stale: list[tuple[str, object]],
        main_tier: int,
    ) -> list[SessionItem]:
        """开头先出的热身题：生疏了的先修各一道，档位不高于今天要练的。"""
        made = []
        for _, row in stale:
            made.append(
                self._blank_item(
                    db,
                    practice,
                    source=str(ItemSource.COACH),
                    kp_ids=[row.kp_id],
                    tier=max(1, min(row.tier, main_tier)),
                    role=coach_turns.WARM_ROLE,
                )
            )
        return made

    def _warm_left(self, db: Session, practice: PracticeSession) -> list[tuple[str, object]]:
        """还要热身、可还没做过的先修知识点，按排定的次序。做完的（批改过、跳过的）不算。"""
        done = {
            row.kp_ids[0]
            for row in items_of(db, practice)
            if row.role == coach_turns.WARM_ROLE
            and row.status in (ItemStatus.GRADED, ItemStatus.SKIPPED)
            and row.kp_ids
        }
        if not practice.focus_kp_id:
            return []
        stale = student_model.stale_prerequisites(
            db, student_id=practice.student_id, kp_id=practice.focus_kp_id
        )
        return [(name, row) for name, row in stale if row.kp_id not in done]

    async def _next_warm(self, db: Session, practice: PracticeSession) -> None:
        """热身题做完：还有要热身的接着热身；都热过了，出今天要练的那道（档位按他的记录来，
        热身题做得怎么样不算在它头上）。"""
        left = self._warm_left(db, practice)
        if left:
            tier = self._main_tier(db, practice)
            _, row = left[0]
            self._blank_item(
                db,
                practice,
                source=str(ItemSource.COACH),
                kp_ids=[row.kp_id],
                tier=max(1, min(row.tier, tier)),
                role=coach_turns.WARM_ROLE,
            )
            await self._prepare_current(db, practice)
            return
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=WARM_NEXT_NOTE.format(name=kb.kp_name(db, practice.focus_kp_id)),
        )
        tier = self._main_tier(db, practice)
        fresh = self._blank_item(
            db,
            practice,
            source=str(ItemSource.COACH),
            kp_ids=[practice.focus_kp_id],
            tier=tier,
        )
        await self._stock_ready(practice.id, tier=tier)
        await self._pipeline(
            db,
            practice,
            pipelines.PREPARE_STEPS,
            {"item_id": fresh.id},
            pipelines.prepare_coach_item,
        )

    def _tier_cap(self, db: Session, practice: PracticeSession) -> int:
        """这次练习最高练到第几档。单个知识点是它在这个年级要求的最高档，知识库里没写的按学科包的最高档；
        组合题是这几个里要求最高的那一个。"""
        student = db.get(Student, practice.student_id)
        kps = focus_kps(practice)
        if len(kps) > 1:
            return combos.ceiling(db, student, kps, practice.subject)
        cap = kb.tier_cap(db, kps[0], student.grade) if kps else None
        return cap or load_subject_pack(practice.subject).top_tier

    async def _wrap_up(self, db: Session, practice: PracticeSession, reason: str) -> None:
        self._stop_stock(practice.id)
        if practice.mode == explore.MODE:
            await self._pipeline(
                db, practice, explore.WRAP_UP_STEPS, {"reason": reason}, explore.wrap_up
            )
            return
        for confirmation in pending_confirmations(db, practice):
            resolve_confirmation(
                db, confirmation, status=ConfirmationStatus.REJECTED, resolution={}
            )
        await self._pipeline(
            db, practice, pipelines.WRAP_UP_STEPS, {"reason": reason}, pipelines.wrap_up
        )

    async def _pipeline(
        self,
        db: Session,
        practice: PracticeSession,
        steps: tuple[str, ...],
        context: dict,
        body: pipelines.Body,
    ) -> None:
        run = start_run(db, kind=body.__name__, steps=steps, practice=practice, context=context)
        await self._drive(db, practice, run, body)

    async def _drive(
        self,
        db: Session,
        practice: PracticeSession,
        run: PipelineRun,
        body: pipelines.Body,
    ) -> None:
        """跑一条流水线。中途出错就记下来，把会话放回一个学生能继续的状态。

        流水线里教练说的话交还到这里：执行它的决定、数它有没有掉线，都只在引擎里做。
        """
        step = None
        try:
            step = await body(self.runtime, db, practice, run)
        except Exception as error:
            log.exception("流水线 %s 在会话 %s 出错", run.kind, practice.id)
            run.status = RunStatus.FAILED
            fail_run(db, run, f"{type(error).__name__}: {error}")
            self._recover(db, practice)
            return
        if run.status == RunStatus.RUNNING:
            set_run_status(db, run, RunStatus.DONE)
            self._start_drawing(db, run)
        if step is not None:
            self._notice_coach_fallbacks(db, practice, step)
            await self._apply(db, practice, step.turn)
        self._restock(db, practice)

    def _start_drawing(self, db: Session, run: PipelineRun) -> None:
        """解题辅导的题刚解出来，验题员说要配图：放到后台去画（见 pipelines.draw_own_question）。

        只在流水线跑完的时候看一眼。画图不占着会话，教练照常先开口，孩子照常能说话。
        """
        if run.kind != "read_own_question" or not run.context.get("item_id"):
            return
        item = db.get(SessionItem, run.context["item_id"])
        if item is None or (item.figures or {}).get("status") != "wanted":
            return
        item.figures = {**item.figures, "status": "drawing"}
        db.commit()
        self.launch(pipelines.draw_own_question(self.runtime, run.session_id, item.id))

    def _recover(self, db: Session, practice: PracticeSession) -> None:
        put_back(db, practice)
        db.commit()
        say_try_again(db, practice)

    def _busy(self, db: Session, practice: PracticeSession) -> bool:
        """有流水线在跑就是在忙：学生在等，界面这时不收动作。"""
        running = db.scalar(
            select(func.count())
            .select_from(PipelineRun)
            .where(PipelineRun.session_id == practice.id, PipelineRun.status == RunStatus.RUNNING)
        )
        return bool(running)

    def _runs(self, db: Session, target_id: int, *, paper: bool = False) -> list[dict]:
        """最近的几条流水线。会话的按会话编号取，卷子的按卷子编号取。"""
        runs = db.scalars(
            select(PipelineRun)
            .where(
                PipelineRun.paper_id == target_id if paper else PipelineRun.session_id == target_id
            )
            .order_by(PipelineRun.id.desc())
            .limit(8)
        ).all()
        views = []
        for run in reversed(runs):
            steps = db.scalars(
                select(PipelineStep).where(PipelineStep.run_id == run.id).order_by(PipelineStep.seq)
            ).all()
            views.append(
                {
                    "id": run.id,
                    "kind": run.kind,
                    "status": run.status,
                    "error": run.error,
                    "steps": [{"name": step.name, "status": step.status} for step in steps],
                }
            )
        return views

    def _elapsed(self, practice: PracticeSession) -> int:
        """到现在练了多久（秒）：只算孩子在练的那几段（见 harness/active.py）。不设时长上限。"""
        return active_time.elapsed(practice)


def put_back(db: Session, practice: PracticeSession) -> bool:
    """一条流水线没跑完：把会话放回学生能接着练的状态。没动就返回 False。

    出到一半的题作废，学生点"换一题"重来；批到一半的题退回可以再交。
    """
    changed = False
    if practice.status == SessionStatus.WAITING:
        practice.status = SessionStatus.ACTIVE
        practice.waiting_for = ""
        changed = True
    item = current_item(db, practice)
    if item is not None and item.status in (
        ItemStatus.PREPARING,
        ItemStatus.CONFIRMING,
        ItemStatus.GRADING,
    ):
        item.status = ItemStatus.READY if item.status == ItemStatus.GRADING else ItemStatus.VOID
        changed = True
    return changed


def say_try_again(db: Session, practice: PracticeSession) -> None:
    add_turn(
        db,
        practice,
        speaker=Speaker.SYSTEM,
        kind=TurnKind.NOTE,
        text="刚才出了点问题，不是你的错。我们再试一次。",
    )


def recover_interrupted(session_factory) -> list[int]:
    """应用启动时调用一次，返回被放回去的会话编号。

    上次关掉时还在跑的流水线和模型调用记成中断；那些会话放回能接着练的状态。
    不然学生回来看到的是永远转圈，每个动作都回"还在准备"。
    等确认卡的会话没在跑，照旧等着。
    """
    with session_factory() as db:
        for run in db.scalars(
            select(PipelineRun).where(PipelineRun.status == RunStatus.RUNNING)
        ).all():
            fail_run(db, run, INTERRUPTED)
        db.execute(
            update(DecisionRow)
            .where(DecisionRow.status == invoke.RUNNING)
            .values(status=invoke.FAILED, error=INTERRUPTED)
        )
        waiting = set(
            db.scalars(
                select(PipelineRun.session_id).where(PipelineRun.status == RunStatus.WAITING)
            ).all()
        )
        touched = []
        for practice in db.scalars(
            select(PracticeSession).where(PracticeSession.status != SessionStatus.ENDED)
        ).all():
            if practice.status == SessionStatus.WAITING or practice.id in waiting:
                continue
            if put_back(db, practice):
                touched.append(practice)
        db.commit()
        for practice in touched:
            say_try_again(db, practice)
        return [practice.id for practice in touched]


def _stage_of(db: Session, run: PipelineRun | None) -> str:
    """这条流水线停在哪一步：第一个没做完的步骤。"""
    if run is None:
        return ""
    steps = db.scalars(
        select(PipelineStep).where(PipelineStep.run_id == run.id).order_by(PipelineStep.seq)
    ).all()
    return next(
        (step.name for step in steps if step.status in ("pending", "running", "waiting")), ""
    )


def _needs_parent(row: dict) -> tuple[str, str]:
    """列表里的一份卷子要不要家长动手，动什么手。不用就是 ("", "")。"""
    if row["status"] == PaperStatus.CONFIRMING:
        return "confirming", "等你核对"
    if row["report_pending"]:
        return "report_pending", "入库了，报告没写完"
    if row["stalled"]:
        return "stalled", "录到一半断了，接着录"
    return "", ""


def intake_state(db: Session, paper, run: PipelineRun | None) -> dict:
    """录入停下来了没有。停了：是读不出来（只能重读），还是能从停下的一步接着来。

    入了库的卷子也有一种能接着来：流水线停在写报告那一步（关了应用，或者出了错），把报告补上。
    别的一律当它是入库了的。
    """
    failed = run is not None and run.status == RunStatus.FAILED
    unreadable = failed and run.error == papers.READ_FAILED
    stage = _stage_of(db, run)
    resumable = failed and not unreadable
    if failed:
        if unreadable:
            error = READ_FAILED
        else:
            error = REPORT_PENDING if paper.status == PaperStatus.READY else INTAKE_FAILED
    else:
        error = paper.note if paper.status == PaperStatus.FAILED else ""
    return {
        "stage": stage,
        "error": error,
        "can_reread": unreadable,
        "can_resume": resumable,
    }


def _was_edited(draft: list[dict], submitted: list | None) -> bool:
    """家长改过稿子没有：少了题、多了题，或者稿子上有的字段被改了。"""
    submitted = [entry for entry in (submitted or []) if isinstance(entry, dict)]
    if len(submitted) != len(draft):
        return True
    for item, entry in zip(draft, submitted, strict=True):
        if any(entry.get(name) != value for name, value in item.items()):
            return True
    return False


def _clean_win(item: SessionItem) -> bool:
    """这道题是不是独立做对的：一次做对，没要提示，没看解答。"""
    return bool(item.grading) and item.grading["score"] >= student_model.CLEAN_WIN


def _turn_view(turn) -> dict:
    meta = dict(turn.meta or {})
    meta.pop("grading", None)  # 批改的原文只给教练；界面用结果卡里拼好的
    return {
        "seq": turn.seq,
        "speaker": turn.speaker,
        "kind": turn.kind,
        "text": turn.text,
        "meta": meta or None,
        "item_id": turn.item_id,
    }


# 标签上是纯文字，不排公式：题干里常写的几个换成看得懂的符号，其余的去掉美元号、花括号。
_SYMBOLS = (
    ("\\triangle", "△"),
    ("\\angle", "∠"),
    ("\\perp", "⊥"),
    ("\\parallel", "∥"),
    ("\\cong", "≌"),
    ("\\sim", "∽"),
    ("\\times", "×"),
    ("\\div", "÷"),
    ("\\cdot", "·"),
    ("\\le", "≤"),
    ("\\ge", "≥"),
    ("\\neq", "≠"),
    ("\\pi", "π"),
    ("\\alpha", "α"),
    ("\\beta", "β"),
    ("\\theta", "θ"),
    ("\\sqrt", "√"),
    ("^\\circ", "°"),
    ("\\left", ""),
    ("\\right", ""),
)


_FRAC = re.compile(r"\\frac\{([^{}]*)\}\{([^{}]*)\}")
_COMMAND = re.compile(r"\\[a-zA-Z]+")
_AFTER_SYMBOL = re.compile(r"([△∠⊥∥≌∽])\s+")


def _plain(text: str) -> str:
    text = _FRAC.sub(lambda found: f"{found[1]}/{found[2]}", text)
    for code, symbol in _SYMBOLS:
        text = text.replace(code, symbol)
    text = text.replace("$", "").replace("{", "").replace("}", "")
    text = _COMMAND.sub("", text)  # 没换掉的命令整个去掉
    return " ".join(_AFTER_SYMBOL.sub(r"\1", text).split())


def _tab_view(
    db: Session, practice: PracticeSession, runs: list[dict], at_work: list[dict]
) -> dict:
    """解题辅导的一个标签上要看的：这道题叫什么、走到哪了、谁在等谁。

    stage：reading 读题、裁题；confirming 等孩子确认读得对不对；solving 解题员在想；
    greeting 教练在说第一句话；ready 可以讲了；grading 批改中；done 这道题讲完了；ended 收掉了。

    谁在想看 at_work（此刻谁在为这道题调模型，见 invoke.at_work）：流水线的步骤要到做完才改状态，
    光看它，解题员想着的这几分钟里标签会一直写着“读题中”。
    """
    item = current_item(db, practice)
    turns = list_turns(db, practice)
    run = runs[-1] if runs else {}
    steps = {step["name"]: step["status"] for step in run.get("steps", [])}
    working = {entry["task"] for entry in at_work}
    stage = "ready"
    if practice.status == SessionStatus.ENDED:
        stage = "ended"
    elif (
        practice.waiting_for == str(ConfirmationKind.QUESTION_READ)
        or item is not None
        and item.status == ItemStatus.CONFIRMING
    ):
        stage = "confirming"
    elif "solver" in working or steps.get("solve") == "running":
        stage = "solving"
    elif "grader" in working or (item is not None and item.status == ItemStatus.GRADING):
        stage = "grading"
    elif item is None or item.status in (ItemStatus.VOID, ItemStatus.PREPARING):
        # 读题、裁题、标注；读坏了等着重录的也是它。
        stage = "reading"
    elif run.get("status") == "running" and steps.get("solve") in ("done", "skipped"):
        stage = "greeting"
    elif item.status in (ItemStatus.GRADED, ItemStatus.SKIPPED):
        stage = "done"
    held = (item.figures or {}) if item is not None else {}
    figure = None
    if held.get("status") == "drawing" or working & {"draftsman", "figure_check"}:
        figure = "drawing"
    elif held.get("status") == "wanted":
        figure = "wanted"
    number = ""
    for row in artifacts_of_item(db, item.id) if item is not None else []:
        if row.kind == ArtifactKind.SOURCE_PAGE:
            # 录入员读出来的题号常带着句点（“27.”）：标签上只写数字。
            number = str((row.transcription or {}).get("number") or "")
            number = number.strip().rstrip(".。．、 ")
    head = _plain(item.stem if item is not None else "")
    # 整页里挑出来的题叫“第几题”；别的（拍的、打字的）拿题干开头当名字。
    title = f"第{number}题" if number and len(number) <= 6 else (head[:24] or "新的一道题")
    said = [turn for turn in turns if turn.speaker != Speaker.SYSTEM]
    return {
        "id": practice.id,
        "subject": practice.subject,
        "title": title,
        "stage": stage,
        "figure": figure,
        # 最后一句是教练说的（应用自己的提示不算）：在等孩子回话。
        "awaiting": bool(said) and said[-1].speaker == Speaker.COACH,
        "started_at": iso_z(practice.created_at),
    }


def _item_view(
    item: SessionItem, pack, db: Session, practice: PracticeSession | None = None
) -> dict:
    """题目卡。没点"看解答"就不带参考解答和最终答案，最后一步的批语也不给。

    盲测里没交之前：这道考的是哪个知识点也不给。
    """
    blind = (
        practice is not None
        and practice.mode == coach_turns.MODE_MIX
        and practice.status != SessionStatus.ENDED
        and item.attempts == 0
    )
    grading = None
    if item.grading:
        result = GradingResult(**item.grading["result"])
        last = max((step.index for step in result.steps), default=0)
        steps = []
        for step in result.steps:
            hidden = (
                not item.viewed_solution
                and not result.final_correct
                and not step.is_correct
                and step.index == last
            )
            steps.append(
                {
                    "index": step.index,
                    "text": step.student_text,
                    "correct": step.is_correct,
                    "issue": "这一步还没到答案，再算一算。" if hidden else step.issue,
                }
            )
        grading = {
            "final_correct": result.final_correct,
            "first_error_step": result.first_error_step,
            "error_type": result.error_type,
            "error_name": pack.error_type_name(result.error_type),
            "steps": steps,
        }
    # 界面要把原图摆在转写旁边：学生对着看，才知道读得对不对。
    work_photo = None
    if item.grading:
        found = db.get(Artifact, item.grading.get("artifact_id", 0))
        if found is not None and found.kind == ArtifactKind.WORK_PHOTO:
            work_photo = found.id
    rows = artifacts_of_item(db, item.id)
    question_photo = next((row.id for row in rows if row.kind == ArtifactKind.QUESTION_PHOTO), None)
    stem, steps = _with_item_figures(item)
    return {
        "id": item.id,
        "position": item.position,
        "status": item.status,
        "source": item.source,
        "tier": item.tier,
        # 盲测里没交之前不说考哪个；交了才说。热身题标出来，页面上好说这不是今天的主菜。
        "kp_ids": [] if blind else list(item.kp_ids),
        "kp_names": [] if blind else [kb.kp_name(db, kp_id) for kp_id in item.kp_ids],
        "blind": blind,
        "warm": item.role == coach_turns.WARM_ROLE,
        "stem": stem,
        "figure_note": item.figure_note,
        "attempts": item.attempts,
        "max_hint_level": item.max_hint_level,
        # 这道题配的图：解答图跟着提示一级一级画；解题辅导的图还在后台画的时候也带着，页面上说一声。
        "figure": _figure_view(item, db),
        "viewed_solution": item.viewed_solution,
        "solution_steps": steps,
        "final_answer": item.final_answer if item.viewed_solution else "",
        # 有没有核对过的参考解答。没有的话，“看解答”看到的是教练自己的讲法。
        "solution_ready": bool(item.solution_steps),
        "grading": grading,
        "question_photo_id": question_photo,
        "work_photo_id": work_photo,
        # 这道题是从一页上挑出来的，不是单独拍的：读错了是回去重新挑，不是重新拍。
        "from_page": any(row.kind == ArtifactKind.SOURCE_PAGE for row in rows),
        # "读错了？"只对拍照交的题有意义：打字交的就是孩子自己打的。
        "can_reopen_reading": item.status == ItemStatus.GRADED and work_photo is not None,
        # 解题辅导：这道题问完了没有；问完了能不能马上再练一道类似的（错题本里有它、复习还没用过）。
        "finished": coach_turns.finished(item),
        "variant_allowed": item.source == str(ItemSource.PHOTO)
        and mistakes.open_review(db, item) is not None,
        # 他是自己独立做出来的（没要提示、没看解答）。解题辅导里这样的题不进错题本。
        "solved_alone": bool(
            item.grading and item.grading.get("score", 0) >= student_model.CLEAN_WIN
        ),
        # 这是一道复习题时：哪道错题、第几次复习、这次算不算过关（批改之后才有）。
        "review": _review_view(item, db),
        # 这是卷子上的一道题时（讲评）：他在卷面上怎么写的、老师怎么批的。
        "paper": _paper_view(item, db, pack),
    }


def _with_item_figures(item: SessionItem) -> tuple[str, list[str]]:
    """题目文字，和点过“看解答”才给的参考解答。

    解题辅导的题配的图不进这两段文字：都摆在对话框里，贴着讲到它的那句话（题目图跟在教练第一句话
    后面，提示的图跟在提示后面，解答的图在参考解答那一句里，见 _turns_view）。
    题库的题，记号是存进文字的（见 drawing.hang）。
    """
    steps = list(item.solution_steps) if item.viewed_solution else []
    return item.stem, steps


def _turns_view(turns, item: SessionItem | None, db: Session) -> list[dict]:
    """对话记录发到页面上的样子。手上这道题的解答图分几步加线的，再补两样（图是后台画的，
    存下的话里带不上）：他要提示的那几句，带上那一级提示画到了第几步，页面好把图贴在提示后面；
    参考解答那一句，每一步后面带上那一步的图。只改发给页面的这一份，教练看到的还是原样。"""
    views = [_turn_view(turn) for turn in turns]
    if item is None:
        return views
    held = drawing.of_item(db, item)
    if held is None or not held.steps:
        return views
    for view, turn in zip(views, turns, strict=True):
        if turn.item_id != item.id:
            continue
        if turn.kind == TurnKind.NOTE and (view["meta"] or {}).get("level"):
            shown = drawing.shown_steps(view["meta"]["level"], len(held.steps))
            if shown:
                view["meta"] = {**view["meta"], "figure": shown}
        elif turn.kind == TurnKind.SOLUTION:
            view["text"] = _solution_with_figures(item, held)
    return views


def _solution_with_figures(item: SessionItem, held: drawing.Held) -> str:
    """参考解答，每一步后面摆上那一步的图（页面上认这种记号，见 figures/markers.py）。

    画图员写了每一步的图对应解答的第几步，就一步一张、紧跟在那一步后面；没写的（以前画的）
    只在最后摆一张完整的。题库的题，文字里原本存的记号先去掉，免得重样。
    """

    def tag(name: str) -> str:
        if item.question_id:
            return marker(item.question_id, name)
        return item_marker(item.id, name)

    lines = []
    placed = False
    for number, step in enumerate(item.solution_steps, 1):
        lines.append(f"{number}. {strip(step)}")
        for at, answer in enumerate(held.ats, 1):
            if answer == number:
                lines.append(tag(f"solution-{at}"))
                placed = True
    if not placed:
        lines.append(tag("solution"))
    return pipelines.solution_text(item, lines)


def _figure_view(item: SessionItem, db: Session) -> dict | None:
    """这道题配的图。steps 是解答图分几步加线，shown 是照他点到的提示等级画到了第几步。

    where 说图存在哪：question 是题库那道题（练习、练习卷、错题复习），item 是题目卡（解题辅导）。
    解题辅导的图还在后台画（drawing）的时候也回一项，页面上好说一声“图正在画”；画失败了、
    不要图的回 None。提示的图（shown 大于 0）、解题辅导的题目图，页面都摆在对话框里。
    """
    if not item.question_id:
        state = (item.figures or {}).get("status")
        if state in ("wanted", "drawing"):
            return {
                "where": "item",
                "question_id": None,
                "item_id": item.id,
                "state": state,
                "need": (item.figures or {}).get("need", ""),
                "steps": 0,
                "shown": 0,
                "notes": [],
            }
    held = drawing.of_item(db, item)
    if held is None:
        return None
    return {
        "where": "question" if item.question_id else "item",
        "question_id": item.question_id,
        "item_id": item.id,
        "state": "ready",
        "need": held.need,
        "steps": len(held.steps),
        "shown": drawing.shown_steps(item.max_hint_level, len(held.steps)),
        # 解答图每一步做了什么（画图员写的一句话），页面把它写在图的旁边。
        "notes": list(held.steps),
    }


def _paper_view(item: SessionItem, db: Session, pack) -> dict | None:
    if item.paper_item_id is None:
        return None
    paper_item = db.get(PaperItem, item.paper_item_id)
    if paper_item is None:
        return None
    mistake = mistakes.of_paper_item(db, paper_item.id)
    return {
        "paper_item_id": paper_item.id,
        "number": paper_item.number,
        "page": paper_item.page,
        "mark": paper_item.mark,
        "mark_word": papers.MARK_WORDS.get(paper_item.mark, paper_item.mark),
        "student_answer": paper_item.student_answer,
        "crop_url": f"/api/files/{paper_item.answer_artifact_id}"
        if paper_item.answer_artifact_id
        else "",
        "teacher_comment": paper_item.teacher_comment,
        "score_full": paper_item.score_full,
        "score_got": paper_item.score_got,
        "error_name": pack.error_type_name(paper_item.error_type) if paper_item.error_type else "",
        "first_error_step": paper_item.first_error_step,
        # 讲完了能马上做一道变式题：这道错题得还有排着的复习。
        "variant_allowed": mistake is not None and mistakes.pending_review(db, mistake) is not None,
    }


def _review_view(item: SessionItem, db: Session) -> dict | None:
    if item.review_id is None:
        return None
    review = db.get(Review, item.review_id)
    mistake = db.get(Mistake, item.mistake_id) if item.mistake_id else None
    if review is None or mistake is None:
        return None
    return {
        "mistake_id": mistake.id,
        "origin": mistake.origin,
        "cycle": review.cycle,
        "sequence": review.sequence,
        "passed": mistakes.review_verdict(item)[0] if item.grading else None,
    }


def _confirmation_view(confirmation: Confirmation) -> dict:
    return {
        "id": confirmation.id,
        "kind": confirmation.kind,
        "payload": confirmation.payload or {},
        "created_at": iso_z(confirmation.created_at),
    }
