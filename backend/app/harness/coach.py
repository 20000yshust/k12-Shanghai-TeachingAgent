# 作者: Niles Yang，商用必究
"""教练的一轮：把该给它看的拼好，收回话和决定，过关卡，记进对话。执行决定是 sessions 的事。"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.roles import coach_request
from app.agents.schemas import CoachTurn, GradingResult
from app.db.models import (
    ItemSource,
    ItemStatus,
    Mistake,
    PaperItem,
    PipelineRun,
    PracticeSession,
    Question,
    SessionItem,
    Speaker,
    Student,
    TurnKind,
)
from app.grades import grade_label
from app.harness import drawing, guards, memory, mistakes, student_model
from app.harness.guards import check_coach_turn, coach_fallback, salvage_reply
from app.harness.invoke import Change, Runtime, invoke
from app.harness.papers import MARK_WORDS
from app.harness.store import (
    add_turn,
    focus_kps,
    list_turns,
    step_outputs,
    turns_of_item,
)
from app.harness.student_model import CLEAN_WIN
from app.kb import store as kb
from app.llm.types import Message
from app.packs import load_subject_pack, stage_for_grade

# 带多少轮最近的对话给教练。带多了贵，带少了接不上话。
HISTORY_TURNS = 8
# 独立做出第几档以上的题，先回顾一步再换题（见 REFLECTING）：
# 第 1 到 3 档的题做出得再多，也没什么可回头的。
REFLECT_TIER = 4
# 混合盲测的会话（见 sessions.Engine.begin）：几个知识点各出一道题，不亮考点。
MODE_MIX = "mix"
# 热身题在会话里的角色（SessionItem.role）：今天要练的知识点，它要先会的里面有隔太久没练的，
# 先各做一道。见 student_model.stale_prerequisites。
WARM_ROLE = "warm"

# 解题辅导：学生带一道自己不会做的题来。和练习不同，没有下一题，教练只顺着他的思路带。
HELPING = (
    "## 这次是怎么回事\n"
    "学生带了一道自己不会做的题来问你。这不是练习题：没有下一题，也不调难度，谈多久由他定。"
    "先问问他读到了哪些条件、试到了哪一步、卡在哪儿，再顺着他的思路往下带。"
    "提示和讲解都等他开口要。他做出来交给你，批改员会看；他想放弃，你尊重他。"
    "学习卡上写着他以前有没有带着这个知识点的问题来过、当时怎么收场的：来过，就换个讲法。"
)
# 同样是解题辅导，但验题员没能先解出来：没有核对过的答案，教练自己说的答案不算数。
HELPING_UNSOLVED = (
    "## 这次是怎么回事\n"
    "学生带了一道自己不会做的题来问你。这不是练习题：没有下一题，也不调难度，谈多久由他定。"
    "先问问他读到了哪些条件、试到了哪一步、卡在哪儿，再顺着他的思路往下带。"
    "验题员没能先解出这道题，所以没有核对过的参考解答：你自己想的时候要一步一步验算，格外小心。"
    "学生没有点“看解答”，就不要说出你算出的最终答案；他点了，可以讲你的解法，"
    "并提醒他这个答案没有经过核对，最好再和老师对一下。"
)
# 学生没交过就想跳过时，练习里说的话在解题辅导里不合适：那道题本来就是他带来的。
# 实在想停，页面上那个按钮叫“这道不做了，换一道”。
STAY_HELPING = "这道题先不放下。从你自己会的那一步开始试试；实在想停，点“这道不做了，换一道”也行。"
# 解题辅导里讲完趁热做的那道类似的题：是这道错题排着的第一次复习，不是到期的错题复习。
HELP_VARIANTING = (
    "## 这是刚讲过的那道题的变式题\n"
    "学生刚带着一道题来问，讲完了，系统趁热给他一道换个样子的题（下面那道原题就是他带来问的）。"
    "请他自己做：他没开口要，不要提示，也不要提刚才那道题是怎么做的；交过来之后按批改结果说。"
)
HELP_VARIANT_START = (
    "## 提示\n这是这道变式题的第一句话：一句话请他自己做完、交上来。不要讲从哪一步下手。"
)
# 错题复习：这道题是学生以前做错的一道题的变式。他做对了才算这次复习过关，靠提示做对的不算。
REVIEWING = (
    "## 这是一道错题复习\n"
    "这道题是学生以前做错的一道题的变式题：他独立做对了，这次复习才算过关，靠提示做对的不算。"
    "先让他自己做，不要一上来就讲他上次错在哪；他开口要提示了，再从他上次出错的地方往回带。"
    "他交过之后这次复习的结果就定了：答对了，夸一句或者点一句就换下一道，不要接着追问把这道题展开；"
    "没答对，先让他自己改一遍。到期的错题有好几道，要把它们做完。"
    "你不知道下一道是什么题，不要预告它考什么。"
)
REVIEW_START = (
    "## 提示\n这是一次错题复习的第一次说话。打个招呼，一句话说明这是以前做错的题换个样子再做，"
    "请学生开始。"
)
# 讲评试卷：这道题是考过的卷子上他没拿到分的一道题。讲解以录入时核对过的参考解答为准。
PAPER_REVIEWING = (
    "## 这是一次试卷讲评\n"
    "现在在讲一份考过的卷子，这是卷子上他没有拿到分的一道题。讲解以参考解答为准。\n"
    "一轮只说一件事，按这个顺序带：\n"
    "1. 先请他说说当时是怎么想的、做到哪一步。他还没开口之前不要讲，也不要点出他可能错在哪里。\n"
    "2. 指出错在哪一步。错因是系统按卷面记的，说事不说人。\n"
    "3. 从他会的那一步接着讲：为什么错，应该怎么想。可以说出最终答案，必须和参考解答一致。\n"
    "4. 追问一句，确认他真的懂了，比如换一个数让他答。\n"
    "5. 他说懂了、答对了：next_problem 换下一题。你觉得他得马上动手试一遍才踏实：try_variant。\n"
    "他说这道想跳过、不想听：照办，next_problem。\n"
    "讲完这道就没有这道了，不要预告下一道考什么。"
)
# 组合题：几个知识点串在一道题里。教练带的时候让他自己找“下一步用哪一个”，不替他拆题。
COMBINING = (
    "## 这是一道组合题\n"
    "这道题要把{names}串起来才做得出。他卡住时，先让他自己找下一步该用哪一个，"
    "不要把整道题拆成几步摆给他；他做对了，追问一句这几步是怎么连起来的。"
)
COMBO_START = (
    "## 提示\n这是今天的第一次说话，题目已经准备好了，是一道组合题。打个招呼，"
    "用一句话说这道题要把{names}串起来才做得出，请学生开始；不要讲该从哪一步下手。"
)
# 做对了较难的一题：先回顾一步再换题。解题四步（弄清题、拟计划、执行、回顾）里最后一步最涨能力，
# 以前是夸一句就换题，把它跳过去了。
REFLECTING = (
    "## 他做对了：先回顾一步\n"
    "这道题他独立做对了，而且有点难度。夸一句就换题，最涨能力的一步就跳过去了："
    "追问一句，只问一个——他是注意到哪个条件，才想到这样做的？还有没有别的路？"
    "他答了，点一句把方法说破（“对，看到中点就想到中位线，这是个破题信号”），然后换下一题。"
    "这道题用到哪种思想方法，下面写着：说破的时候点出它的名字，他这一种做得不稳的就多问一句"
    "“你是怎么想到用它的”。\n"
    "这一轮不要换题：问他，等他答。他要是说不想说、要下一题，照他。"
)
# 回顾过了一轮：方法说破了，换下一题，不接着展开。
REFLECTED = (
    "## 回顾过了\n"
    "这道题的回顾做过一轮了，他说了他的想法。他还有问题就接着答；没有就换下一题，不要接着展开。"
)
# 盲测：这一组题各考一个知识点，不告诉他考哪个。练的就是自己判断该用学过的哪一样。
MIXING = (
    "## 这是一次盲测\n"
    "这一组题各考一个知识点，题卡上不写考哪个：练的就是他自己判断该用学过的哪一样。"
    "他交了之后，系统会把这道题考的是什么摆出来。在那之前不要说出这道题考哪个知识点，"
    "也不要预告下一道考什么；他卡住了，问“你注意到哪些条件？这让你想到学过的什么？”，不点破。\n"
    "他交了之后：先请他说说他是怎么判断该用哪一样的，再说批改结果。"
)
MIX_START = (
    "## 提示\n这是今天的第一次说话，题目已经准备好了。打个招呼，请学生开始；"
    "不要说这道题考哪个知识点。"
)
# 热身题：不是今天的主菜，是隔太久没练的先修。说一句就换，不展开。
WARMING = (
    "## 这是一道热身题\n"
    "这一道不是今天的主菜：学生隔了些日子没练这个知识点，先做一道热热身，接下来才练今天的。"
    "一句话请他开始就好；做对了夸一句就换，做错了点一句让他自己改，不展开。"
)
# 讲评试卷时插进来的一道变式题：做完回到卷子上。
IN_PAPER = "\n\n这是讲评试卷时插进来的一道变式题：做完就回到卷子上讲下一道。"
NO_CHECKED_SOLUTION = (
    "这道题没有核对过的参考解答。你自己讲的时候要一步一步验算，讲完提醒他和老师对一下。"
)
PAPER_START = (
    "## 提示\n这是这道题的第一句话。按讲评的顺序，先请他说说当时是怎么想的。"
    "这一句里不要点出他可能错在哪里：先听他说。说这道题时用它在卷子上的题号。"
)


# 课外探索：学生带着一个好奇的问题来聊。没有题，不练掌握度。
EXPLORING = (
    "## 这次是怎么回事\n"
    "这是一次课外探索：学生带着一个自己好奇的问题来聊。这里没有题目，不练掌握度，也不调难度。\n"
    "顺着他的好奇往下带：先弄清他想知道什么；他说的有道理，就往深处追问一句；"
    "他说错了，举一个反例让他自己看出问题；能动手试的（算一算、画一画、查一查），"
    "让他自己试。一轮只说一件事。\n"
    "难度贴着他现在的水平：用他学过的东西讲，不用他还没学到的名词，非用不可就先用一句话解释。\n"
    "说到历史、人物、年代、现实世界里的事，要在 claims 里一句一条列出来，系统核对过才给他看；"
    "纯逻辑的推导和你问他的问题不用列。拿不准的事实不要说。\n"
    "系统给了可以提的材料，就顺口提一句，想不想看由他定；没有材料就说库里暂时没有，不要自己编链接。\n"
    "他说不聊了、想结束了：end_session。"
)
EXPLORE_START = (
    "## 提示\n这是这次探索的第一句话。先接住他的好奇，用自己的话复述一下他想知道什么，"
    "再问一个小问题，或者请他先猜一猜。"
)


# 学生给你看做到一半的过程，或者问你一句。不是交作业：没有批改，不算一次作答。
DRAFT_LOOK = (
    "## 学生给你看的过程\n"
    "他刚发来的是做到一半的过程，或者问你的一句：这不是交作业，没有批改。只看他写了的部分："
    "写对的肯定一句；写错的指出是哪一步、错在哪，让他自己改；他没写到的地方不说，也不替他往下做。"
    "他问下一步怎么办：顺着他的思路点一句（问一个问题、指一个方向），不讲完，更不说答案。"
    "他要是说自己做完了，请他点“交给教练”。"
)
DRAFT_UNREAD = (
    "## 学生给你看的过程\n"
    "他发来一张照片，可是没认出上面写的字。请他重拍一张清楚一点的（光线足、拍全、别拍到阴影），"
    "或者把过程打出来。这一轮不要猜他写了什么。"
)


def talked(db: Session, item: SessionItem) -> bool:
    """讲评一道题时，学生说过自己的思路没有。只说了“下一题”“跳过”的不算。"""
    return any(
        turn.speaker == Speaker.STUDENT
        and turn.kind == TurnKind.MESSAGE
        and not guards.wants_skip(turn.text)
        for turn in turns_of_item(db, item.id)
    )


def _last_student_words(db: Session, item: SessionItem) -> str:
    """这道题上学生说的最后一句话。换了一道题，上一道题上说的就不算了。"""
    return next(
        (
            turn.text
            for turn in reversed(turns_of_item(db, item.id))
            if turn.speaker == Speaker.STUDENT and turn.kind == TurnKind.MESSAGE
        ),
        "",
    )


def _paper_brief(db: Session, item: SessionItem, pack) -> str:
    """讲评时教练额外知道的：他在卷面上怎么写的、老师怎么批的、讲到哪了。"""
    paper_item = db.get(PaperItem, item.paper_item_id or 0)
    if paper_item is None:
        return PAPER_REVIEWING
    lines = [PAPER_REVIEWING]
    answer = " ".join(paper_item.student_answer.split())
    lines.append(f"### 他在卷面上写的\n{answer or '（没写）'}")
    facts = [MARK_WORDS.get(paper_item.mark, "没能判断对错")]
    if paper_item.score_full is not None:
        got = paper_item.score_got if paper_item.score_got is not None else "？"
        facts.append(f"得 {got} 分，满分 {paper_item.score_full:g} 分")
    if paper_item.teacher_comment:
        facts.append(f"老师写的：{paper_item.teacher_comment}")
    if paper_item.error_type:
        step = f"，第 {paper_item.first_error_step} 步出错" if paper_item.first_error_step else ""
        facts.append(f"错因{pack.error_type_name(paper_item.error_type)}{step}")
    lines.append("### 卷面上的情况（家长核对过的）\n" + "；".join(facts))
    if talked(db, item):
        rounds = sum(1 for turn in turns_of_item(db, item.id) if turn.speaker == Speaker.COACH)
        lines.append(f"### 讲到哪了\n他已经说过当时的思路，这道题上你说了 {rounds} 轮。")
    else:
        lines.append("### 讲到哪了\n他还没说过当时的思路：这一轮先问，不要讲。")
    if not item.solution_steps:
        lines.append(NO_CHECKED_SOLUTION)
    return "\n".join(lines)


def _method_brief(db: Session, item: SessionItem, pack, *, student_id: int, subject: str) -> str:
    """这道题用到哪一两种思想方法（出题的时候定下的，见 packs.methods_of），他在这一种上练得怎么样。

    跨章的那一层：知识点是一道题的内容，思想方法（分类讨论、数形结合……）是跨章通用的打法。
    他做得不稳的那几种点出来，教练在回顾那一步会问到它（见 REFLECTING）。题上没记方法的不说。
    """
    question = db.get(Question, item.question_id) if item.question_id else None
    ids = list((question.methods if question is not None else None) or [])
    if not ids:
        return ""
    stories = student_model.method_stats(db, student_id=student_id, subject=subject)
    weak = {story.method_id for story in student_model.weak_methods(stories)}
    lines = []
    for method_id in ids:
        name = pack.method_name(method_id)
        watched = (
            "：他这一种做得不稳，做对以后回顾那一步，问他怎么想到用它的"
            if method_id in weak
            else ""
        )
        lines.append(f"- {name}{watched}")
    return (
        "## 这道题用到的思想方法\n"
        + "\n".join(lines)
        + "\n知识点是这道题的内容，思想方法是跨章通用的打法。"
        "他答了“哪个条件让你想到这样做”，点破的时候把方法的名字说出来。"
    )


def _review_brief(db: Session, item: SessionItem, pack, *, helping: bool = False) -> str:
    """教练在复习里额外知道的：学生上次做错的是哪道题、错在哪一步、当时怎么写的。

    helping 是解题辅导里趁热做的那道：不是到期的复习，开头和批改之后的说法都换成辅导的口径。
    """
    mistake = db.get(Mistake, item.mistake_id)
    if mistake is None:
        return HELP_VARIANTING if helping else REVIEWING
    lines = [
        HELP_VARIANTING if helping else REVIEWING,
        f"### 他上次做错的题（{mistake.origin}）\n{mistake.stem}",
    ]
    if mistake.error_type:
        where = f"，第 {mistake.first_error_step} 步出错" if mistake.first_error_step else ""
        lines.append(f"当时的错因：{pack.error_type_name(mistake.error_type)}{where}。")
    lines.append(
        f"他当时的作答：{mistake.student_answer}"
        if mistake.student_answer
        else "他当时没有做出来。"
    )
    if item.grading:
        # 过没过关由系统的口径定（靠提示做对的、改对的都不算），学生已经被告知了：
        # 教练照着说，别自相矛盾。
        ok, why = mistakes.review_verdict(item)
        if helping:
            lines.append(
                "系统已经判定：这道类似的题他自己做出来了。"
                if ok
                else f"系统已经判定：这道类似的题他还没做出来（{why}），"
                "学生已经知道明天换个样子再来一遍。说句鼓励的就行，不要说他会了。"
            )
        else:
            lines.append(
                "系统已经判定：这次复习过关。"
                if ok
                else f"系统已经判定：这次复习还不算过关（{why}），"
                "学生已经知道明天换个样子再做一遍。说句鼓励的就行，不要说这次过关了。"
            )
    return "\n".join(lines)


def _unsolved_reason(db: Session, practice: PracticeSession, item: SessionItem) -> str:
    """验题员没能先解出这道题时它说的原因：读题那条流水线里记着，之后的每一轮都带给教练。

    多半是题目没拍全、缺图或者有歧义。教练知道了，才能问学生补上缺的条件，而不是硬讲。
    """
    runs = db.scalars(
        select(PipelineRun)
        .where(PipelineRun.session_id == practice.id, PipelineRun.kind == "read_own_question")
        .order_by(PipelineRun.id.desc())
    ).all()
    for run in runs:
        if (run.context or {}).get("item_id") != item.id:
            continue
        solved = step_outputs(db, run).get("solve") or {}
        return "" if solved.get("ok", True) else str(solved.get("first") or "")
    return ""


DEFAULT_NEXT = {
    "continue_problem": "continue_problem：让学生继续当前题目。",
    "give_hint": "give_hint：学生点了提示，按他点的等级给。",
    "next_problem": "next_problem：这道题已经处理完，可以换下一题。",
    "step_up": "next_problem：学生独立做对了，系统会把下一题调难一档。夸一句就换题，不用多讲。",
    # 做对了较难的一题：先回顾一步（见 REFLECTING）。这一轮留在题上，问一句。
    "reflect": (
        "continue_problem：学生独立做出了较难的一题。先别换题，追问一句他是怎么想到的"
        "（见上面“先回顾一步”），等他答。"
    ),
    "reflect_wrap": (
        "next_problem：回顾做过了，换下一题。把他的说法点一句，不多讲；系统会把下一题调难一档。"
    ),
    # 错题复习里交过之后，这次算过关还是没过关系统已经告诉学生了。
    "explore": "continue_problem：接着聊这个话题，一次只追问一个问题。他说不聊了就 end_session。",
    "review_done": (
        "next_problem：这道复习题做完了，结果系统已经告诉学生了。说一句就换下一道，不用追问。"
    ),
    # 解题辅导里这道题问完了：没有下一题，也不升档，接下来的去处由系统摆在页面上。
    # 趁热再练一道类似的要不要，由学生自己点那个按钮；教练不替他定，系统也不提前备题。
    "helped_done": (
        "这道题问完了（他做对了，或者看过了解答）。他还有哪里没懂就接着答：continue_problem。"
        "他说懂了、问完了：next_problem。接下来做什么，页面上有按钮，由他自己点，你不用替他定。"
    ),
    "helped_variant_done": (
        "这道类似的题做完了，结果系统已经告诉学生了。说一句就停，不用追问；他说好了：next_problem。"
    ),
}


@dataclass(frozen=True)
class CoachInput:
    """这一轮教练额外要知道的事。"""

    requested_hint_level: int = 0  # 学生这轮点的提示等级，0 表示没点
    default_next: str = "continue_problem"
    just_started: bool = False  # 这是一次练习的第一次说话
    unsolved: str = ""  # 验题员没能先解出这道题时，它说的原因
    draft: bool = False  # 学生这一轮是给你看做到一半的过程，或者问你一句：不是交作业
    unread: bool = False  # 他发来的是照片，可是没认出上面写的字
    reflect: str = ""  # ask 刚独立做出较难的一题，先回顾一步；wrap 回顾过了，换下一题
    blind: bool = False  # 盲测：这道题考哪个知识点，他交之前不说


def finished(item: SessionItem) -> bool:
    """解题辅导里这道题到这里为止了。

    他自己带来的题：做对了，或者看过解答。看过解答的题不可能再算独立做对，会进错题本。
    讲完趁热做的那道类似的题：交过一次就算，对错都往下走。
    """
    if item.source == str(ItemSource.REVIEW):
        return item.status == ItemStatus.GRADED
    result = (item.grading or {}).get("result") or {}
    return bool(result.get("final_correct")) or item.viewed_solution


@dataclass(frozen=True)
class CoachStep:
    """教练这一轮的最终结果。"""

    turn: CoachTurn
    hint_level: int
    used_fallback: bool
    changes: list[Change]
    # 教练急着换题、被留着回顾一步了：引擎接着摆一句“回顾一下再走”的提示。
    held: bool = False


def context(
    db: Session,
    *,
    student_id: int,
    item: SessionItem | None,
    coaching: CoachInput,
    subject: str = "math",
    grade: int = 0,
    helping: bool = False,
    in_paper: bool = False,
    combining: bool = False,
    brief: str = "",
) -> str:
    """教练这一轮看到的局面。

    参考解答只出现在这里：它给教练看，教练不能泄露给学生（有把关守着）。
    brief 是另一种局面的说明（课外探索）：给了它，就不说“当前题目”了。
    combining 是组合题练习：题目要把几个知识点串起来，带法和单独练一个不一样。
    """
    pack = load_subject_pack(subject)
    names = {kp_id: kb.kp_name(db, kp_id) for kp_id in (item.kp_ids if item else [])}
    sections = [
        memory.learning_card(
            db,
            student_id=student_id,
            kp_names=names,
            question=item.stem if item else "",
            subject=subject,
            # 手上这道题是“正在问”，不算“以前问过”。
            skip_item=item.id if item else 0,
        )
    ]
    if brief:
        sections.append(brief)
    elif item is None or item.status in (
        ItemStatus.PREPARING,
        ItemStatus.CONFIRMING,
        ItemStatus.VOID,
    ):
        sections.append("## 当前题目\n还没有题目。")
    else:
        kps = f"，{('、'.join(names.values()))}" if names else ""
        stem = item.stem + (f"\n（题目配图：{item.figure_note}）" if item.figure_note else "")
        tier = f"第 {item.tier} 档 {pack.tier_name(item.tier)}"
        # 讲评时说卷子上的题号：会话里的序号和它对不上，说错了孩子会找错题。
        paper_item = db.get(PaperItem, item.paper_item_id or 0)
        where = (
            f"卷子第 {paper_item.number} 题" if paper_item is not None else f"第 {item.position} 题"
        )
        sections.append(f"## 当前题目（{where}，{tier}{kps}）\n{stem}")
        if combining and len(names) > 1:
            sections.append(COMBINING.format(names=_quoted(names.values())))
        if item.role == WARM_ROLE:
            sections.append(WARMING)
        # 盲测里没交之前不说：思想方法的名字会漏出这道题考什么。
        if not (coaching.blind and item.attempts == 0):
            if methods := _method_brief(db, item, pack, student_id=student_id, subject=subject):
                sections.append(methods)
        if item.solution_steps:
            steps = "\n".join(
                f"{number}. {step}" for number, step in enumerate(item.solution_steps, 1)
            )
            answer = f"\n最终答案：{item.final_answer}" if item.final_answer else ""
            idea = f"关键思路：{item.key_idea}\n" if item.key_idea else ""
            how = "录入时核对过的，讲评以它为准" if item.paper_item_id else "只给你看，不要泄露"
            sections.append(f"## 参考解答（{how}）\n{idea}{steps}{answer}")
        if item.paper_item_id:
            sections.append(_paper_brief(db, item, pack))
        else:
            sections.append("## 学生现在的进展\n" + _progress(item, pack, db, grade))
            if held := drawing.of_item(db, item):
                sections.append(_figure_brief(item, held))
        if item.source == str(ItemSource.REVIEW) and item.mistake_id:
            sections.append(
                _review_brief(db, item, pack, helping=helping) + (IN_PAPER if in_paper else "")
            )
    if helping and not (item is not None and item.source == str(ItemSource.REVIEW)):
        if item is not None and item.solution_steps:
            sections.append(HELPING)
        else:
            sections.append(
                HELPING_UNSOLVED
                + (f"\n验题员说的是：{coaching.unsolved}" if coaching.unsolved else "")
            )
    if coaching.draft:
        sections.append(DRAFT_UNREAD if coaching.unread else DRAFT_LOOK)
    if coaching.reflect:
        sections.append(REFLECTING if coaching.reflect == "ask" else REFLECTED)
    if coaching.blind:
        sections.append(MIXING)
    sections.append(
        "## 默认下一步\n"
        + DEFAULT_NEXT.get(coaching.default_next, DEFAULT_NEXT["continue_problem"])
    )
    if coaching.just_started:
        # 解题辅导里趁热做的那道变式题也在“复习题”里：它开头的说法和到期的复习不一样。
        variant = item is not None and item.source == str(ItemSource.REVIEW)
        sections.append(
            HELP_VARIANT_START
            if helping and variant
            else "## 提示\n这是今天的第一次说话。先打个招呼，请学生说说：这道题他读到了哪些条件，"
            "试到了哪一步，卡在哪儿。"
            if helping
            else REVIEW_START
            if variant
            else PAPER_START
            if item is not None and item.paper_item_id
            else COMBO_START.format(names=_quoted(names.values()))
            if combining and len(names) > 1
            else MIX_START
            if coaching.blind
            else "## 提示\n这是今天的第一次说话，题目已经准备好了。打个招呼，请学生开始。"
        )
    return "\n\n".join(sections)


def _figure_brief(item: SessionItem, held: drawing.Held) -> str:
    """这道题配了图：告诉教练题目图里画了什么、解答图分几步、学生现在看到第几步。

    教练看不到图，只看得到这份文字清单；讲的时候让它指着图说（“看图里那条虚线”）。
    """
    # 题目图摆在哪：题库的题在题目卡上、题目下面；学生自己带来的题（解题辅导）在对话里。
    if held.need in ("question", "both"):
        seat = "题目卡上、题目下面" if item.question_id else "对话里、教练第一句话的下面"
        where = f"题目图在{seat}，解答图跟着提示一级一级画出来"
    elif item.figure_note:
        # 照片里本来就有图的：不单独另画题目图，学生看照片（见 pipelines._figure_need）。
        where = "题目原来的图在学生拍的照片里，应用没有单独另画；解答图跟着提示一级一级画出来"
    else:
        where = "题目不带图；解答图跟着提示一级一级画出来"
    lines = [
        "## 这道题配的图",
        f"应用给这道题画了图，学生在对话里看得到（{where}），你看不到。"
        "下面是图的文字清单。讲的时候可以让他看着图说。",
    ]
    if held.need in ("question", "both"):
        lines.append(f"题目图画了：{held.shown}")
    if held.steps:
        shown = drawing.shown_steps(item.max_hint_level, len(held.steps))
        whole = "；".join(f"{at}. {why}" for at, why in enumerate(held.steps, 1))
        if item.viewed_solution:
            lines.append(f"他看过解答了，参考解答里带着完整的图。全图的步骤是：{whole}。")
        else:
            now = (
                "图上还没有加线，你这句话下面还没有图"
                if shown == 0
                else "图上画到第 " + str(shown) + " 步，你这句话下面就摆着这张图"
            )
            lines.append(
                f"解答图跟着提示一级一级画，摆在对话里：你给提示的话下面，紧跟着一张画到那一步的图，"
                f"这一步刚加的线最深。全图的步骤是：{whole}。\n"
                f"他现在点到第 {item.max_hint_level} 级提示，{now}。"
                "给提示时只说图上已经画出来的这几步，不要说到后面的；"
                "说到作图就照这几步的说法讲，让他看你这句话下面的图。"
            )
    return "\n".join(lines)


def _quoted(names: Iterable[str]) -> str:
    """「一次函数」「二元一次方程组」：说给学生听的几个知识点。"""
    return "".join(f"「{name}」" for name in names)


def _progress(item: SessionItem, pack, db: Session, grade: int) -> str:
    """学生现在的进展。"""
    lines = []
    if len(item.kp_ids) > 1:
        # 组合题：最高练到第几档，看这几个里年级要求最高的那一个（和引擎里算的一样）。
        cap = max(kb.tier_cap(db, kp_id, grade) or pack.top_tier for kp_id in item.kp_ids)
        where = f"这几个知识点组合起来，最高练到第 {cap} 档。"
    else:
        cap = max((kb.tier_cap(db, kp_id, grade) or 0 for kp_id in item.kp_ids), default=0)
        where = f"这个知识点在这个年级最高练到第 {cap} 档。" if cap else ""
    lines.append(f"- 这道题是第 {item.tier} 档（{pack.tier_name(item.tier)}）。{where}")
    if item.attempts:
        lines.append(f"- 这题提交过 {item.attempts} 次。")
    if item.grading:
        result = GradingResult(**item.grading["result"])
        if result.final_correct:
            clean = item.grading.get("score", 0) >= CLEAN_WIN
            lines.append("- 最近一次批改：做对了。" + ("" if clean else "（靠提示做对的）"))
        elif result.steps:
            if result.first_error_step is None and all(step.is_correct for step in result.steps):
                # 做到一半就交上来了：写出来的都对，不能说他哪一步错了。
                lines.append("- 最近一次批改：写出来的步骤都对，只是还没做完。请他接着往下做。")
            else:
                first = result.first_error_step or result.steps[0].index
                name = pack.error_type_name(result.error_type)
                lines.append(f"- 最近一次批改：没有全对，第 {first} 步先出了问题（{name}）。")
        else:
            lines.append("- 最近一次批改：没能批改。")
        detail = [
            f"  - 第 {step.index} 步「{step.student_text}」："
            + ("对" if step.is_correct else "错" + (f"，{step.issue}" if step.issue else ""))
            for step in result.steps
        ]
        if detail:
            lines.append("- 批改员的逐步判定：\n" + "\n".join(detail))
    if item.max_hint_level:
        lines.append(f"- 学生点过的提示等级：{item.max_hint_level}。")
    else:
        lines.append("- 学生没有点过提示。")
    lines.append("- 已经看过解答。" if item.viewed_solution else "- 没有看解答。")
    return "\n".join(lines)


def history(db: Session, practice: PracticeSession) -> list[Message]:
    """最近的几轮对话：学生说的话和教练说的话。系统提示不进对话历史。

    学生刚说的那句就在这里的末尾，所以不再往局面里重复一遍。
    """
    turns = [
        turn
        for turn in list_turns(db, practice)
        if turn.speaker in (Speaker.STUDENT, Speaker.COACH)
        and turn.kind in (TurnKind.MESSAGE, TurnKind.HINT)
    ]
    role = {Speaker.STUDENT: "user", Speaker.COACH: "assistant"}
    return [{"role": role[turn.speaker], "content": turn.text} for turn in turns[-HISTORY_TURNS:]]


def _coach_turn_count(db: Session, practice: PracticeSession) -> int:
    return sum(
        1
        for turn in list_turns(db, practice)
        if turn.speaker == Speaker.COACH and turn.kind != TurnKind.NOTE
    )


async def turn(
    runtime: Runtime,
    db: Session,
    practice: PracticeSession,
    *,
    item: SessionItem | None,
    coaching: CoachInput | None = None,
    brief: str = "",
    exploring: bool = False,
    polish: Callable[[CoachTurn], Awaitable[tuple[CoachTurn, list[Change]]]] | None = None,
) -> CoachStep:
    """教练说一轮：学习卡、题目、进展、最近的对话一起给它，收回话和决定，过关卡，记进对话。

    polish 是过关之后、记进对话之前的一道工序（课外探索里是核对事实）：可以把话再改一遍。
    """
    coaching = coaching or CoachInput()
    student = db.get(Student, practice.student_id)
    helping = practice.mode == str(ItemSource.PHOTO)
    over = helping and item is not None and finished(item)
    if helping and item is not None and not item.solution_steps and not coaching.unsolved:
        coaching = replace(coaching, unsolved=_unsolved_reason(db, practice, item))
    if over and coaching.default_next == "continue_problem":
        # 解题辅导里这道题问完了：没有“继续当前题目”这一说，默认下一步换成问完之后的去处。
        coaching = replace(
            coaching,
            default_next="helped_variant_done" if item.review_id is not None else "helped_done",
        )
    pack = load_subject_pack(practice.subject)
    last = _last_student_words(db, item) if item is not None else ""
    if item is not None and not over:
        if practice.mode == MODE_MIX:
            # 盲测：他交过之前不说考什么；交了以后，后面的话照常说。
            coaching = replace(coaching, blind=item.attempts == 0)
        if worth_reflecting(practice, item):
            # 独立做出了较难的一题：回顾过一轮没有，看他做对以后开没开口。
            coaching = replace(coaching, reflect="ask" if not _reflected(db, item) else "wrap")
    request = coach_request(
        pack,
        stage_for_grade(student.grade),
        coach_name=student.coach_name,
        student_name=student.nickname or student.name,
        grade_label=grade_label(student.grade),
        context=context(
            db,
            student_id=practice.student_id,
            item=item,
            coaching=coaching,
            subject=practice.subject,
            grade=student.grade,
            helping=practice.mode == str(ItemSource.PHOTO),
            in_paper=practice.mode == str(ItemSource.PAPER),
            combining=practice.mode == str(ItemSource.COACH) and len(focus_kps(practice)) > 1,
            brief=brief,
        ),
        history=history(db, practice),
    )
    outcome = await invoke(
        runtime.provider,
        request,
        student_id=practice.student_id,
        session_id=practice.id,
        log=runtime.log,
        fallback=coach_fallback(),
        sleep=runtime.sleep,
        # 学生做对之后，教练常常只顾着夸人，忘了写成 JSON。话是好话，别换成兜底话术。
        salvage=lambda failure: salvage_reply(failure, default_next=coaching.default_next),
    )
    rules = _review_rules(db, item, stated=outcome.value.stated_answer)
    if item is not None and (helping or coaching.draft) and "recent" not in rules:
        # 解题辅导里、学生给你看做到一半的过程时：他刚写过的那一步，教练可以确认一句。
        rules["recent"] = _last_student_words(db, item)
    if over and item.source == str(ItemSource.PHOTO):
        # 这道题问完了：学生说问完了就换。“再练一道类似的”只认学生在页面上点，教练提了也不做。
        rules.update(skip_allowed=True, student_skips=guards.wants_skip(rules["recent"]))
    if coaching.reflect == "ask" and guards.wants_skip(last):
        # 刚做对，他不想回顾、要下一题：照他。
        rules.update(skip_allowed=True, student_skips=True)
    verdict = check_coach_turn(
        outcome.value,
        final_answer=item.final_answer if item else "",
        solution_steps=item.solution_steps if item else (),
        requested_hint_level=coaching.requested_hint_level,
        view_solution=bool(item and item.viewed_solution),
        turn_index=_coach_turn_count(db, practice),
        # 没有题的时候（上一道出坏了）换题是对的，所以只看"有题但没交过"。
        unattempted=bool(item and item.attempts == 0),
        # 学生自己已经做对了，教练可以和他讨论答案。
        solved=bool(item and item.grading and item.grading["result"].get("final_correct")),
        stay_text=(STAY_HELPING if helping else guards.STAY),
        exploring=exploring,
        helping=helping,
        reflect=coaching.reflect,
        secrets=_secrets(db, item) if coaching.blind else (),
        **rules,
    )
    final_turn, changes = verdict.turn, list(verdict.changes)
    if polish is not None:
        final_turn, extra = await polish(verdict.turn)
        changes += extra
    final = outcome.finalise(final_turn, changes)
    add_turn(
        db,
        practice,
        speaker=Speaker.COACH,
        kind=TurnKind.HINT if verdict.hint_level else TurnKind.MESSAGE,
        text=final.reply,
        meta={
            "action": str(final.next_action),
            "target": final.target,
            "hint_level": verdict.hint_level,
            "changed": [change.rule for change in verdict.changes],
            "fallback": outcome.used_fallback,
        },
    )
    if any(change.rule == "answer_mismatch" for change in verdict.changes) and item is not None:
        # 讲错了：那句没放出来。把核对过的参考解答直接摆给他看，别让他记错的。
        item.viewed_solution = True
        add_turn(
            db,
            practice,
            speaker=Speaker.SYSTEM,
            kind=TurnKind.SOLUTION,
            text=_reference_solution(item),
            meta={"why": "answer_mismatch"},
        )
    held = any(change.rule == "reflect_hold" for change in verdict.changes)
    return CoachStep(final, verdict.hint_level, outcome.used_fallback, verdict.changes, held)


def worth_reflecting(practice: PracticeSession, item: SessionItem) -> bool:
    """这道题值不值得回顾一步：练习里（不是复习题、不是诊断）独立做出的较难的一题。"""
    if practice.mode not in (str(ItemSource.COACH), MODE_MIX):
        return False
    if item.review_id is not None or item.paper_item_id is not None:
        return False
    return (
        item.tier >= REFLECT_TIER
        and bool(item.grading)
        and item.grading.get("score", 0) >= CLEAN_WIN
        and bool((item.grading.get("result") or {}).get("final_correct"))
    )


def _reflected(db: Session, item: SessionItem) -> bool:
    """做对以后他开口说过话没有：说过，回顾就算做过一轮了。"""
    turns = turns_of_item(db, item.id)
    graded = next((at for at, turn in enumerate(turns) if turn.kind == TurnKind.GRADING), None)
    if graded is None:
        return False
    return any(
        turn.speaker == Speaker.STUDENT and turn.kind == TurnKind.MESSAGE
        for turn in turns[graded + 1 :]
    )


def _secrets(db: Session, item: SessionItem | None) -> list[str]:
    """盲测里这一轮教练不许说出口的名字：知识点的名字，和名字里拆得开的几截
    （“相似三角形的判定”里的“相似三角形”）。"""
    found: list[str] = []
    for kp_id in item.kp_ids if item is not None else []:
        name = kb.kp_name(db, kp_id)
        for part in re.split(r"[的、与和及]", name):
            if len(part) >= 3 and part not in found:
                found.append(part)
        if name not in found:
            found.append(name)
    return found


def _review_rules(db: Session, item: SessionItem | None, *, stated: str) -> dict:
    """讲评试卷时教练的尺度：什么时候可以讲、学生想跳过怎么办、能不能做变式题。

    不是在讲评（或者现在是插进来的变式题），这三样都关着。
    """
    if item is None or item.paper_item_id is None:
        return {}
    said = talked(db, item)
    last = _last_student_words(db, item)
    mistake = mistakes.of_paper_item(db, item.paper_item_id)
    return {
        "reviewing": True,
        "explaining": said,
        "skip_allowed": True,
        "student_skips": bool(last) and guards.wants_skip(last),
        "variant_allowed": bool(
            said and mistake is not None and mistakes.pending_review(db, mistake) is not None
        ),
        "stated_answer": stated,
        "recent": last,
    }


def _reference_solution(item: SessionItem) -> str:
    steps = "\n".join(f"{number}. {step}" for number, step in enumerate(item.solution_steps, 1))
    return f"{steps}\n\n最终答案：{item.final_answer}" if item.final_answer else steps
