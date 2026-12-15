# 作者: Niles Yang，商用必究
"""流水线：出题、读题、批改、收尾。

每一步做完就把产出落库。需要人来确认时停下来，把会话标成"等待"；
确认之后从停下的那一步接着跑，做完的步骤不重做。
模型给的东西一律先过关卡（guards）才生效，拿不到就用那里的兜底。
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Container
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.roles import (
    VARIANT_RESTRUCTURE_ID,
    answer_check_request,
    draft_request,
    grading_request,
    question_reading_request,
    review_request,
    solving_request,
    summary_request,
    tagging_request,
    text_grading_request,
    verification_request,
    work_reading_request,
)
from app.agents.schemas import (
    CoachAction,
    CoachTurn,
    DraftQuestion,
    GradingResult,
    SessionSummary,
    TranscribedQuestion,
    TranscribedWork,
    Verification,
)
from app.db.models import (
    Artifact,
    ArtifactKind,
    ConfirmationKind,
    ItemSource,
    ItemStatus,
    Mistake,
    PaperItem,
    PipelineRun,
    PracticeSession,
    Question,
    Review,
    ReviewStatus,
    RunStatus,
    SessionItem,
    SessionStatus,
    Speaker,
    StepStatus,
    Student,
    TurnKind,
)
from app.figures import Figure
from app.figures.markers import strip as strip_markers
from app.grades import grade_label
from app.harness import active as active_time
from app.harness import (
    bank,
    coach,
    combos,
    drawing,
    memory,
    mistakes,
    paper_review,
    planning,
    qtypes,
    reports,
    student_model,
)
from app.harness import subjects as subject_book
from app.harness.coach import CoachInput, CoachStep
from app.harness.guards import (
    SETTER_GAVE_UP,
    check_answer_judge,
    check_grading,
    check_new_question,
    check_summary,
    check_tagging,
    grading_fallback,
    is_proof,
    question_reading_fallback,
    summary_fallback,
    tagging_fallback,
    unused_kps,
    verification_fallback,
    work_reading_fallback,
)
from app.harness.invoke import Change, Outcome, Runtime, invoke
from app.harness.papers import MARK_WORDS
from app.harness.store import (
    add_turn,
    artifacts_of_item,
    finish_step,
    focus_kps,
    get_item,
    get_session,
    items_of,
    list_turns,
    open_confirmation,
    set_run_status,
    step_outputs,
)
from app.harness.text import answer_parts, readings_agree
from app.kb import store as kb
from app.llm.images import ContentPart, load_image_part
from app.llm.types import LLMError
from app.llm.usage import utcnow
from app.packs import SubjectPack, load_subject_pack, methods_of

PREPARE_STEPS = ("question", "greet")
REVIEW_STEPS = ("question", "greet")
READ_STEPS = ("read", "tag", "confirm", "solve", "greet")
GRADE_STEPS = ("read", "grade", "confirm", "regrade", "apply", "coach")
# 补漏诊断里教练不出声：这是在测孩子自己会不会，教练一开口，哪怕只是指个方向，也是提示。
# 出完题就完了；交过之后记下结果，直接换下一个知识点。
DIAGNOSE_STEPS = ("question",)
DIAGNOSE_GRADE_STEPS = ("read", "grade", "confirm", "regrade", "apply")
WRAP_UP_STEPS = ("transcript", "summary", "memory", "settle", "finish")

# 流水线跑完把这一趟里教练说的话交还给引擎：执行决定的是引擎。
Body = Callable[[Runtime, Session, PracticeSession, PipelineRun], Awaitable[CoachStep | None]]

ASK_READ = "我读出来是这样，你看一眼对不对？不对就改一下。"
ASK_TYPE = "这张图我没读清楚，你把内容打一遍好吗？"
REJECTED = "好，重新拍一张，或者把过程打出来。"
# 孩子带来的题，验题员没能先解出来：不拦着，接着辅导，但要说清楚答案没有核对过。
UNSOLVED = "这道题{coach}没能先解出来（{why}）。没关系，一起慢慢想。"
# 孩子说题读错了、不往下做时的话。
REJECT_PHOTO = "好，换一张照片，或者把题目打出来。"
REJECT_PAGE = "好，回解题辅导重新挑一道，或者把题目打出来。"
# 没有核对过的参考解答时，给批改员的话。
NO_REFERENCE = "（这道题没有核对过的参考解答。请你先自己独立解出来，再逐步核对学生的作答。）"
# 错题复习：每道题是以前做错的一道题的变式题，做出来了才算过关。
REVIEW_VARIANT_NOTE = (
    "错题复习：这道题是你在「{origin}」做错的题的变式题，换了个样子再做一遍。先自己做。"
)
REVIEW_AGAIN_NOTE = "错题复习：这道题你在「{origin}」做错过，这次原题再做一遍。先自己做。"
REVIEW_PASSED_NOTE = "这次复习算过关，下一次 {gap} 天后。"
REVIEW_MASTERED_NOTE = "这次复习算过关。该做的几次都过了，这道错题收进“已掌握”。"
REVIEW_FAILED_NOTE = "这次复习还不算过关（{why}），明天换个样子再来一遍。"
# 解题辅导里讲完一道题，趁热做的一道类似的题：它就是这道错题排着的第一次复习，挪到现在做。
HELP_VARIANT_NOTE = "换一道类似的题，趁热自己做一遍：刚讲过的，先别翻回去看。"
HELP_AGAIN_NOTE = "类似的题这会儿没出出来，先把刚才这道原题自己再做一遍。"
HELP_VARIANT_PASSED_NOTE = "这道类似的题你自己做出来了。这道错题过几天换个样子再练。"
HELP_VARIANT_FAILED_NOTE = "这道类似的题还没做出来，明天换个样子再来一遍。"
# 组合题被打回：验题员独立做了一遍，有个知识点不知道也做得出来。带给出题员重出的话。
MISSING = (
    "验题员独立做了一遍：不懂{names}这道题也做得出来，所以它不算组合题。"
    "请换一道：每个知识点都要承担不可少的一步，前后咬住（比如后一步要用到前一步的结果），"
    "把其中任何一个当作不会就做不出来。"
)
# 题目让学生“如图”找条件，可应用里没有图。真实模型试出来的：十几道几何题里有一道这样写。
_FIGURE_WORDS = re.compile(r"如图|见图|下图|图中|图所示")
NO_FIGURE = (
    "题目写着“{word}”，可这道题没有配上图：要么在 figure 里说要配图"
    "（几何图、函数图象、电路、受力、光路这类应用画得出来的图），"
    "要么不写“{word}”，把图里的条件和位置关系写进题目文字"
)
# 做对了较难的一题，教练急着换题被留住（见 guards 的 reflect_hold）：摆一句提示，去留由他。
REFLECT_NOTE = "（回顾一下再走：刚才是哪个条件让你想到这样做的？说一句，或者点“换一题”。）"
# 盲测里交了以后说的一声：这道考的是什么（见 sessions.Engine.begin 的 mix）。
MIX_REVEAL_NOTE = "（这道考的是：{names}）"
# 出题员说要配图，画图员两稿都没画成。
UNDRAWN = (
    "这道题要配图，可画图员画不出来（{why}）。换成不用看图的写法："
    "把图里的条件和位置关系写进题目文字，figure 填 none"
)


# ---------- 小工具 ----------


def question_type(stem: str, *, plain: str) -> str:
    """出题员出的这道题算什么题型。证明题只可能是理科的解答题；别的学科照学科包说的算。"""
    return "证明题" if plain == "解答题" and is_proof(stem) else plain


def _save(db: Session, run: PipelineRun, name: str, output: dict) -> dict:
    finish_step(db, run, name, output)
    return output


def _skip(db: Session, run: PipelineRun, name: str) -> dict:
    finish_step(db, run, name, {"skipped": True}, status=StepStatus.SKIPPED)
    return {"skipped": True}


def _image(runtime: Runtime, artifact: Artifact) -> ContentPart:
    return load_image_part(Path(runtime.data_dir) / artifact.path)


def _wait(
    db: Session,
    practice: PracticeSession,
    run: PipelineRun,
    *,
    kind: ConfirmationKind,
    payload: dict,
    item: SessionItem,
    note: str,
) -> None:
    """停下来等人确认：开一张确认卡，会话和流水线都标成等待。"""
    open_confirmation(
        db, practice=practice, kind=kind, payload=payload, item_id=item.id, run_id=run.id
    )
    finish_step(db, run, "confirm", {"waiting": str(kind)}, status=StepStatus.WAITING)
    set_run_status(db, run, RunStatus.WAITING)
    practice.status = SessionStatus.WAITING
    practice.waiting_for = str(kind)
    db.commit()
    add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=note)


def _reference(item: SessionItem) -> str:
    if not item.solution_steps:
        return NO_REFERENCE
    steps = "\n".join(f"{number}. {step}" for number, step in enumerate(item.solution_steps, 1))
    return f"{steps}\n最终答案：{item.final_answer}" if item.final_answer else steps


def solution_text(item: SessionItem, lines: list[str] | None = None) -> str:
    """给学生看的参考解答：先说关键思路，再是步骤。

    lines 不给，就是“1. …”“2. …”一步步排下来；给了就用给的那几行（每一步后面带了取图的记号，
    见 sessions._solution_with_figures）。
    """
    if lines is None:
        lines = [f"{number}. {step}" for number, step in enumerate(item.solution_steps, 1)]
    text = "\n".join(lines)
    text = f"{text}\n\n最终答案：{item.final_answer}" if item.final_answer else text
    return f"关键思路：{item.key_idea}\n\n{text}" if item.key_idea else text


def _first_reason(why: str, limit: int = 60) -> str:
    """验题员写的几条原因里，留第一条给孩子看，太长的截短。"""
    first = why.split("；")[0].strip() or "题目有歧义，或者条件不全"
    return first if len(first) <= limit else first[: limit - 1] + "…"


# 批改员记“这一问没做”的几种写法。只认学生作答里的：批语里出现“缺少”“没做”，
# 多半是在说缺过程、漏了讨论，那是对的题做错了。
_NOT_DONE = re.compile(r"未作答|没有作答|没作答|未作|没有做|没做|未解答|没有解答|没解答|空白|留空")
# 这样的一步最多几个字：学生真写了的东西不会这么短。
NOT_DONE_LENGTH = 20
# “还没做完”后面最多带上多长的批语。太长的会讲到怎么做，不在这里给学生看。
UNFINISHED_NOTE_LIMIT = 40


def _not_done(step) -> bool:
    """这一步学生根本没写：作答是空的，或者只有一句“第(2)问未作答”。"""
    text = step.student_text.strip()
    return not text or (len(text) <= NOT_DONE_LENGTH and bool(_NOT_DONE.search(text)))


def unfinished(final_correct: bool, first_error_step: int | None, correct: list[bool]) -> bool:
    """没做对，可写出来的每一步都对（correct 是每一步对没对）：只是没有做到底。

    这不是哪一步出了错：不能说“第几步出错”，也不记错因。
    """
    return not final_correct and bool(correct) and first_error_step is None and all(correct)


def result_line(grading: GradingResult, pack, *, once: bool = False) -> str:
    """批改之后给学生看的一句话：说哪一步有问题，不说答案。

    once 为真是一次就定的时候（补漏诊断）：不劝学生接着做、再试试，结果记下就换下一个。
    """
    again = "" if once else "接着往下做。"
    retry = "" if once else "再试试。"
    if grading.final_correct:
        return "做对了！"
    if not grading.steps:
        return "这次我没能批改。"
    if unfinished(
        grading.final_correct, grading.first_error_step, [step.is_correct for step in grading.steps]
    ):
        # 写出来的每一步都对，可没有做到底：不能说第几步出了问题。
        return f"写出来的步骤都对，还没有做完。{again}"
    first = grading.first_error_step or grading.steps[0].index
    step = next((entry for entry in grading.steps if entry.index == first), grading.steps[0])
    if _not_done(step):
        # 有好几问的题只做了一部分：没做的那一问不算做错，前面做过的都是对的。
        note = step.issue.rstrip("。.；;")
        left = f"还没做完：{note}" if note and len(note) <= UNFINISHED_NOTE_LIMIT else "还没做完"
        return f"做过的部分都对，{left}。{again}"
    name = pack.error_type_name(grading.error_type)
    return f"没有全对，第 {first} 步先出了点问题（{name}）。{retry}"


# ---------- 出题 ----------


async def prepare_coach_item(
    runtime: Runtime, db: Session, practice: PracticeSession, run: PipelineRun
) -> None:
    """出一道题：题库里有用过的就拿来用，没有就出题员出、验题员独立解，对上了才给学生。"""
    done = step_outputs(db, run)
    step = None
    item = get_item(db, run.context["item_id"])
    student = db.get(Student, practice.student_id)
    if "question" not in done:
        kp_ids = list(item.kp_ids)
        # 挂着几个知识点的题是组合题：这几个要串在一道题里，题库里也要挑把它们都用上的。
        combination = len(kp_ids) > 1
        question = _pick_from_bank(db, practice, kp_ids=kp_ids, tier=item.tier, whole=combination)
        reason = ""
        if question is None:
            # 孩子正等着这道题：第一稿多出一份，哪份先验过用哪份。
            question, reason = await draft_in_step(
                runtime,
                db,
                draft_order(
                    db,
                    practice=practice,
                    kp_ids=kp_ids,
                    tier=item.tier,
                    grade=student.grade,
                    combination=combination,
                    origin="组合题" if combination else "",
                    lanes=runtime.draft_lanes,
                    # 他最近连着受挫、这又是压轴一类的难题：拆成两问，第一问垫一小步。
                    scaffold=student_model.scaffold_on(
                        db,
                        student_id=practice.student_id,
                        subject=practice.subject,
                        kp_ids=kp_ids,
                        tier=item.tier,
                    ),
                ),
            )
        if question is None:
            # 几回都对不上就不硬塞。这道题作废，告诉学生可以拍自己的题。
            item.status = ItemStatus.VOID
            db.commit()
            done["question"] = _save(db, run, "question", {"accepted": False, "reason": reason})
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=SETTER_GAVE_UP,
            )
            return None
        item.question_id = question.id
        item.stem = question.stem
        item.solution_steps = list(question.solution_steps)
        item.final_answer = question.final_answer
        item.key_idea = question.key_idea
        item.status = ItemStatus.READY
        db.commit()
        done["question"] = _save(
            db, run, "question", {"accepted": True, "question_id": question.id}
        )
    if practice.mode == "diagnose":
        return None
    if "greet" not in done:
        step = await coach.turn(
            runtime,
            db,
            practice,
            item=item,
            coaching=CoachInput(default_next="continue_problem", just_started=True),
        )
        _save(db, run, "greet", {})
    return step


def _pick_from_bank(
    db: Session,
    practice: PracticeSession,
    *,
    kp_ids: list[str],
    tier: int,
    whole: bool = False,
) -> Question | None:
    """从题库拿一道这个学生没见过的题，记上用过一次。"""
    question = unseen_question(db, practice, kp_ids=kp_ids, tier=tier, whole=whole)
    if question is not None:
        question.times_used += 1
        question.last_used_at = utcnow()
        db.commit()
    return question


def unseen_question(
    db: Session,
    practice: PracticeSession,
    *,
    kp_ids: list[str],
    tier: int,
    whole: bool = False,
) -> Question | None:
    """题库里这个学生还没见过的一道题。挑最少用的那道，让题都轮得到。没有就返回 None。

    一般的练习，题上的知识点沾到一个就行（题可以带着先修知识）；组合题（whole）要全都挂在题上。
    """
    if not kp_ids:
        return None

    def fits(question: Question) -> bool:
        tagged = set(question.kp_ids)
        return set(kp_ids) <= tagged if whole else bool(set(kp_ids) & tagged)

    candidates = db.scalars(
        select(Question)
        .where(
            Question.status == "active",
            Question.difficulty_tier == tier,
            bank.visible(practice.student_id),
        )
        .order_by(Question.times_used, Question.id)
    ).all()
    seen = set(
        db.scalars(
            select(SessionItem.question_id).where(
                SessionItem.student_id == practice.student_id,
                SessionItem.question_id.is_not(None),
            )
        ).all()
    )
    return next(
        (question for question in candidates if question.id not in seen and fits(question)),
        None,
    )


async def stock_question(
    runtime: Runtime, practice_id: int, tier: int, *, kp_id: str = ""
) -> Question | None:
    """后台备题：学生还在做手上这道题，先把下一道出好、验好，放进题库。

    等学生做完再出，高档位的题要等上一两分钟；趁他做题的时候出，换题就是现成的。
    kp_id 是补漏诊断里下一个知识点；没给就是这次练习围着的那几个知识点，备的是下一档。
    题库里已经有他没见过的题就不出。
    """
    with runtime.db() as db:
        practice = get_session(db, practice_id)
        if practice is None or practice.status == SessionStatus.ENDED:
            return None
        kp_ids = [kp_id] if kp_id else focus_kps(practice)
        if not kp_ids:
            return None
        combination = len(kp_ids) > 1
        if unseen_question(db, practice, kp_ids=kp_ids, tier=tier, whole=combination) is not None:
            return None
        student = db.get(Student, practice.student_id)
        # 后台备题是尽力而为：打回两回就算了，第三回留给当场出题。
        order = draft_order(
            db,
            practice=practice,
            kp_ids=kp_ids,
            tier=tier,
            grade=student.grade,
            rounds=2,
            combination=combination,
        )
    # 会话关了再等模型：高档位的题要等上一两分钟，这中间不占着连接。
    question, _ = await draft_and_verify(runtime, order)
    if question is None:
        return None
    with runtime.db() as db:
        return keep(db, question)


# 核对员的四种结论（见 _second_opinion）。
SAME = "same"  # 判了同一个答案，它抄的结论也盖住了两边的答案
DIFFERS = "differs"  # 判了对不上
UNCONFIRMED = "unconfirmed"  # 判了相同，可它抄的结论没盖住整个答案，不采纳
SILENT = "silent"  # 没回话


async def _second_opinion(
    runtime: Runtime,
    pack: SubjectPack,
    draft: DraftQuestion,
    verification: Verification,
    *,
    student_id: int,
    session_id: int | None,
    skip: Container[int] = (),
) -> tuple[str, str]:
    """出题员和验题员的答案写法不同时，请核对员对照题目看一遍两边说的是不是同一件事。

    skip 是不用对答案的小问（要证明的小问）：核对它有没有漏看时，这几问不算。

    返回 (它的结论, 它说的理由)，结论是 SAME、DIFFERS、UNCONFIRMED、SILENT 之一。
    判了“同一个答案”的，它抄下来的结论还得盖住两边的答案（guards.check_answer_judge）才算数：
    也许它正好漏看了对不上的那一处。它这一行上记着是哪一种、为什么。
    """
    try:
        outcome = await invoke(
            runtime.provider,
            answer_check_request(
                pack, stem=draft.stem, mine=draft.final_answer, theirs=verification.final_answer
            ),
            student_id=student_id,
            session_id=session_id,
            log=runtime.log,
            sleep=runtime.sleep,
        )
    except LLMError:
        return SILENT, ""
    settled, changes = check_answer_judge(
        outcome.value,
        mine=draft.final_answer,
        theirs=verification.final_answer,
        skip=skip,
    )
    if settled:
        changes = [
            *changes,
            Change(
                "answers_same",
                f"两边的答案写法不同，核对员判定是同一个答案：{outcome.value.reason}",
            ),
        ]
    outcome.finalise(changes=changes)
    if not outcome.value.same:
        return DIFFERS, outcome.value.reason
    return (SAME if settled else UNCONFIRMED), outcome.value.reason


# 规则算对上的答案两边加起来不超过这么多字，才值得再请核对员看一遍。
SECOND_OPINION_UNTIL = 600


def _short_answers(*answers: str) -> bool:
    return sum(len(answer) for answer in answers) <= SECOND_OPINION_UNTIL


# 第一稿同时出几份时，后面几份用这个温度：和第一份不一样，几份才互补。
LANE_TEMPERATURE = 0.8
SUPERSEDED = "另一稿先验过了，这一稿作废"
# 一稿被打回的原因：("missing", 不知道也做得出来的知识点)，或者 ("plain"、"same"，验题员说的话)。
Complaint = tuple[str, Any]
# 落选的几稿还在等模型回话（已经发出去的调用不掐断）。留个引用，免得被回收；
# 回话回来了它们记一笔作废，自己退场。
_winding_down: set[asyncio.Task] = set()


async def abandon() -> None:
    """应用要关了：还在等回话的落选稿不等了。"""
    tasks = [task for task in _winding_down if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def settle() -> None:
    """等落选的几稿自己收尾。测试用。"""
    if _winding_down:
        await asyncio.gather(*list(_winding_down), return_exceptions=True)


@dataclass(frozen=True)
class DraftOrder:
    """出一道题的定单：全是现成的值，不带数据库里的对象。

    出题员、验题员、画图员、核对员一回话要几十秒。这中间谁也不抱着会话：连接池就那么些，
    一张卷子几十道一起出，抱着等的话多出几张卷子连接就借光了。要查库的三样在开定单的时候
    一次查好（见 draft_order）。
    """

    subject: str
    student_id: int
    session_id: int | None  # 哪次练习的；练习卷、后台备题这种不挂在练习上的是空
    kp_ids: tuple[str, ...]
    tier: int
    grade: int
    avoid: tuple[str, ...]  # 这个孩子做过的同类题，出题员不要再出一遍
    wanted: tuple[str, ...]  # 组合题里几个知识点的名字：验题员照它报哪几个非用不可
    brief: str  # 给出题员看的知识点说明
    rounds: int = 3
    variant_of: str = ""
    origin: str = ""
    combination: bool = False
    stretch: bool = False
    form: qtypes.Form | None = None
    flavour: str = ""  # 他感兴趣的东西，出题员挑情境时可以贴着（见 memory.flavour）
    lanes: int = 1
    # 变式题怎么个变法：restructure 是换外壳（没学会一类的错题），空的是同构换数（手误一类的）。
    variant: str = ""
    scaffold: bool = (
        False  # 垫脚：难题拆成两问，第一问是一小步（孩子最近连着受挫时，见 sessions._next）
    )


def draft_order(
    db: Session,
    *,
    practice: PracticeSession,
    kp_ids: list[str],
    tier: int,
    grade: int,
    rounds: int = 3,
    variant_of: str = "",
    origin: str = "",
    combination: bool = False,
    standalone: bool = False,
    stretch: bool = False,
    form: qtypes.Form | None = None,
    seen: list[str] | None = None,
    lanes: int = 1,
    scaffold: bool = False,
    variant: str = "",
) -> DraftOrder:
    """开一张出题的定单：把要查库的三样（见过的题、知识点名字和说明）用调用方的会话一次查好。

    查完就走。后面等模型的那一段见 draft_and_verify，不碰数据库。
    seen 是调用方另外查出来的（这个孩子以前的练习卷上出过的同类题），并进 avoid。
    """
    return DraftOrder(
        subject=practice.subject,
        student_id=practice.student_id,
        session_id=None if standalone else practice.id,
        kp_ids=tuple(kp_ids),
        tier=tier,
        grade=grade,
        avoid=(*(seen or []), *_earlier_stems(db, practice, kp_ids)),
        # 组合题要用的知识点名称。跨科的带着科名；比对的时候科名不影响。
        wanted=tuple(combos.labelled(db, kp_ids)) if combination else (),
        brief=_kp_brief(
            db,
            kp_ids,
            grade,
            subject=practice.subject,
            combination=combination,
            stretch=stretch,
        ),
        rounds=rounds,
        variant_of=variant_of,
        origin=origin,
        combination=combination,
        stretch=stretch,
        form=form,
        lanes=lanes,
        scaffold=scaffold,
        variant=variant,
        flavour=memory.flavour(
            db, student_id=practice.student_id, subject=practice.subject, kp_ids=kp_ids
        ),
    )


def keep(db: Session, question: Question) -> Question:
    """验过的题存进题库。一次短事务：存完，调用方的会话想关就关。

    图是拿到编号以后才挂得上的（题干里取图的记号带着题号），见 drawing.hang。
    """
    db.add(question)
    db.commit()
    db.refresh(question)
    drawing.hang(db, question)
    return question


async def draft_in_step(
    runtime: Runtime, db: Session, order: DraftOrder
) -> tuple[Question | None, str]:
    """流水线的一步里出一道题：这一步的会话先交回去，等模型回话，再用它把题存进题库。

    流水线一步从头到尾用同一个会话（见 sessions.Engine 的跑法）。出题要等几十秒，这中间不能
    占着连接：开定单用到的查询做完就提交，连接还回连接池；等完回来接着用这个会话。
    """
    db.commit()
    question, reason = await draft_and_verify(runtime, order)
    if question is None:
        return None, reason
    return keep(db, question), ""


async def draft_and_verify(runtime: Runtime, order: DraftOrder) -> tuple[Question | None, str]:
    """出题员出，验题员独立解。答案一致、题目合格、难度名副其实，这道题才给调用方存进题库。

    整个过程不碰数据库：定单里的东西都是现成的（见 draft_order），调用记录由决策日志自己开短会话写。
    验过的题还没进题库（没有编号，图上的记号也还没挂）：调用方拿到以后用 keep 存。
    会话是流水线那一步的、要接着用的，走 draft_in_step。

    打回了就把验题员的意见带给出题员重出，默认最多三回。
    variant_of 是学生以前做错的一道题：给了就出它的变式，和原题一模一样的不算。
    combination 是组合题：要把这几个知识点串在一道题里。出题员照这个出；验题员独立做完，
    报出它的解答里哪几个是非用不可的，少了一个就不收。
    session_id 是空的（standalone）：练习卷、后台备题这种不属于哪次练习的出题，
    调用记录不挂在练习上。
    stretch 是练习卷：档位高出这个年级的课本要求，出题员照档位出、不提那个上限。
    form 是练习卷上勾的题型（见 harness.qtypes.Form），出题员照它出。答案怎么对也按题型来：
    答案不唯一的题型（阅读、作文），验题员先自己做一遍，再核对出题员的参考答案。
    lanes 大于 1：同时出这么多份、各验各的，哪一份先验过就用哪一份（孩子正等着的那道题才这样，
    见 Runtime.draft_lanes）。
    打回了重出时，前面每一稿被打回的原因都带上：改好一处、又坏另一处，是真实模型里最常见的白等。
    """
    kp_ids, tier, grade = list(order.kp_ids), order.tier, order.grade
    variant_of, origin = order.variant_of, order.origin
    combination, stretch, form = order.combination, order.stretch, order.form
    rounds, lanes = order.rounds, order.lanes
    avoid, wanted = list(order.avoid), list(order.wanted)
    pack = load_subject_pack(order.subject)
    label = grade_label(grade)
    reason = "出题员没能出题"
    # 上一稿的图被验题员挑出毛病时，带给画图员的话，和那一稿的画法：题目没换的话，
    # 下一稿照它改，不从头另画（用户定的，2026-12-15：被打回的只改不重画）。
    # 同时出几份时各份各记各的（键是第几份）：别的一份画完图，不会把这一份要改的那一稿清掉。
    revisions: dict[int, tuple[str, tuple[str, Figure] | None]] = {}

    async def attempt(
        note: str,
        *,
        heat: float = 0,
        superseded: Callable[[], bool] | None = None,
        lane: int = 0,
    ) -> tuple[Question | None, Complaint | None]:
        """出一稿、验一稿，返回 (进题库的题, 这一稿被打回的原因)。

        没成的题是 None；没被打回的原因也是 None。

        note 是前面几稿被打回的原因。heat 是出这一稿的温度：同时出几份时，后面几份调高一点。
        superseded 说另一稿已经先验过了：这一稿不再往下验，记成作废。
        lane 是同时出的第几份：照上一稿改图要用的东西按它各记各的。
        """
        nonlocal reason
        try:
            request = draft_request(
                pack,
                knowledge_point=order.brief,
                grade_label=label,
                tier=tier,
                variant_of=variant_of,
                avoid=avoid,
                feedback=note,
                combination=combination,
                stretch=stretch,
                form=form,
                flavour=order.flavour,
                variant=order.variant,
                scaffold=order.scaffold,
            )
            if heat:
                request = replace(request, spec=replace(request.spec, temperature=heat))
            draft = await invoke(
                runtime.provider,
                request,
                student_id=order.student_id,
                session_id=order.session_id,
                log=runtime.log,
                sleep=runtime.sleep,
            )
        except LLMError:
            return None, None
        if superseded is not None and superseded():
            draft.finalise(changes=[Change("superseded", SUPERSEDED)])
            return None, None
        # 出题员说要配图：画图员写画法，程序照着画。画不出来不硬配。
        held, trouble = None, ""
        figure_feedback, last_figure = revisions.pop(lane, ("", None))
        if draft.value.figure != "none":
            held, trouble = await drawing.draw(
                runtime,
                pack,
                draft.value,
                student_id=order.student_id,
                session_id=order.session_id,
                feedback=figure_feedback,
                # 题目没换的才照上一稿改；换了题，上一张图对不上新题，从头画。
                previous=(
                    last_figure[1]
                    if last_figure is not None and last_figure[0] == draft.value.stem
                    else None
                ),
            )
        if held is None and draft.value.figure in ("question", "both"):
            # 题目指着一张画不出来的图：和没有图就写“如图”是一回事，打回重出。
            why = UNDRAWN.format(why=trouble)
            draft.finalise(changes=[Change("new_question", why)])
            reason = f"出题员和验题员没对上：{why}"
            return None, ("plain", why)
        if form is not None and form.qtype.check == qtypes.REVIEW:
            # 答案不唯一的题没有“最终答案”可对：验题员先自己做一遍，再核对出题员的参考答案。
            request = review_request(
                pack,
                stem=draft.value.stem,
                answer=_reference_of(draft.value),
                grade_label=label,
                tier=tier,
            )
        else:
            request = verification_request(
                pack,
                stem=draft.value.stem,
                grade_label=label,
                tier=tier,
                kps=wanted,
                qtype=form.qtype if form is not None else None,
                # 有配图就带上图的文字清单，验题员顺便核对图和题目对不对得上。
                figure=drawing.note(held) if held is not None else "",
            )
        verification = await invoke(
            runtime.provider,
            request,
            student_id=order.student_id,
            session_id=order.session_id,
            log=runtime.log,
            fallback=verification_fallback(),
            sleep=runtime.sleep,
        )
        verdict = check_new_question(
            draft.value,
            verification.value,
            required=wanted,
            check=form.qtype.check if form is not None else qtypes.TEXT,
        )
        accepted, why = verdict.accepted, verdict.reason
        proving = {number for number, text in answer_parts(draft.value.stem) if is_proof(text)}
        # 两边的答案不是一字不差的，都请核对员对照题目判一遍：规则比不出一致的，它说相同才收；
        # 规则算对上的，它说对不上也照样打回。没接模型（回放、测试里也关着）就照规则的来。
        judged, judgement = "", ""
        # 规则已经算对上的，答案很长时就不请了：长答案它要想上一分多钟，孩子白等。
        second_opinion = verdict.by_rules and _short_answers(
            draft.value.final_answer, verification.value.final_answer
        )
        if runtime.judge_answers and (verdict.mismatch or second_opinion):
            judged, judgement = await _second_opinion(
                runtime,
                pack,
                draft.value,
                verification.value,
                student_id=order.student_id,
                session_id=order.session_id,
                skip=proving,
            )
            if verdict.mismatch and judged == SAME:
                accepted, why = True, ""
            elif accepted and judged == DIFFERS:
                accepted, why = False, f"核对员对照题目判定两边的答案不是一回事：{judgement}"
        if accepted and form is not None and form.qtype.code == "translate":
            # 翻译：每句后面括号里给的词，参考译文里都要原样用到。
            if missing := qtypes.missing_given(draft.value.stem, draft.value.final_answer):
                accepted, why = False, f"参考译文里{missing}"
        wrong = getattr(verification.value, "figure_problem", "")
        if accepted and held is not None and wrong:
            # 验题员说图和题目对不上：毛病带给画图员，下一稿照着改图。
            accepted, why = False, f"配图和题目对不上：{wrong}"
            revisions[lane] = (
                f"验题员看了图的文字清单，说：{wrong}（题目没改的话，照着改图）",
                (draft.value.stem, held.program),
            )
        # 学生看得到题目图的，才许题目里写“如图”。
        shown = held is not None and draft.value.figure in ("question", "both")
        if accepted and not shown and (word := _FIGURE_WORDS.search(draft.value.stem)):
            # 学生只能对着一串文字找那张并不存在的图。
            accepted, why = False, NO_FIGURE.format(word=word.group())
        same = accepted and bool(variant_of) and same_question(draft.value.stem, variant_of)
        if same:
            accepted, why = False, "这道题和原题一模一样，不算变式题"
        # 验完才发现另一稿已经先过了：这一稿也作废，不进题库。不算被打回。
        beaten = accepted and superseded is not None and superseded()
        if beaten:
            accepted, why = False, SUPERSEDED
        mark = "superseded" if beaten else "new_question"
        changes = [] if accepted else [Change(mark, why)]
        # 核对员判了相同的，三行各记一笔：这道题的答案是它判的，家长在练习记录里看得到。
        note = (
            [Change("answers_same", f"两边的答案写法不同，核对员判定是同一个答案：{judgement}")]
            if judged == SAME and accepted
            else []
        )
        steps = _merge_steps(draft.value.solution_steps)
        if len(steps) != len(draft.value.solution_steps):
            changes = [
                Change(
                    "solution_length",
                    f"参考解答写了 {len(draft.value.solution_steps)} 步，已并成 {len(steps)} 大步",
                )
            ]
            draft.value = draft.value.model_copy(update={"solution_steps": steps})
        draft.finalise(changes=[*changes, *note])
        verification.finalise(changes=[*([] if accepted else [Change(mark, why)]), *note])
        if not accepted:
            if beaten:
                return None, None
            reason = f"出题员和验题员没对上：{why}"
            # 验题员自己做得出来，只是有个知识点它没用上：这个原因要单独说（见 MISSING）。
            missing = (
                unused_kps(verification.value.kp_used, wanted)
                if verification.value.verdict == "pass"
                else []
            )
            if missing:
                return None, ("missing", missing)
            return None, ("same" if same else "plain", why)
        question = Question(
            subject=order.subject,
            source="coach",
            origin=origin,
            owner_id=order.student_id,
            kp_ids=kp_ids,
            grade=grade,
            difficulty_tier=tier,
            question_type=form.qtype.name
            if form is not None
            else question_type(draft.value.stem, plain=pack.notes.plain_type),
            stem=draft.value.stem,
            solution_steps=draft.value.solution_steps,
            final_answer=draft.value.final_answer,
            key_idea=draft.value.key_idea,
            verification=verification.value.model_dump(),
            # 这道题用到哪一两种思想方法：出题员挑的（目录里才留），
            # 没挑的按知识点和关键思路里的词对。
            methods=methods_of(
                pack,
                [order.brief, draft.value.key_idea, *draft.value.solution_steps],
                draft.value.methods,
            ),
        )
        if held is not None:
            question.drawing = held  # 存下来拿到编号以后才挂得上图，见 save
        return question, None

    def advise(heard: list[Complaint]) -> str:
        """带给下一稿的意见：前面每一稿被打回的原因都带着，出题员一次改完。"""
        names: list[str] = []
        others: list[str] = []
        for kind, payload in heard:
            if kind == "missing":
                names += [name for name in payload if name not in names]
            elif payload not in others:
                others.append(payload)
        head = MISSING.format(names="、".join(f"「{name}」" for name in names)) if names else ""
        listed = "\n".join(f"- {why}" for why in others)
        if not others:
            return head
        if head:
            return f"{head}\n前面的稿子还有这些问题，一并改掉：\n{listed}"
        if len(others) == 1:
            if heard[0][0] == "same":
                return (
                    f"上一道题被打回了：{others[0]}。请换一个情境或换数值，"
                    f"出一道名副其实的第 {tier} 档题。"
                )
            return f"验题员打回了上一道题：{others[0]}。请重新出一道名副其实的第 {tier} 档题。"
        return f"验题员打回了前面几道题：\n{listed}\n请重新出一道名副其实的第 {tier} 档题。"

    async def first_of(count: int, note: str) -> tuple[Question | None, list[Complaint]]:
        """同时出 count 份，哪一份先验过就用哪一份。都没过，把每一份被打回的原因都带回来。"""
        lost = asyncio.Event()
        tasks = [
            asyncio.create_task(
                attempt(
                    note,
                    heat=0 if at == 0 else LANE_TEMPERATURE,
                    superseded=lost.is_set,
                    lane=at,
                )
            )
            for at in range(count)
        ]
        heard: list[Complaint] = []
        try:
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    question, complaint = task.result()
                    if question is not None:
                        lost.set()
                        return question, []
                    if complaint is not None:
                        heard.append(complaint)
            return None, heard
        finally:
            # 走到这儿，这一轮已经定了（有稿胜出，或者全都验完没过）：还在跑的那几稿都算落选。
            lost.set()
            for task in tasks:
                if not task.done():
                    _winding_down.add(task)
                    task.add_done_callback(_winding_down.discard)

    heard: list[Complaint] = []
    for _ in range(rounds):
        if lanes > 1:
            question, complaints = await first_of(lanes, advise(heard))
        else:
            question, complaint = await attempt(advise(heard))
            complaints = [complaint] if complaint else []
        heard += complaints
        if question is not None:
            return question, ""
    return None, reason


def _reference_of(draft: DraftQuestion) -> str:
    """出题员给的参考答案，给验题员核对用：先是最终答案，再是解答过程。"""
    answer = f"最终答案：{draft.final_answer}"
    if draft.solution_steps:
        steps = "\n".join(f"- {step}" for step in draft.solution_steps)
        answer += f"\n\n解答：\n{steps}"
    return answer


# 参考解答最多留几步。模型有时把一次等式变形算一步，能写出一百多步。
MAX_SOLUTION_STEPS = 12


def _merge_steps(steps: list[str], limit: int = MAX_SOLUTION_STEPS) -> list[str]:
    """参考解答步数太多时并成几大步，原来的小步按顺序留在各大步里。"""
    if len(steps) <= limit:
        return steps
    per_step = -(-len(steps) // limit)
    return ["\n".join(steps[start : start + per_step]) for start in range(0, len(steps), per_step)]


# 比较两道题是不是同一道时去掉的东西：空白、公式的定界符和括号、标点。
_SAME_STRIP = re.compile(r"[\s$\\{}，,。.;；:：!！?？()（）\[\]【】“”\"'‘’]+")


def same_question(left: str, right: str) -> bool:
    """两道题去掉空白和标点之后一字不差，就是同一道。"""
    one, other = (_SAME_STRIP.sub("", strip_markers(side)) for side in (left, right))
    return bool(one) and one == other


# ---------- 错题复习：照着错题出变式 ----------


def _use_question(item: SessionItem, question: Question) -> None:
    item.question_id = question.id
    item.stem = question.stem
    item.solution_steps = list(question.solution_steps)
    item.final_answer = question.final_answer
    item.key_idea = question.key_idea


def variant_order(
    db: Session, *, practice: PracticeSession, review: Review, rounds: int, lanes: int = 1
) -> tuple[DraftOrder | None, Question | None]:
    """错题变式题的定单：同一个知识点，档位按这道错题的路线来（见 mistakes.tier_of）。

    手误一类的换数值；没学会一类的换外壳（见 roles.VARIANT_RESTRUCTURE）。
    后台已经把这道备好了：定单是空的，给备好的那道题。
    """
    mistake = db.get(Mistake, review.mistake_id)
    assert mistake is not None
    if review.question_id is not None:
        ready = db.get(Question, review.question_id)
        if ready is not None:
            return None, ready
    student = db.get(Student, practice.student_id)
    return (
        draft_order(
            db,
            practice=practice,
            kp_ids=list(mistake.kp_ids),
            tier=mistakes.tier_of(mistake, review.sequence),
            grade=student.grade,
            rounds=rounds,
            variant_of=mistake.stem,
            origin=f"错题变式：{mistake.origin}",
            lanes=lanes,
            variant=VARIANT_RESTRUCTURE_ID if mistake.lane == mistakes.GAP else "",
        ),
        None,
    )


def note_variant(db: Session, review_id: int, question: Question | None) -> Question | None:
    """出好的变式题存进题库、记在这次复习上，轮到它的时候是现成的。没出出来就什么也不记。"""
    if question is None:
        return None
    question = keep(db, question)
    review = db.get(Review, review_id)
    review.question_id = question.id
    db.commit()
    return question


async def make_variant(
    runtime: Runtime,
    db: Session,
    *,
    practice: PracticeSession,
    review: Review,
    rounds: int,
    lanes: int = 1,
) -> Question | None:
    """给一次复习出一道变式题：同一个知识点、同样的档位，换情境或换数值，验题员独立解过才要。

    出好了记在这次复习上，轮到它的时候是现成的。会话是这一步的：等模型的那几十秒先交回去
    （见 draft_in_step）。
    lanes 见 draft_and_verify：学生等着的时候才多出一份。
    """
    order, ready = variant_order(db, practice=practice, review=review, rounds=rounds, lanes=lanes)
    if order is None:
        return ready
    review_id = review.id
    question, _ = await draft_in_step(runtime, db, order)
    return note_variant(db, review_id, question)


async def stock_variant(runtime: Runtime, practice_id: int, review_id: int) -> Question | None:
    """后台备复习题：学生在做手上这道，先把下一道错题的变式出好、验好。尽力而为：打回两回就算了。"""
    with runtime.db() as db:
        practice = get_session(db, practice_id)
        review = db.get(Review, review_id)
        if practice is None or review is None or practice.status == SessionStatus.ENDED:
            return None
        order, ready = variant_order(db, practice=practice, review=review, rounds=2)
        if order is None:
            return ready
    # 会话关了再等模型（见 stock_question）。
    question, _ = await draft_and_verify(runtime, order)
    if question is None:
        return None
    with runtime.db() as db:
        return note_variant(db, review_id, question)


async def prepare_review_item(
    runtime: Runtime, db: Session, practice: PracticeSession, run: PipelineRun
) -> None:
    """错题复习的一道题：照着以前做错的题出一道变式，验题员独立解过才给学生。

    后台已经在备这道题（run.context 里带了 stocked）就不再当场出，免得学生干等：备好了用备好的，
    没备好就重做原题。重做原题总好过没有题。原题没有核对过的参考解答时，和解题辅导里一样，
    没有参考解答照样做，教练和批改员都知道。
    """
    done = step_outputs(db, run)
    step = None
    item = get_item(db, run.context["item_id"])
    review = db.get(Review, item.review_id)
    mistake = db.get(Mistake, review.mistake_id)
    assert mistake is not None
    # 变式题可能是后台刚刚备好、从另一个连接记上去的：重新读一遍，别拿到旧值。
    db.refresh(review)
    if "question" not in done:
        question = db.get(Question, review.question_id) if review.question_id else None
        if question is None and not run.context.get("stocked"):
            # 学生正等着这道复习题：第一稿多出一份，哪份先验过用哪份。
            question = await make_variant(
                runtime, db, practice=practice, review=review, rounds=2, lanes=runtime.draft_lanes
            )
        if question is not None:
            _use_question(item, question)
            # 变式题的档位照这次复习该出的档位（没学会的第一轮退一档，见 mistakes.tier_of），
            # 卡上写的、记进学生模型的都是它。
            item.tier = question.difficulty_tier
        else:
            item.stem, item.figure_note = mistake.stem, ""
            item.solution_steps = list(mistake.solution_steps)
            item.final_answer = mistake.final_answer
            item.key_idea = ""
        item.status = ItemStatus.READY
        db.commit()
        done["question"] = _save(
            db,
            run,
            "question",
            {
                "accepted": True,
                "variant": question is not None,
                "question_id": question.id if question is not None else None,
            },
        )
        if practice.mode == str(ItemSource.PHOTO):
            # 解题辅导里讲完趁热做的那道：不是到期的复习，话也换个说法。
            text = HELP_VARIANT_NOTE if question is not None else HELP_AGAIN_NOTE
        else:
            text = (REVIEW_VARIANT_NOTE if question is not None else REVIEW_AGAIN_NOTE).format(
                origin=mistake.origin
            )
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=text,
        )
    if "greet" not in done:
        step = await coach.turn(
            runtime,
            db,
            practice,
            item=item,
            coaching=CoachInput(default_next="continue_problem", just_started=True),
        )
        _save(db, run, "greet", {})
    return step


def review_note(db: Session, item: SessionItem, *, helping: bool = False) -> str:
    """复习题批改之后，告诉学生这一次算不算过关、下一次是哪天。

    helping 是解题辅导里趁热做的那道类似的题：不说“复习过关”，只说这道类似的题做出来没有。
    """
    ok, why = mistakes.review_verdict(item)
    if helping:
        if ok:
            return HELP_VARIANT_PASSED_NOTE
        if not item.grading["result"]["final_correct"]:
            return HELP_VARIANT_FAILED_NOTE
        how = {
            "看了解答": "是看着解答做出来的",
            "要了提示": "是靠提示做出来的",
            "第一遍没做对": "第一遍没做对",
        }
        return f"这道类似的题{how.get(why, why)}，还不算会了：明天换个样子再来一遍。"
    if not ok:
        return REVIEW_FAILED_NOTE.format(why=why)
    review = db.get(Review, item.review_id) if item.review_id else None
    mistake = db.get(Mistake, item.mistake_id) if item.mistake_id else None
    if review is None or mistake is None:
        return REVIEW_MASTERED_NOTE
    plan = mistakes.plan_of(mistake)
    if review.sequence >= len(plan):
        return REVIEW_MASTERED_NOTE
    return REVIEW_PASSED_NOTE.format(gap=mistakes.gap(review.sequence + 1, plan))


def _settle_reviews(db: Session, practice: PracticeSession) -> dict:
    """复习会话收尾：交过的每一道复习题，按这次的表现算过关没过关，记进复习计划。

    没交就跳过的不算，那一次复习还留着，下次到期再做。
    """
    passed = failed = 0
    for item in items_of(db, practice):
        if item.review_id is None or not item.grading:
            continue
        review = db.get(Review, item.review_id)
        if review is None or review.status != ReviewStatus.PENDING:
            continue
        ok, _ = mistakes.review_verdict(item)
        mistakes.settle(db, review, correct=ok)
        review.session_item_id = item.id
        review.question_id = item.question_id
        passed, failed = passed + int(ok), failed + int(not ok)
    db.commit()
    return {"passed": passed, "failed": failed}


def _default_after_grading(
    practice: PracticeSession, item: SessionItem, grading: GradingResult, *, helping: bool = False
) -> str:
    """批改之后，代码建议教练走的下一步。

    独立做对了较难的一题（第 4 档以上）：先回顾一步，不急着换（见 coach.REFLECTING）。
    独立做对：系统会把下一题调难一档。扶着做对的：同一档再练一题。没做对：让他自己再试。
    helping 是解题辅导：做对了这道题就问完了，没有下一题，也不升档，页面上有接下来的去处。
    """
    if not grading.final_correct:
        return "continue_problem"
    if item.review_id is not None:
        # 复习题做完了就换下一道：它考的是以前做错的地方，没有升降档。
        # 解题辅导里趁热做的那道也一样，只是后面等着的不是下一道复习。
        return "helped_variant_done" if helping else "review_done"
    if helping:
        return "helped_done"
    clean = (item.grading or {}).get("score", 0) >= student_model.CLEAN_WIN
    if clean and coach.worth_reflecting(practice, item):
        return "reflect"
    return "step_up" if clean else "next_problem"


def _top_clean_tier(items: list[SessionItem]) -> int:
    """这次会话里，独立做对的题中最难的一题是第几档。"""
    return max(
        (
            item.tier
            for item in items
            if (item.grading or {}).get("score", 0) >= student_model.CLEAN_WIN
        ),
        default=0,
    )


def _kp_brief(
    db: Session,
    kp_ids: list[str],
    grade: int,
    *,
    subject: str = "",
    combination: bool = False,
    stretch: bool = False,
) -> str:
    """给出题员看的知识点说明：名称、这个年级的要求。

    跨科的组合题里，不是这一科的知识点带上科名。单个知识点的“最高练到第几档”只在他单独练时说；
    组合题到顶、练习卷不受它限制，说了出题员反而不敢出难。
    """
    parts = []
    for kp_id in kp_ids:
        kp = kb.get_kp(db, kp_id)
        if kp is None:
            parts.append(kp_id)
            continue
        name = kp.name
        if subject and kp.subject != subject:
            name = f"{subject_book.name(kp.subject)}：{name}"
        text = name + (f"：{kp.description}" if kp.description else "")
        required = kb.requirement(db, kp_id, grade)
        if required:
            text += f"（{grade_label(grade)}要求：{required.requirement}"
            if not combination and not stretch:
                text += f"，最高练到第 {required.tier_cap} 档"
            text += "）"
        parts.append(text)
    return "；".join(parts)


def _earlier_stems(db: Session, practice: PracticeSession, kp_ids: list[str]) -> list[str]:
    """这个学生做过的同类题（包括以前几次练习里的），出题员不要再出一遍。"""
    recent = db.scalars(
        select(SessionItem)
        .where(
            SessionItem.student_id == practice.student_id,
            SessionItem.stem != "",
            SessionItem.status != ItemStatus.VOID,
        )
        .order_by(SessionItem.id.desc())
        .limit(60)
    ).all()
    return [item.stem for item in recent if set(kp_ids) & set(item.kp_ids)][:5]


# ---------- 读学生自己拍的题 ----------


async def read_own_question(
    runtime: Runtime, db: Session, practice: PracticeSession, run: PipelineRun
) -> None:
    """孩子带了一道自己的题（拍的照片、从一页上裁下来的、或者打字打进来的）：
    录入员读题，标注员挂知识点，孩子确认读得对，验题员解出来当参考解答。

    验题员没解出来也不作废：没有参考解答照样可以辅导，教练和批改员都会知道答案没有核对过。
    """
    done = step_outputs(db, run)
    step = None
    item = get_item(db, run.context["item_id"])
    artifact = (
        db.get(Artifact, run.context["artifact_id"]) if run.context.get("artifact_id") else None
    )
    typed = str(run.context.get("text") or "")
    student = db.get(Student, practice.student_id)
    pack = load_subject_pack(practice.subject)
    image = _image(runtime, artifact) if artifact is not None else None
    # 孩子带来的题多半偏难，可能考到以前年级的知识点，所以清单从低年级一直列到本年级。
    catalogue = kb.catalogue_upto(db, student.grade, subject=practice.subject)

    if "read" not in done:
        if typed:
            # 题目是孩子自己打进去的：不用读，也不用他确认。
            done["read"] = _save(
                db,
                run,
                "read",
                {"stem": typed, "has_figure": False, "figure_note": "", "unclear": []},
            )
        else:
            outcome = await invoke(
                runtime.provider,
                question_reading_request(pack, images=[image]),
                student_id=practice.student_id,
                session_id=practice.id,
                log=runtime.log,
                fallback=question_reading_fallback(),
                sleep=runtime.sleep,
            )
            reading: TranscribedQuestion = outcome.finalise()
            done["read"] = _save(db, run, "read", reading.model_dump())
    reading = TranscribedQuestion(**done["read"])

    if "tag" not in done:
        outcome = await invoke(
            runtime.provider,
            tagging_request(
                pack,
                question_text=reading.stem,
                images=[image] if image is not None else None,
                knowledge_points=catalogue,
            ),
            student_id=practice.student_id,
            session_id=practice.id,
            log=runtime.log,
            fallback=tagging_fallback(item.tier),
            sleep=runtime.sleep,
        )
        tag, changes = check_tagging(outcome.value, {kp_id for kp_id, _ in catalogue})
        tag = outcome.finalise(tag, changes)
        item.kp_ids = list(tag.kp_ids)
        item.tier = tag.difficulty_tier
        db.commit()
        done["tag"] = _save(
            db,
            run,
            "tag",
            {"kp_ids": item.kp_ids, "tier": item.tier, "pending_kp": not item.kp_ids},
        )

    if "confirm" not in done:
        if typed:
            item.stem, item.figure_note = reading.stem, ""
            _skip(db, run, "confirm")
        else:
            item.stem = reading.stem
            item.figure_note = reading.figure_note
            item.status = ItemStatus.CONFIRMING
            db.commit()
            _wait(
                db,
                practice,
                run,
                kind=ConfirmationKind.QUESTION_READ,
                payload={
                    "item_id": item.id,
                    "artifact_id": artifact.id,
                    "stem": reading.stem,
                    "figure_note": reading.figure_note,
                    "kp_ids": item.kp_ids,
                    "tier": item.tier,
                },
                item=item,
                note=ASK_READ if reading.stem.strip() else ASK_TYPE,
            )
            return None
    resolution = done.get("confirm")
    if typed:
        resolution = {"status": "accepted", "stem": reading.stem}

    if "solve" not in done:
        if resolution.get("status") == "rejected" or not str(resolution.get("stem", "")).strip():
            item.status = ItemStatus.VOID
            db.commit()
            _skip(db, run, "solve")
            # 单独拍的题重新拍；从一页上挑出来的题回解题辅导重新挑。
            from_page = any(
                row.kind == ArtifactKind.SOURCE_PAGE for row in artifacts_of_item(db, item.id)
            )
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=REJECT_PAGE if from_page else REJECT_PHOTO,
            )
            return None
        item.stem = resolution["stem"]
        item.figure_note = resolution.get("figure_note", "")
        item.status = ItemStatus.PREPARING
        db.commit()
        outcome = await invoke(
            runtime.provider,
            solving_request(
                pack,
                stem=item.stem,
                grade_label=grade_label(student.grade),
                figure_note=item.figure_note,
                images=[image] if image is not None else None,
            ),
            student_id=practice.student_id,
            session_id=practice.id,
            log=runtime.log,
            fallback=verification_fallback(),
            sleep=runtime.sleep,
        )
        solution = outcome.value
        if solution.verdict != "pass" or not solution.solution_steps:
            why = "；".join(solution.reasons) or "验题员没能解出这道题"
            outcome.finalise(changes=[Change("own_question", why)])
            item.status = ItemStatus.READY
            db.commit()
            # first 是给学生看的那一条原因；教练之后每一轮也看得到它（见 coach._unsolved_reason）。
            done["solve"] = _save(
                db, run, "solve", {"ok": False, "reason": why, "first": _first_reason(why)}
            )
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                # 验题员会列好几条原因，给孩子看第一条就够：多半是题目没拍全、缺图或者有歧义。
                text=UNSOLVED.format(
                    coach=student.coach_name,
                    why=_first_reason(why),
                ),
            )
        else:
            outcome.finalise()
            item.solution_steps = list(solution.solution_steps)
            item.final_answer = solution.final_answer or solution.solution_steps[-1]
            item.key_idea = solution.key_idea
            # 讲这道题要不要配图，验题员顺手说了（figure）。要的话，流水线跑完放到后台去画
            # （见 Engine._start_drawing、下面的 draw_own_question）。
            need = _figure_need(solution.figure, item)
            item.figures = {"status": "wanted", "need": need} if need != "none" else None
            item.status = ItemStatus.READY
            db.commit()
            done["solve"] = _save(db, run, "solve", {"ok": True})

    if "greet" not in done:
        step = await coach.turn(
            runtime,
            db,
            practice,
            item=item,
            coaching=CoachInput(default_next="continue_problem", just_started=True),
        )
        _save(db, run, "greet", {})
    return step


def _figure_need(asked: str, item) -> str:
    """这道题要画哪种图（验题员说的：none、question、solution、both）。

    照片里本来就有图的（孩子核对过“图里有什么”，figure_note）：不单独画一张题目图摆出来，学生看照片
    就行。两种都要的只要解答图；只要题目图的不画（回 none，调用方当作不要图）。
    用户定的（2026-12-15）。打字带来的、没有图的题照旧。
    """
    if not item.figure_note:
        return asked
    return {"both": "solution", "question": "none"}.get(asked, asked)


async def draw_own_question(runtime: Runtime, practice_id: int, item_id: int) -> None:
    """解题辅导：题解出来以后，后台给这道题画讲解用的图（见 drawing.for_own_question）。

    不放在流水线里：教练照常先开口，孩子照常能说话；画好了，图自己出现在对话框里。
    开头看一眼、最后写结果各用各的短会话，等模型的那一段不占数据库。
    """
    with runtime.db() as db:
        item = db.get(SessionItem, item_id)
        practice = db.get(PracticeSession, practice_id)
        if item is None or practice is None or (item.figures or {}).get("status") != "drawing":
            return
        pack = load_subject_pack(practice.subject)
        stem, figure_note = item.stem, item.figure_note
        steps, answer = list(item.solution_steps or []), item.final_answer or ""
        need, student_id = item.figures["need"], practice.student_id
    try:
        held, trouble = await drawing.for_own_question(
            runtime,
            pack,
            stem=stem,
            solution_steps=steps,
            final_answer=answer,
            need=need,
            figure_note=figure_note,
            student_id=student_id,
            session_id=practice_id,
        )
    except Exception as error:
        # 画图这一路出了没料到的错：“正在画”也得收掉，不然页面上一直写着“图正在画”
        # （真实模型上出过）。错误照旧往上抛，由 launch 那一层记进日志。
        with runtime.db() as db:
            item = db.get(SessionItem, item_id)
            if item is not None and (item.figures or {}).get("status") == "drawing":
                item.figures = {
                    **item.figures,
                    "status": "failed",
                    "why": f"画图的时候出了错：{type(error).__name__}"[:300],
                }
                db.commit()
        raise
    with runtime.db() as db:
        item = db.get(SessionItem, item_id)
        if item is None:
            return
        item.figures = (
            {
                "status": "ready",
                "need": held.need,
                "program": held.program.model_dump(),
                "shown": held.shown[:300],
                "steps": list(held.steps),
            }
            if held is not None
            else {"status": "failed", "need": need, "why": trouble[:300]}
        )
        db.commit()


# ---------- 批改 ----------


async def read_work(
    runtime: Runtime, db: Session, practice: PracticeSession, artifact: Artifact
) -> str:
    """请录入员把一张作答照片认成字（学生给你看做到一半的过程时用）。认不出返回空串。"""
    pack = load_subject_pack(practice.subject)
    outcome = await invoke(
        runtime.provider,
        work_reading_request(pack, images=[_image(runtime, artifact)]),
        student_id=practice.student_id,
        session_id=practice.id,
        log=runtime.log,
        fallback=work_reading_fallback(),
        sleep=runtime.sleep,
    )
    if outcome.used_fallback:
        return ""
    return "\n".join(line for line in outcome.finalise().lines if line.strip())


async def grade_submission(
    runtime: Runtime, db: Session, practice: PracticeSession, run: PipelineRun
) -> None:
    """批改一次提交。

    拍照的：录入员读一遍，批改员对着图逐步批，两个同时看图。批改说有看不清、或者两次读的对不上，
    就请学生确认转写（可以改），再按文字重批。打字的直接按文字批。
    context 里的 reopen 为真，是学生点了"读错了？"：跳过读图和第一次批改，直接确认转写再重批。
    """
    done = step_outputs(db, run)
    step = None
    context = run.context
    item = get_item(db, context["item_id"])
    artifact = db.get(Artifact, context["artifact_id"])
    pack = load_subject_pack(practice.subject)
    is_photo = artifact.kind == ArtifactKind.WORK_PHOTO
    reopen = bool(context.get("reopen"))
    image = _image(runtime, artifact) if is_photo else None
    lines: list[str] = []
    # 一道题挂着几个知识点（组合题）时，批改员给每一步标用到哪个知识点，错在哪一个头上才归得清
    # （见 _attempts）。只有一个知识点的照旧不用标。
    kps = [(kp_id, kb.kp_name(db, kp_id)) for kp_id in item.kp_ids]

    if not reopen:
        # 拍照交的，录入员和批改员同时看这张图：录入员只是认字，批改员要想很久，
        # 先读后批会白白多等录入员那几秒。录入员的读法要到批改之后才用（对一对、给孩子确认）。
        async def read_work() -> Outcome[TranscribedWork]:
            return await invoke(
                runtime.provider,
                work_reading_request(pack, images=[image]),
                student_id=practice.student_id,
                session_id=practice.id,
                log=runtime.log,
                fallback=work_reading_fallback(),
                sleep=runtime.sleep,
            )

        async def grade_work() -> Outcome[GradingResult]:
            request = (
                grading_request(
                    pack,
                    question=item.stem,
                    reference_solution=_reference(item),
                    images=[image],
                    kps=kps,
                )
                if is_photo
                else text_grading_request(
                    pack,
                    question=item.stem,
                    reference_solution=_reference(item),
                    steps_text=artifact.text,
                    kps=kps,
                )
            )
            return await invoke(
                runtime.provider,
                request,
                student_id=practice.student_id,
                session_id=practice.id,
                log=runtime.log,
                fallback=grading_fallback(),
                sleep=runtime.sleep,
            )

        wanted: list[tuple[str, Awaitable]] = []
        if is_photo and "read" not in done:
            wanted.append(("read", read_work()))
        if "grade" not in done:
            wanted.append(("grade", grade_work()))
        results = dict(
            zip(
                (name for name, _ in wanted),
                await asyncio.gather(*(job for _, job in wanted)),
                strict=True,
            )
        )
        if not is_photo:
            _skip(db, run, "read")
        elif "read" in results:
            reading = results["read"].finalise()
            done["read"] = _save(
                db, run, "read", {"lines": reading.lines, "unclear": reading.unclear}
            )
        if "grade" in results:
            outcome = results["grade"]
            verdict = check_grading(outcome.value, pack, kps=item.kp_ids)
            final = outcome.finalise(verdict.result, verdict.changes)
            done["grade"] = _save(
                db,
                run,
                "grade",
                {"result": final.model_dump(), "needs_confirmation": verdict.needs_confirmation},
            )
        first = GradingResult(**done["grade"]["result"])

    if "confirm" not in done:
        reason = ""
        if reopen:
            reason = "reopen"
            previous = GradingResult(**item.grading["result"]) if item.grading else None
            lines = [step.student_text for step in previous.steps] if previous else []
        elif is_photo:
            lines = done["read"]["lines"]
            grader_lines = [step.student_text for step in first.steps]
            if done["grade"]["needs_confirmation"] or done["read"]["unclear"]:
                reason = "unclear"
            elif not readings_agree(lines, grader_lines):
                reason = "disagree"
        if reason:
            lines = lines or [step.student_text for step in first.steps]
            _wait(
                db,
                practice,
                run,
                kind=ConfirmationKind.WORK_READ,
                payload={
                    "item_id": item.id,
                    "artifact_id": artifact.id,
                    "lines": lines,
                    "reason": reason,
                },
                item=item,
                note=ASK_TYPE if not lines else ASK_READ,
            )
            return None
        _skip(db, run, "confirm")
    resolution = done.get("confirm")

    if "regrade" not in done:
        if resolution is None:
            # 打字交的，或者照片读得一致又没有看不清：头一回的批改直接算数。
            done["regrade"] = _save(db, run, "regrade", done["grade"]["result"])
        elif resolution.get("status") == "rejected":
            item.status = ItemStatus.READY
            db.commit()
            _skip(db, run, "regrade")
            add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=REJECTED)
            return None
        else:
            outcome = await invoke(
                runtime.provider,
                text_grading_request(
                    pack,
                    question=item.stem,
                    reference_solution=_reference(item),
                    steps_text="\n".join(resolution["lines"]),
                    kps=kps,
                ),
                student_id=practice.student_id,
                session_id=practice.id,
                log=runtime.log,
                fallback=grading_fallback(),
                sleep=runtime.sleep,
            )
            verdict = check_grading(outcome.value, pack, kps=item.kp_ids)
            final = outcome.finalise(verdict.result, verdict.changes)
            done["regrade"] = _save(db, run, "regrade", final.model_dump())
    grading = GradingResult(**done["regrade"])

    if "apply" not in done:
        _apply_grading(db, practice, item, grading, pack, artifact_id=artifact.id, reopen=reopen)
        _save(db, run, "apply", {})

    if practice.mode == "diagnose":
        return moves_on()
    if "coach" not in done:
        step = await coach.turn(
            runtime,
            db,
            practice,
            item=item,
            coaching=CoachInput(
                default_next=_default_after_grading(
                    practice,
                    item,
                    grading,
                    helping=practice.mode == str(ItemSource.PHOTO),
                )
            ),
        )
        if step.held:
            # 教练急着换题，被关卡留下了（见 guards 的 reflect_hold）：摆一句，去留由他。
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=REFLECT_NOTE,
                meta={"reflect": True},
            )
        _save(db, run, "coach", {})
    return step


def prepare_steps(practice: PracticeSession) -> tuple[str, ...]:
    """出题这条流水线有哪几步。补漏诊断里教练不出声，出完题就完了。"""
    return DIAGNOSE_STEPS if practice.mode == "diagnose" else PREPARE_STEPS


def grade_steps(practice: PracticeSession) -> tuple[str, ...]:
    """批改这条流水线有哪几步。补漏诊断里交过就换下一个知识点，没有教练那一步。"""
    return DIAGNOSE_GRADE_STEPS if practice.mode == "diagnose" else GRADE_STEPS


def moves_on() -> CoachStep:
    """补漏诊断里一道题交过之后：教练不出声，直接换下一个知识点。换的动作由引擎做。"""
    return CoachStep(
        turn=CoachTurn(reply="", next_action=CoachAction.NEXT_PROBLEM),
        hint_level=0,
        used_fallback=False,
        changes=[],
    )


def _apply_grading(
    db: Session,
    practice: PracticeSession,
    item: SessionItem,
    grading: GradingResult,
    pack,
    *,
    artifact_id: int,
    reopen: bool,
) -> None:
    """批改结果记到这道题上。掌握度等到收尾时一起算，收尾之前"读错了？"还能改。"""
    # 补漏诊断一次就定：批改的话不劝学生再试。
    once = practice.mode == "diagnose"
    score = student_model.attempt_score(
        correct=grading.final_correct,
        hint_level=item.max_hint_level,
        viewed_solution=item.viewed_solution,
        attempt=item.attempts,
    )
    item.grading = {
        "result": grading.model_dump(),
        "score": score,
        "kp_ids": list(item.kp_ids),
        "tier": item.tier,
        "artifact_id": artifact_id,
    }
    item.solved = item.solved or grading.final_correct
    item.status = ItemStatus.GRADED
    db.commit()
    add_turn(
        db,
        practice,
        speaker=Speaker.SYSTEM,
        kind=TurnKind.GRADING,
        text=("重新看了一遍：" + result_line(grading, pack, once=once))
        if reopen
        else result_line(grading, pack, once=once),
        meta={"reopen": reopen},
    )
    if practice.mode == coach.MODE_MIX and not reopen:
        # 盲测：交了才说这道考的是什么。认没认出来，他自己一看就知道。
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=MIX_REVEAL_NOTE.format(
                names="、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids)
            ),
            meta={"reveal": True},
        )
    helping = practice.mode == str(ItemSource.PHOTO)
    if item.review_id is not None:
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=review_note(db, item, helping=helping),
        )
    elif helping:
        # 解题辅导：没能独立做出来的，现在就记进错题本。“再练一道类似的”等着用它，不等收尾。
        remember(db, practice, item)


# ---------- 收尾 ----------


# 收尾时说的最后一句：按这次会话是什么说。
CLOSING_NOTE = {
    "review": "今天的复习到这里，辛苦了。",
    "diagnose": "今天的诊断到这里，辛苦了。",
    str(ItemSource.PHOTO): "今天的辅导到这里，辛苦了。",
    str(ItemSource.PAPER): "今天的讲评到这里，辛苦了。",
}


async def wrap_up(
    runtime: Runtime, db: Session, practice: PracticeSession, run: PipelineRun
) -> None:
    """练习结束：记忆管理员写小结，过关后写进记忆，结算掌握度和档位，会话标成结束。"""
    done = step_outputs(db, run)
    student = db.get(Student, practice.student_id)
    pack = load_subject_pack(practice.subject)
    # 孩子带来求助的题，没能独立做出来的进错题本，过几天重做变式题。
    helping = practice.mode == str(ItemSource.PHOTO)

    if "transcript" not in done:
        done["transcript"] = _save(db, run, "transcript", _transcript(db, practice, pack))
    facts = done["transcript"]
    kp_ids: list[str] = facts["kp_ids"]

    if "summary" not in done:
        names = [(kp_id, kb.kp_name(db, kp_id)) for kp_id in kp_ids]
        fallback = summary_fallback(
            what_practised=facts["what_practised"],
            errors=[(error["kp_id"], error["error_type"]) for error in facts["errors"]],
        )
        # 先给他看已经知道的关于这个学生的事：意思一样的不再换个说法记一遍。
        # 第二个回来的是带了哪几条的编号：小结里说“和哪条是同一件事”“哪条已经好了”只能指这几条。
        shown, known_ids = memory.known(
            db, student_id=practice.student_id, subject=practice.subject, kp_ids=kp_ids
        )
        transcript = facts["text"] + shown
        outcome = await invoke(
            runtime.provider,
            summary_request(pack, transcript=transcript, knowledge_points=names),
            student_id=practice.student_id,
            session_id=practice.id,
            log=runtime.log,
            fallback=fallback,
            sleep=runtime.sleep,
        )
        checked, changes = check_summary(
            outcome.value,
            kp_ids=set(kp_ids),
            error_types=set(pack.error_type_ids()),
            error_kps=set(facts["error_kps"]),
            known=known_ids,
        )
        final: SessionSummary = outcome.finalise(checked, changes)
        done["summary"] = _save(db, run, "summary", final.model_dump())

    if "memory" not in done:
        notes = memory.add_from_summary(
            db,
            student_id=practice.student_id,
            session_id=practice.id,
            summary=SessionSummary(**done["summary"]),
            kp_ids=kp_ids,
            subject=practice.subject,
        )
        _save(db, run, "memory", {"notes": len(notes)})

    if "settle" not in done:
        caps = {kp_id: kb.tier_cap(db, kp_id, student.grade) for kp_id in kp_ids}
        moves = student_model.apply_session(
            db,
            student_id=practice.student_id,
            attempts=_attempts(db, practice),
            tier_caps=caps,
            session_id=practice.id,
        )
        recorded = (
            _record_mistakes(db, practice) if helping else _keep_practice_mistakes(db, practice)
        )
        output = {"moves": moves, "mistakes": recorded}
        if any(item.review_id is not None for item in items_of(db, practice)):
            # 讲评里、解题辅导里趁热做的变式题就是那次排着的复习：和错题复习一样，按表现算过没过。
            output["reviews"] = _settle_reviews(db, practice)
        if practice.mode == paper_review.MODE:
            # 讲评收尾：讲过的题在卷子上记成讲过，他当时怎么想的记在这道错题上。
            output["paper"] = paper_review.settle(db, practice)
        if practice.mode == "diagnose":
            # 补漏诊断收尾：按每道题的结果写一份报告，点名先补哪几个知识点。
            report = reports.build(db, student, practice)
            if report is not None:
                db.add(report)
                db.commit()
                db.refresh(report)
                output["report"] = report.id
        done["settle"] = _save(db, run, "settle", output)

    if "finish" not in done:
        practice.status = SessionStatus.ENDED
        practice.ended_at = utcnow()
        practice.end_reason = run.context.get("reason", "student")
        practice.elapsed_seconds = active_time.close(practice, now=practice.ended_at)
        practice.waiting_for = ""
        stats = dict(facts["stats"])
        if helping:
            stats["mistakes"] = done["settle"]["mistakes"]
        if "paper" in done["settle"]:
            stats["paper"] = done["settle"]["paper"]  # 讲评试卷：讲了几道、跳过几道
        practice.summary = {
            **done["summary"],
            "moves": done["settle"]["moves"],
            "stats": stats,
            # 只有补漏诊断有：收尾时写的那份报告。
            **({"report": done["settle"]["report"]} if "report" in done["settle"] else {}),
        }
        db.commit()
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.NOTE,
            text=CLOSING_NOTE.get(practice.mode, "今天的练习到这里，辛苦了。"),
        )
        # 这一天的练习告一段落：在那天的计划上打勾。
        settled = planning.settle_session(db, practice)
        _save(db, run, "finish", {"plan": settled.id if settled is not None else None})
    return None


def _record_mistakes(db: Session, practice: PracticeSession) -> int:
    """解题辅导收尾：没能独立做出来的题都进错题本。回的是这次一共有几道在错题本里。

    问完就记过的（看了解答的、批改出来没做对的）不记第二遍，只把后来才有的作答和批改补上。
    """
    kept = [remember(db, practice, item) for item in items_of(db, practice)]
    return sum(1 for mistake in kept if mistake is not None)


def keep_worthy(pack, item: SessionItem) -> bool:
    """练习里没做出来的一道题，值不值得进错题本、过几天换个样子再做。

    以前的规矩是“练习里的错题不进错题本”：练的是冲高找档位，高档位的题做不出来是意料之中。
    可是第 3 档（考试里的中档题）上暴露出来的概念不清、分类遗漏，同样是漏洞，错完就溜走了。
    现在的规矩：起步档和更低的题，没做出来都记；第 4 档以上只记没学会一类的（概念、策略、分类……），
    手误一类的和说不清的，那是冲高时正常会摔的跤，不记。复习题（它本来就是错题的变式）不在这里记。
    """
    if item.source == str(ItemSource.REVIEW) or item.paper_item_id is not None:
        return False
    grading = item.grading or {}
    if item.status not in (ItemStatus.GRADED, ItemStatus.SKIPPED) or not grading:
        return False
    if grading.get("score", 0) >= student_model.CLEAN_WIN:
        return False
    if item.tier <= student_model.START_TIER:
        return True
    kind = (grading.get("result") or {}).get("error_type") or ""
    return bool(kind) and kind != "other" and not pack.is_slip(kind)


def _keep_practice_mistakes(db: Session, practice: PracticeSession) -> int:
    """练习、盲测、补漏诊断收尾：值得记的错题进错题本，按错因排好复习。回的是这次记了几道。"""
    if practice.mode not in (str(ItemSource.COACH), coach.MODE_MIX, "diagnose"):
        return 0
    pack = load_subject_pack(practice.subject)
    kept = [
        remember(db, practice, item) for item in items_of(db, practice) if keep_worthy(pack, item)
    ]
    return sum(1 for mistake in kept if mistake is not None)


# 错题本里一道题是从哪来的：按这次练习是哪一种说。
ORIGIN_WORDS = {
    str(ItemSource.PHOTO): "解题辅导第 {at} 题",
    str(ItemSource.COACH): "练习第 {at} 题",
    coach.MODE_MIX: "盲测第 {at} 题",
    "diagnose": "补漏诊断第 {at} 题",
}


def remember(db: Session, practice: PracticeSession, item: SessionItem) -> Mistake | None:
    """解题辅导里的一道题没能独立做出来：记进错题本，排好五次复习。

    没交的、看了解答的、靠提示才做对的、做错的都算。独立做对的不记，作废的、题干是空的不记。
    同一道题（同一次辅导里的同一题）只记一次：已经记过的，把后来才有的作答和批改补上。
    """
    if item.review_id is not None or item.paper_item_id is not None:
        # 讲完趁热做的变式题、卷子上讲评的题不算：它们过没过按复习的口径结算。
        return None
    if item.status == ItemStatus.VOID or not item.stem:
        return None
    if (item.grading or {}).get("score", 0) >= student_model.CLEAN_WIN:
        return None
    grading = (item.grading or {}).get("result") or {}
    answer, photo = _answer_of(db, item)
    mistake = mistakes.of_item(db, item.id)
    if mistake is not None:
        # 看解答的那一刻就记下了，后来又交了一份、批改过：把作答和批改补上。
        if grading:
            mistake.error_type = grading.get("error_type") or mistake.error_type
            mistake.first_error_step = grading.get("first_error_step")
        if item.attempts:
            mistake.student_answer, mistake.photo_artifact_id = answer.strip(), photo
        db.commit()
        return mistake
    # 带图的题把图的说法跟题干记在一起，和卷子上录进来的一样：以后照着它出变式。
    mistake = mistakes.add(
        db,
        student_id=practice.student_id,
        subject=practice.subject,
        source="session_item",
        source_id=item.id,
        origin=ORIGIN_WORDS.get(practice.mode, "练习第 {at} 题").format(at=item.position),
        stem=item.stem + (f"\n（题目配图：{item.figure_note}）" if item.figure_note else ""),
        kp_ids=list(item.kp_ids),
        error_type=grading.get("error_type") or "",
        tier=item.tier,
        student_answer=answer,
        first_error_step=grading.get("first_error_step"),
        solution_steps=list(item.solution_steps),
        final_answer=item.final_answer,
        photo_artifact_id=photo,
    )
    # 记完就存盘：这一步是在学生看讲解的当场做的，接下来教练就要说话，它的调用日志走另一个连接。
    db.commit()
    return mistake


def _answer_of(db: Session, item: SessionItem) -> tuple[str, int | None]:
    """孩子最后交的那份作答：打字的就是文字，拍照的就是那张照片的编号。"""
    answer, photo = "", None
    for row in artifacts_of_item(db, item.id):
        if row.kind == ArtifactKind.WORK_PHOTO:
            answer, photo = "", row.id
        elif row.kind == ArtifactKind.ANSWER_TEXT:
            answer, photo = row.text, None
    return answer, photo


def _transcript(db: Session, practice: PracticeSession, pack) -> dict:
    """给记忆管理员看的会话记录：开头是系统记下的事实（数字以此为准），后面是过程。"""
    items = [item for item in items_of(db, practice) if item.status != ItemStatus.VOID]
    what: list[str] = []
    kp_ids: list[str] = []
    errors: list[dict] = []
    error_kps: list[str] = []  # 这次确实出过错的知识点：最后没做对的，和改对了的
    solved = 0
    lines = ["### 这次练习的基本情况（由系统记录，数字以此为准）"]
    explained: list[PaperItem] = []
    for item in items:
        if item.paper_item_id is not None:
            # 讲评试卷：卷子上的一道题。对错在入库的时候已经记过，这里不算“做对几题”。
            paper_item = db.get(PaperItem, item.paper_item_id)
            if paper_item is None:
                continue
            explained.append(paper_item)
            names = "、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids) or "没有标知识点"
            error = (
                f"，卷面上记的错因是{pack.error_type_name(paper_item.error_type)}"
                if paper_item.error_type
                else ""
            )
            skipped = "，这次他跳过了，没讲" if paper_review.outcome(db, item) == "skipped" else ""
            lines.append(
                f"- 第 {item.position} 题（讲评卷子第 {paper_item.number} 题，{names}）：卷面上"
                f"{MARK_WORDS.get(paper_item.mark, '没能判断对错')}{error}{skipped}"
            )
            for kp_id in item.kp_ids:
                if kp_id not in kp_ids:
                    kp_ids.append(kp_id)
                name = kb.kp_name(db, kp_id)
                if name not in what:
                    what.append(name)
            if paper_item.mark in ("wrong", "partial") and paper_item.error_type:
                errors.extend(
                    {"kp_id": kp_id, "error_type": paper_item.error_type} for kp_id in item.kp_ids
                )
                error_kps.extend(item.kp_ids)
            continue
        grading = item.grading
        correct = bool(grading and grading["result"]["final_correct"])
        solved += int(correct)
        detail = ""
        if grading and not correct:
            result = grading["result"]
            if unfinished(
                result["final_correct"],
                result.get("first_error_step"),
                [step.get("is_correct") for step in result.get("steps") or []],
            ):
                # 写出来的步骤都对、没有做到底：不是哪一步出错，不记错因。
                detail = "，写出来的步骤都对，没有做完"
            elif result.get("steps"):
                first = result.get("first_error_step") or result["steps"][0]["index"]
                error_type = result["error_type"]
                detail = f"，错因 {pack.error_type_name(error_type)}，第 {first} 步出错"
                errors.extend({"kp_id": kp_id, "error_type": error_type} for kp_id in item.kp_ids)
                error_kps.extend(item.kp_ids)
        elif correct and item.attempts > 1:
            # 第一次没做对，后来自己改对了：错在哪只有过程里看得到，这里说一声。
            detail = "，第一次没做对，后来自己改对了"
            error_kps.extend(item.kp_ids)
        if practice.mode == str(ItemSource.PHOTO) and item.source != str(ItemSource.REVIEW):
            # 解题辅导：怎么收场的也写上。记忆管理员据此写他卡在哪一步、
            # 哪种讲法之后他自己往下做了。
            ended = [f"点了 {item.max_hint_level} 级提示"] if item.max_hint_level else []
            if item.viewed_solution:
                ended.append("最后看了解答")
            if ended:
                detail += "，" + "，".join(ended)
        names = "、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids) or "没有标知识点"
        state = "做对了" if correct else ("没做对" if grading else "没有提交")
        # 复习题是以前做错的一道题的变式：告诉记忆管理员它从哪来。
        mistake = db.get(Mistake, item.mistake_id) if item.mistake_id else None
        source = f"，{mistake.origin} 的错题变式" if mistake is not None else ""
        # 热身题是隔太久没练的先修，不是今天的主菜：另记一笔，不算进“练了几题”里。
        warm = item.role == coach.WARM_ROLE and item.paper_item_id is None
        lines.append(
            f"- 第 {item.position} 题（第 {item.tier} 档，{names}{source}）"
            f"{'，热身题' if warm else ''}：{state}{detail}"
        )
        for kp_id in item.kp_ids:
            if kp_id not in kp_ids:
                kp_ids.append(kp_id)
            name = kb.kp_name(db, kp_id)
            if name not in what and not warm:
                what.append(name)
    own_items, own_solved = len(items) - len(explained), solved
    warmed = [item for item in items if item.role == coach.WARM_ROLE]
    own_items -= len(warmed)
    own_solved -= sum(
        1 for item in warmed if item.grading and item.grading["result"]["final_correct"]
    )
    if warmed:
        lines.insert(
            1,
            f"- 开头 {len(warmed)} 道是热身题：这几个知识点隔太久没练，先各做一道热身，"
            "不算今天的练习。",
        )
    if practice.mode == coach.MODE_MIX:
        lines.insert(
            2,
            "- 这是一次混合盲测：每道题考一个他练稳过的知识点，题卡上不写考哪个，"
            "练的是他自己认出该用学过的哪一样。没做对的，观察他是没认出考什么，还是认出来了做错。",
        )
    if practice.mode == str(ItemSource.PHOTO):
        # 解题辅导里趁热做的变式题另算一行，不混进“他带来问的题”里。
        variants = [item for item in items if item.review_id is not None]
        own_items -= len(variants)
        own_solved -= sum(
            1 for item in variants if item.grading and item.grading["result"]["final_correct"]
        )
    lines.insert(1, f"- 一共 {own_items} 题，做对 {own_solved} 题。")
    if practice.mode == str(ItemSource.PHOTO):
        lines.insert(
            2,
            "- 这是一次解题辅导：题都是学生自己带来、不会做的题，不是练习题。"
            "“没做对”“没有提交”说的就是他带着这个知识点的问题来的，不是他不肯做。"
            "观察写他在哪一步、哪种题上卡住，哪种讲法之后他自己往下做了"
            "（effective_explanations 是这里的重点）。学生状态那一行，没有可写的就留空。",
        )
    if explained:
        # 这是一次试卷讲评：卷子上没拿到分的题一道一道讲，讲过的题在“基本情况”里逐条列出。
        skipped = sum(
            1
            for item in items
            if item.paper_item_id and paper_review.outcome(db, item) == "skipped"
        )
        lines.insert(
            2,
            f"- 这是一次试卷讲评：讲了 {len(items) - skipped} 道卷面上的题"
            + (f"，其中 {skipped} 道他跳过了" if skipped else "")
            + "。每道题先请他说当时的思路，再指出错在哪一步、讲解、追问一句确认。"
            "有效讲法（effective_explanations）是这里的重点：哪种讲法他一听就懂。"
            "错因只用卷面上记着的，不要自己另判。",
        )
    reviewed = [item for item in items if item.review_id is not None and item.grading]
    reviews = {"passed": 0, "failed": 0}
    if reviewed:
        # 这是一次错题复习：每道题都是以前做错的题的变式。过没过关只有一处口径，在 mistakes 里。
        verdicts = [mistakes.review_verdict(item)[0] for item in reviewed]
        reviews = {"passed": sum(verdicts), "failed": len(verdicts) - sum(verdicts)}
        if practice.mode == str(ItemSource.PHOTO):
            lines.append(
                f"- 讲完趁热做的类似的题：交了 {len(reviewed)} 道，"
                f"自己做出来 {reviews['passed']} 道，没做出来 {reviews['failed']} 道。"
            )
        else:
            lines.append(
                f"- 这是一次错题复习：交了 {len(reviewed)} 道，过关 {reviews['passed']} 道，"
                f"没过关 {reviews['failed']} 道。没过关的过几天换个样子再做。"
            )
    checked = reports.judged(items) if practice.mode == "diagnose" else []
    if checked:
        # 这是一次补漏诊断：每个知识点一道题，稳不稳只有一处口径，在 reports 的补漏诊断那一段里。
        tally = Counter(row["status"] for row in checked)
        diagnosis_stats = {status: tally[status] for status in ("mastered", "shaky", "missing")}
        lines.append(
            f"- 这是一次补漏诊断：测了 {len(checked)} 个知识点，稳 {tally['mastered']} 个，"
            f"不稳 {tally['shaky']} 个，不会 {tally['missing']} 个。"
            "每个知识点只做一道题，交一次就定，不给提示。"
            "不会就空着交是这里的规矩，不是态度问题：不要写学生配合不配合、肯不肯动笔；"
            "学生状态那一行，没有可写的就留空。"
            "观察只记哪个知识点他自己做对了、哪个做到哪一步。"
        )
    lines.append("### 过程")
    who = {Speaker.STUDENT: "学生", Speaker.COACH: "教练", Speaker.SYSTEM: "系统"}
    lines += [f"{who[turn.speaker]}：{turn.text}" for turn in list_turns(db, practice)]
    return {
        "text": "\n".join(lines),
        "what_practised": what,
        "kp_ids": kp_ids,
        "errors": errors,
        "error_kps": list(dict.fromkeys(error_kps)),
        "stats": {
            "items": own_items,
            "solved": own_solved,
            "top_tier": _top_clean_tier(items),
            # 只有复习会话有：这次复习过关、没过关各几道。只有补漏诊断有：稳、不稳、不会各几个。
            **({"reviews": reviews} if reviewed else {}),
            **({"diagnosis": diagnosis_stats} if checked else {}),
        },
    }


def _attempts(db: Session, practice: PracticeSession) -> list[student_model.Attempt]:
    """这次会话里每一道批改过的题的最终得分。

    一道题挂着几个知识点（组合题）没做对时，不把 0 分平摊到每一个头上：
    批改员给每一步标了用到哪个知识点，
    第一个错步标的是哪一个，这一个记没做出来；错步之前标了别的知识点、而且都对的那几个，照算做对
    （它们那一段是真做对了）；标不出来、或者在错步之后才出现的，这一次不算它。
    一步都没标的，照老样子都记没做出来。
    """
    attempts: list[student_model.Attempt] = []
    for item in items_of(db, practice):
        if not item.grading or not item.grading["kp_ids"]:
            continue
        kp_ids = list(item.grading["kp_ids"])
        result = item.grading["result"]
        whole = student_model.Attempt(
            kp_ids=tuple(kp_ids), tier=item.grading["tier"], score=item.grading["score"]
        )
        if len(kp_ids) == 1 or result["final_correct"]:
            attempts.append(whole)
            continue
        steps = result.get("steps") or []
        first = result.get("first_error_step")
        blamed = next((step.get("kp_id") for step in steps if step.get("index") == first), "")
        if not blamed:
            attempts.append(whole)
            continue
        for kp_id in kp_ids:
            mine = [step for step in steps if step.get("kp_id") == kp_id]
            if kp_id == blamed:
                attempts.append(
                    student_model.Attempt(
                        kp_ids=(kp_id,), tier=item.grading["tier"], score=item.grading["score"]
                    )
                )
            elif mine and all(step.get("is_correct") for step in mine):
                # 它那一段做对了：这道题的档位它站得住。
                attempts.append(
                    student_model.Attempt(kp_ids=(kp_id,), tier=item.grading["tier"], score=1.0)
                )
    return attempts
