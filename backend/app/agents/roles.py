# 作者: Niles Yang，商用必究
"""模型角色：每个角色是一份岗位说明加一个输出格式，共用同一个模型接口。

这里只管"每个角色是谁、给它什么材料、要它交什么格式"。
角色的请求是纯数据（RoleRequest），由 call_role 发给模型；
重试、把关、兜底、记决策日志都在 harness 里，角色自己不做。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

from app.agents.schemas import (
    AnswerCheck,
    CoachTurn,
    ConsolidationProposal,
    Diagnosis,
    DraftQuestion,
    ExploreNote,
    ExtensionDigest,
    FactCheck,
    GradingResult,
    GuideAnswer,
    MonthlyLetter,
    PaperBox,
    PaperPage,
    PlanTalk,
    QuestionTag,
    Recommendation,
    ReviewOrder,
    RubricGrade,
    SessionSummary,
    TopicTag,
    TranscribedQuestion,
    TranscribedWork,
    Verification,
)
from app.figures import Figure
from app.figures.examples import for_subject
from app.figures.markers import strip as strip_markers
from app.harness.qtypes import LETTERS as LETTER_CHECK
from app.harness.qtypes import PARTS as PART_CHECK
from app.harness.qtypes import TEXT as TEXT_CHECK
from app.harness.qtypes import (
    Form,
    QType,
)
from app.harness.text import question_parts
from app.llm.base import LLMProvider
from app.llm.images import text_part
from app.llm.types import ContentPart, Message, Thinking
from app.llm.usage import call_context
from app.packs import StageConfig, SubjectPack

GRADER = "批改员"
TAGGER = "标注员"
TUTOR = "教练"
READER = "录入员"
SETTER = "出题员"
DRAFTSMAN = "画图员"
VERIFIER = "验题员"
MEMORY_KEEPER = "记忆管理员"
DIAGNOSER = "诊断员"
RECOMMENDER = "推荐员"
GUIDE = "向导"
JUDGE = "核对员"

AUTONOMY_RULES = {
    "guided": "多引导，常常确认学生是否跟上了。",
    "semi": "先让学生自己试，卡住了再帮。",
    "self": "学生自己做主，你负责追问和把关。",
}

# 每个角色让模型先想多深，集中在这里配置。接口的思考强度最高到 high。
# 判断要准的（批改、标注、写记忆、诊断）用 high；录入员是认字，用 low；
# 教练每轮都要回话，推荐员只是挑选，用 medium。
# 向导答的是“这个怎么用”，答错了家长会白忙一场：要照使用指导答准，用 high。
# 核对员只比两个现成的答案是不是同一件事，不用自己解题：用 medium。
# 出题员 2026-12-12 从 high 降到 medium：真实模型量过，快慢和题的质量差不多；
# token 省得不稳（一组少两成，一组几乎没变），降它是为了等得短一点。
THINKING_BY_ROLE: dict[str, Thinking] = {
    TUTOR: Thinking(enabled=True, effort="medium"),
    READER: Thinking(enabled=True, effort="low"),
    RECOMMENDER: Thinking(enabled=True, effort="medium"),
    TAGGER: Thinking(enabled=True, effort="high"),
    SETTER: Thinking(enabled=True, effort="medium"),
    # 画图员写的是点怎么摆、线怎么连；它的输出程序会算一遍，画不出来带着原因重来一回。
    # 它实际用的是下面按事配的低档。
    DRAFTSMAN: Thinking(enabled=True, effort="medium"),
    VERIFIER: Thinking(enabled=True, effort="high"),
    GRADER: Thinking(enabled=True, effort="high"),
    MEMORY_KEEPER: Thinking(enabled=True, effort="high"),
    DIAGNOSER: Thinking(enabled=True, effort="high"),
    GUIDE: Thinking(enabled=True, effort="high"),
    JUDGE: Thinking(enabled=True, effort="medium"),
}
DEFAULT_THINKING = Thinking(enabled=True, effort="medium")
# 同一个岗位做不同的事，想的深度可以不一样。键是这件事的编号（RoleSpec.id），
# 这里配了的就盖过上面按岗位配的那个。
# 验题员给出题员的题把关是出题这条线，跟出题员一样用 medium；
# 练习卷上答案不唯一的题由它核对参考答案（review），也是这条线。
# 它直接解学生拍来的题（solver）、核对教练说到的事实（fact_check）
# 不在这里，还是照岗位的 high：孩子拍来的题要解得准。
THINKING_BY_TASK: dict[str, Thinking] = {
    "verifier": Thinking(enabled=True, effort="medium"),
    "review": Thinking(enabled=True, effort="medium"),
    # 录卷时把题目框改准，是照着两边的刻度读数，不用想。2026-12-13 拿一份 34 道题的月考卷用真实模型
    # 对照过：开着思考（低）33 次调用输出 3.3 万 token、53 秒；不开是 608 个 token、3 秒，一次没错。
    # 两种读法裁出来不一样的 5 道，都是不开的更准：开着的时候框收得太紧，
    # 会切掉选项行或题目的第一行。
    "paper_locator": Thinking(enabled=False, effort="low"),
    # 画图员写的是“怎么画”，坐标是程序算的，画错了程序会指出来、带着原因重画一稿。
    # 跟画图有关的一律高档：出题流程、解题辅导里的画图员，还有核对画好的图（figure_check，
    # 它是“不能给错的图”的最后一道关）。用户定的（2026-12-15）：正确性第一，速度第二，
    # 难题尽量用高档。一稿多半五分钟上下；出题流程里孩子等着出题，也认了。
    "draftsman": Thinking(enabled=True, effort="high"),
    "figure_check": Thinking(enabled=True, effort="high"),
}


def thinking_for(role: str, task: str = "") -> Thinking:
    """这个角色做这件事之前想多深。task 是这件事的编号，没单独配的照岗位的来。"""
    if task in THINKING_BY_TASK:
        return THINKING_BY_TASK[task]
    return THINKING_BY_ROLE.get(role, DEFAULT_THINKING)


T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class RoleSpec(Generic[T]):
    """一个角色的身份：叫什么、用哪份岗位说明、交什么格式、这次调用算什么用途。"""

    id: str
    name: str
    prompt: str
    schema: type[T]
    purpose: str
    temperature: float = 0.0


# 教练是聊天，给一点随机让说法不重复；其余角色要稳，温度为 0。
ROLES: dict[str, RoleSpec] = {
    "tutor": RoleSpec("tutor", TUTOR, "tutor", CoachTurn, "coaching", temperature=0.6),
    "reader": RoleSpec("reader", READER, "reader", TranscribedWork, "reading"),
    "tagger": RoleSpec("tagger", TAGGER, "tagger", QuestionTag, "tagging"),
    "setter": RoleSpec("setter", SETTER, "setter", DraftQuestion, "setting"),
    "verifier": RoleSpec("verifier", VERIFIER, "verifier", Verification, "verifying"),
    "grader": RoleSpec("grader", GRADER, "grader", GradingResult, "grading"),
    "memory": RoleSpec("memory", MEMORY_KEEPER, "memory", SessionSummary, "summarising"),
    "diagnoser": RoleSpec("diagnoser", DIAGNOSER, "diagnoser", Diagnosis, "diagnosing"),
    "recommender": RoleSpec(
        "recommender", RECOMMENDER, "recommender", Recommendation, "recommending"
    ),
    "guide": RoleSpec("guide", GUIDE, "guide", GuideAnswer, "explaining", temperature=0.3),
    "answer_check": RoleSpec("answer_check", JUDGE, "answer_check", AnswerCheck, "answer_check"),
}
# 教练的另一种事：和学生商量这一周怎么练。交的不是“下一步”，是对计划的改动。
PLAN_TALK = RoleSpec("plan_talk", TUTOR, "plan_talk", PlanTalk, "planning", temperature=0.6)
# 教练的另一种事：一份卷子入库以后，定今天讲评的先后次序。
REVIEW_ORDER = RoleSpec(
    "review_order", TUTOR, "review_order", ReviewOrder, "review_order", temperature=0.3
)
# 记忆管理员的另一种事：一周一次，把攒下的观察合并成长期结论。
CONSOLIDATION = RoleSpec(
    "consolidation", MEMORY_KEEPER, "consolidation", ConsolidationProposal, "consolidating"
)
# 录入员读题、读作答、读整页试卷交的格式不同，所以是同一岗位的另外两种任务。
QUESTION_READER = RoleSpec("reader", READER, "reader", TranscribedQuestion, "reading")
PAPER_READER = RoleSpec("paper_reader", READER, "paper_reader", PaperPage, "reading")
# 录入员整页估的题目框偏得多，再把那一带放大，让它照着刻度重新定位一次。
PAPER_LOCATOR = RoleSpec("paper_locator", READER, "paper_locator", PaperBox, "reading")
# 验题员除了给出题员的题把关，还直接解学生带来的题：同一岗位的另一种任务，不问能不能进题库。
SOLVER = RoleSpec("solver", VERIFIER, "solver", Verification, "verifying")
# 画图员：给一道题的配图写“怎么画”，程序照它算坐标、画图（见 app.figures）。它不用自己算数。
DRAFT = RoleSpec("draftsman", DRAFTSMAN, "draftsman", Figure, "drawing")
# 画图员的另一种事：低档画不成，换高档从头再画一遍（见 harness.drawing.draw）。
# 推荐员的另一种事：给拓展库里的一条材料写中文摘要、挂知识点。
DIGEST = RoleSpec("digest", RECOMMENDER, "digest", ExtensionDigest, "digesting")
# 验题员的另一种事：核对教练在课外探索里随口说到的事实。
FACT_CHECK = RoleSpec("fact_check", VERIFIER, "fact_check", FactCheck, "verifying")
# 验题员的另一种事：阅读、作文、简答这类答案不唯一的题，对不上“最终答案”，
# 改成先把题目自己做一遍，再逐项核对出题员给的参考答案。
REVIEW = RoleSpec("review", VERIFIER, "review", Verification, "verifying")
# 核对员：出题员和验题员的最终答案写法不同、程序比不出一致时，对照题目判断两边说的是不是同一件事。
# 它的判断还要过一道关：它抄下来的结论得盖住两边的答案（harness.guards.check_answer_judge）。
ANSWER_CHECK = ROLES["answer_check"]
# 记忆管理员的另一种事：一次课外探索聊完，记下他对什么着迷。
EXPLORE_NOTE = RoleSpec("explore_note", MEMORY_KEEPER, "explore_note", ExploreNote, "summarising")
# 标注员的另一种事：给一个探索的话题挂知识点，不评难度。
TOPIC_TAG = RoleSpec("topic_tag", TAGGER, "topic_tag", TopicTag, "tagging")
# 批改员的另一种事：作文、阅读、简答这类答案不唯一的题，按采分点批（见 rubric.md）。
RUBRIC = RoleSpec("rubric", GRADER, "rubric", RubricGrade, "grading")
# 教练的另一种事：一个月过完了，写给孩子自己的一封长信（见 harness/monthly.py）。
LETTER = RoleSpec("letter", TUTOR, "letter", MonthlyLetter, "lettering", temperature=0.5)


@dataclass(frozen=True)
class RoleRequest(Generic[T]):
    """一次角色调用的全部内容：哪个角色、发什么消息。"""

    spec: RoleSpec[T]
    messages: list[Message]

    @property
    def system(self) -> str:
        content = self.messages[0]["content"]
        return content if isinstance(content, str) else ""


__all__ = [
    "ANSWER_CHECK",
    "AUTONOMY_RULES",
    "DEFAULT_THINKING",
    "QUESTION_READER",
    "ROLES",
    "THINKING_BY_ROLE",
    "THINKING_BY_TASK",
    "DIAGNOSER",
    "GRADER",
    "GUIDE",
    "JUDGE",
    "MEMORY_KEEPER",
    "PAPER_LOCATOR",
    "PAPER_READER",
    "READER",
    "RECOMMENDER",
    "RoleRequest",
    "RoleSpec",
    "SETTER",
    "SOLVER",
    "TAGGER",
    "TUTOR",
    "VERIFIER",
    "VERIFIER_WITH_FIGURE",
    "FIGURE_CHECK",
    "call_role",
    "answer_check_request",
    "CONSOLIDATION",
    "DRAFT",
    "DRAFTSMAN",
    "PLAN_TALK",
    "REVIEW",
    "REVIEW_ORDER",
    "coach_request",
    "consolidation_request",
    "monthly_letter_request",
    "LETTER",
    "digest_request",
    "explore_note_request",
    "fact_check_request",
    "topic_tag_request",
    "diagnosis_request",
    "draftsman_request",
    "draft_request",
    "grading_request",
    "guide_request",
    "normalise_grading",
    "paper_locating_request",
    "plan_talk_request",
    "paper_reading_request",
    "question_reading_request",
    "recommendation_request",
    "review_order_request",
    "review_request",
    "solving_request",
    "summary_request",
    "tagging_request",
    "text_grading_request",
    "thinking_for",
    "VARIANT_SAME",
    "VARIANT_RESTRUCTURE",
    "VARIANT_RESTRUCTURE_ID",
    "tutor_system_prompt",
    "verification_request",
    "work_reading_request",
]


def _lines(items: list[tuple[object, str]]) -> str:
    return "\n".join(f"{key}：{value}" for key, value in items)


def _tiers(pack: SubjectPack) -> str:
    """全部难度档和各自的含义。出题员、验题员、标注员都按这个口径判断难度。"""
    return pack.tier_lines()


def _error_types(pack: SubjectPack) -> str:
    return _lines([(item.id, f"{item.name}。{item.description}") for item in pack.error_types])


def _knowledge_points(knowledge_points: list[tuple[str, str]] | None) -> str:
    return _lines(knowledge_points or []) or "（暂无知识点清单）"


def guide_request(
    pack: SubjectPack,
    *,
    contents: Sequence[tuple[str, str]],
    status: Sequence[str],
    passages: Sequence[tuple[str, str, str]],
    asked: Sequence[tuple[str, str]],
    question: str,
) -> RoleRequest[GuideAnswer]:
    """向导答家长一句“这个怎么用”。它只看得到这里给的：使用指导有哪些小节、应用现在的状态、相关的几段原文。

    contents 是 (小节编号, 标题)；status 是程序查出来的几行；
    passages 是 (编号, 这一段的名字, 正文)；asked 是刚才的问答 (谁说的, 说了什么)，
    谁说的取 parent 或 guide，旧的在前。
    """
    system = pack.render("guide")
    sections = [
        "## 使用指导有哪些小节（编号：标题）",
        _lines(list(contents)) or "（使用指导是空的）",
    ]
    if status:
        sections.append("## 应用现在的状态（程序查出来的）\n" + _bullets(status))
    if passages:
        sections.append(
            "## 使用指导里相关的段落\n"
            + "\n\n".join(f"【{label}】（{key}）\n{body}" for key, label, body in passages)
        )
    if asked:
        sections.append(
            "## 刚才的问答（旧的在前）\n"
            + "\n".join(f"{'家长' if who == 'parent' else '向导'}：{said}" for who, said in asked)
        )
    sections.append(f"## 这次的问题\n{question}")
    return _request(ROLES["guide"], system, "\n\n".join(sections))


def _bullets(lines: Sequence[str]) -> str:
    return "\n".join(f"- {line}" for line in lines)


def _request(
    spec: RoleSpec[T],
    system: str,
    content: str | list[ContentPart],
    history: list[Message] | None = None,
) -> RoleRequest[T]:
    # 题目文字里指图的记号发给模型没有用（它看不到图），去掉。
    messages: list[Message] = [
        {"role": "system", "content": strip_markers(system)},
        *([{**old, "content": _without_figures(old["content"])} for old in history or []]),
        {"role": "user", "content": _without_figures(content)},
    ]
    return RoleRequest(spec, messages)


def _without_figures(content: str | list[ContentPart]) -> str | list[ContentPart]:
    if isinstance(content, str):
        return strip_markers(content)
    return [
        {**part, "text": strip_markers(part["text"])} if "text" in part else part
        for part in content
    ]


async def call_role(
    provider: LLMProvider, request: RoleRequest[T], *, student_id: int | None = None
) -> T:
    """唯一真正调用模型的地方：按角色的格式校验输出，并记下是哪个角色为哪个学生调的。"""
    with call_context(purpose=request.spec.purpose, role=request.spec.name, student_id=student_id):
        return await provider.chat_structured(
            request.spec.schema,
            request.messages,
            temperature=request.spec.temperature,
            thinking=thinking_for(request.spec.name, request.spec.id),
        )


def normalise_grading(result: GradingResult, pack: SubjectPack) -> GradingResult:
    """错因必须是学科包里的分类。模型选了分类以外的，归到 other 并留下说明。"""
    allowed = pack.error_type_ids()
    if result.error_type in allowed:
        return result
    fallback = "other" if "other" in allowed else allowed[0]
    note = f"（模型给出的错因“{result.error_type}”不在分类里，已归为其他）"
    return result.model_copy(update={"error_type": fallback, "comment": f"{result.comment}{note}"})


# 组合题：批改员给每一步标上用到的是哪个知识点，综合题错在哪一个头上才归得清
# （见 pipelines._attempts）。
_KPS_ASK = (
    "## 这道题挂了几个知识点\n"
    "这道题要把下面几个知识点串起来才做得出（编号：名称）。转写学生步骤的时候，"
    "给每一步标上它用到的是哪一个的编号（kp_id）；一步用到好几个，填最要紧的那个；看不出来的留空。\n"
)


def _kps_text(kps: Sequence[tuple[str, str]]) -> str:
    return _KPS_ASK + "\n".join(f"{kp_id}：{name}" for kp_id, name in kps)


def grading_request(
    pack: SubjectPack,
    *,
    question: str,
    reference_solution: str,
    images: list[ContentPart],
    kps: Sequence[tuple[str, str]] = (),
) -> RoleRequest[GradingResult]:
    """批改一份手写解答。

    批改员故意不看学生档案，只对照参考解答，避免"这个学生一向粗心"之类的偏见。
    kps 是组合题挂的几个知识点（编号，名称）：给了，批改员给每一步标上用到哪一个。
    """
    if not images:
        raise ValueError("批改手写解答至少要有一张图")
    system = pack.render(
        "grader",
        error_types=_error_types(pack),
        image_note=f"共 {len(images)} 张图，按先后顺序排列。",
    )
    text = f"## 题目\n{question}\n\n## 参考解答\n{reference_solution}"
    if kps:
        text += "\n\n" + _kps_text(kps)
    content = [text_part(text), *images]
    return _request(ROLES["grader"], system, content)


def text_grading_request(
    pack: SubjectPack,
    *,
    question: str,
    reference_solution: str,
    steps_text: str,
    kps: Sequence[tuple[str, str]] = (),
) -> RoleRequest[GradingResult]:
    """批改已经转写成文字的作答：学生打字提交的，或者确认过的读图结果。

    kps 是组合题挂的几个知识点（编号，名称）：给了，批改员给每一步标上用到哪一个。
    """
    system = pack.render(
        "grader",
        error_types=_error_types(pack),
        image_note="学生作答已经转写成文字，直接按文字逐步批改，不要描述笔迹。",
    )
    text = f"## 题目\n{question}\n\n## 参考解答\n{reference_solution}"
    if kps:
        text += "\n\n" + _kps_text(kps)
    content = f"{text}\n\n## 学生作答（文字）\n{steps_text}"
    return _request(ROLES["grader"], system, content)


def rubric_request(
    pack: SubjectPack,
    *,
    question: str,
    reference_solution: str,
    answer: str,
    full_score: float,
) -> RoleRequest[RubricGrade]:
    """按采分点批一道答案不唯一的题：批改员自己先列采分点，再逐条对照学生作答。"""
    system = pack.render(
        "rubric",
        image_note="学生作答已经是文字，直接按文字批，不要描述笔迹。",
    )
    content = (
        f"## 题目\n{question}\n\n## 参考解答\n{reference_solution}\n\n## 满分\n{full_score:g} 分"
        f"\n\n## 学生作答（文字）\n{answer}"
    )
    return _request(RUBRIC, system, content)


def tagging_request(
    pack: SubjectPack,
    *,
    question_text: str,
    knowledge_points: list[tuple[str, str]] | None = None,
    images: list[ContentPart] | None = None,
) -> RoleRequest[QuestionTag]:
    """给一道题标知识点、难度档和题型。knowledge_points 是 (编号, 名称) 的列表。"""
    system = pack.render(
        "tagger", tiers=_tiers(pack), knowledge_points=_knowledge_points(knowledge_points)
    )
    content: str | list[ContentPart] = f"## 题目\n{question_text}"
    if images:
        content = [text_part(content), *images]
    return _request(ROLES["tagger"], system, content)


def question_reading_request(
    pack: SubjectPack, *, images: list[ContentPart]
) -> RoleRequest[TranscribedQuestion]:
    """录入员读一道拍下来的题。"""
    system = pack.render("reader")
    content = [text_part("## 任务\n读出这张图里的题目。"), *images]
    return _request(QUESTION_READER, system, content)


def work_reading_request(
    pack: SubjectPack, *, images: list[ContentPart]
) -> RoleRequest[TranscribedWork]:
    """录入员读学生拍下来的手写作答。"""
    system = pack.render("reader")
    content = [text_part("## 任务\n读出这张图里学生的手写作答。"), *images]
    return _request(ROLES["reader"], system, content)


def paper_reading_request(
    pack: SubjectPack, *, page_number: int, image: ContentPart
) -> RoleRequest[PaperPage]:
    """录入员读试卷的一页：切题，转写题目、学生的作答和老师的批改。

    image 要用 images.grid_image_part 生成：图上画了方格和刻度，模型照着刻度估每道题的位置。
    """
    system = pack.render("paper_reader")
    content = [
        text_part(
            f"## 任务\n这是试卷的第 {page_number} 页。"
            "按小题切开，读出题目、学生的作答和老师的批改。"
        ),
        image,
    ]
    return _request(PAPER_READER, system, content)


def paper_locating_request(
    pack: SubjectPack, *, number: str, head: str, top: int, bottom: int, image: ContentPart
) -> RoleRequest[PaperBox]:
    """录入员在一段放大图上给一道题重新定位。

    图要用 harness.crops.Page.strip 生成：两边有整页的刻度。

    number 是题号，head 是这道题题干的开头，用来认题；top、bottom 是这段图在整页上的范围（千分比）。
    """
    system = pack.render("paper_locator")
    content = [
        text_part(
            f"## 任务\n这段图是整页的第 {top} 到 {bottom} 千分比。\n找第 {number} 题。"
            f"题干开头：{head}\n报出它的上沿和下沿。"
        ),
        image,
    ]
    return _request(PAPER_LOCATOR, system, content)


# 组合题：几个知识点要串在一道题里，缺哪个都做不出来。
COMBINATION = (
    "## 这是一道组合题\n"
    "上面列的知识点要串在一道题里用，每一个都要在解题里承担不可少的一步："
    "把其中任何一个当作不会，这道题就做不出来；只在开头顺带用一下的装饰，不算。"
    "几个知识点要前后咬住（比如后一步要用到前一步算出的结果），不是几道小题拼在一起。"
    "题目里不要点明每一步该用哪个知识点，要学生自己看出来先做什么、再做什么。"
    "列的知识点多的时候，不要求每一步都难：各个知识点用在它的档位上，"
    "难在串得长、拐弯多，上一步的结果是下一步的条件。"
    "知识点名字前带着科名的（“物理：浮力”）是跨科的组合题：题目是一个完整的情境，"
    "两科的知识在里面前后接着用，不是一道数学题后面接一道物理题。"
    "其中有的知识点在这个年级要求不到这一档，它就只用在要求到的程度上，难度落在别处。"
)


# 错题变式题怎么个变法。手误一类的错题，同构换数就能验出是不是又粗心；
# 没学会一类的，同构换数练五道只会练成“认题型背套路”，一换陌生外壳照样错：要换外壳。
VARIANT_SAME = "换个数值或者换个说法，考查同样的知识点、同样的档位："
VARIANT_RESTRUCTURE = (
    "换一个情境外壳：换实际背景、换题目结构（给出的条件、叙述的顺序、问法都换），"
    "考的还是同一个知识点、同一种方法，档位也一样。只换数字、只换名字不算换外壳："
    "看不出来是同一道题的，才算。"
)
VARIANT_RESTRUCTURE_ID = "restructure"
# 最近连着受挫的时候，难题先垫一脚：拆成两问，第一问顺着一小步就做得出。
SCAFFOLD = (
    "## 这一道先垫一脚\n"
    "这个学生最近连着几道没做出来。这道题分成 (1)(2) 两问：(1) 是顺着条件一小步就能做出来的"
    "（设出未知量、画出图、算出第一个量），(2) 才是完整的那一问，要用到 (1) 的结果。"
    "总的难度不降，只是先给他一个够得着的开头。"
)


# 练习卷：这一题比这个知识点在这个年级的课本要求难。
# 按拔高定位出，不因为课本只要求到理解、掌握就收着。
STRETCH = (
    "## 这一道要出得比课本要求更难\n"
    "这是给学有余力的孩子出的练习卷：这一题的档位，比这个知识点在这个年级的课本要求高。"
    "照上面说的档位出，不要因为课本只要求到理解、掌握就收着：用更深一层的变形，多绕一道弯，"
    "或者放进一个要自己转化条件的情境里。"
)
# 紧接着上面那段：单题才说得出“不超出上面列出的知识点”。
STRETCH_ONLY = "用到的知识不超出上面列出的知识点。"

# 选择、填空这类只答一个短答案的题型：压轴那一档说的是“多个小问”，对它讲不通。
# 真实模型试出来的：不说清楚，第 5 档的选择、填空十有八九被验题员嫌“没分小问、太简单”而打回。
_SHORT_ANSWER = "这一道是{name}，只答一个短答案，不分小问"
_SET_SHORT = (
    _SHORT_ANSWER + "。档位对照这道题本身：得出答案要几步推理、条件要不要自己转化、"
    "要不要分类讨论或构造；“步骤多”说的是得出答案的过程长，不是小问多。"
)
_CHECK_SHORT = (
    _SHORT_ANSWER + "。判断难度时，档位说明里的“多个小问”对它不适用，"
    "不能因为没分小问就说它够不上这个档位：看得出答案要几步推理、条件要不要自己转化、"
    "要不要分类讨论或构造。"
)


def draft_request(
    pack: SubjectPack,
    *,
    knowledge_point: str,
    grade_label: str,
    tier: int,
    variant_of: str = "",
    avoid: list[str] | None = None,
    feedback: str = "",
    combination: bool = False,
    stretch: bool = False,
    form: Form | None = None,
    flavour: str = "",
    variant: str = VARIANT_SAME,
    scaffold: bool = False,
) -> RoleRequest[DraftQuestion]:
    """出题员围绕一个知识点出一道题。variant_of 给了就出它的变式。

    flavour 是这个孩子感兴趣的东西（见 memory.flavour）：只管题目的情境和选材，不管考什么、出多难。

    combination 是组合题：knowledge_point 里列了几个知识点，这道题要把它们串起来才做得出。
    stretch 是给学有余力的孩子出练习卷：这道题的档位可以高出课本对这个年级的要求。
    form 是练习卷上勾的题型，连同这一篇围绕什么选材（见 harness.qtypes.Form）。
    feedback 是上一道题被打回的原因（比如验题员觉得太简单），出题员要改掉它。

    variant 是变式题怎么个变法（见 VARIANT_SAME、VARIANT_RESTRUCTURE）。
    scaffold 是垫脚：孩子最近连着受挫，这道难题拆成两问，第一问是一小步就能做出来的。
    """
    system = pack.render("setter")
    sections: list[str] = []
    if pack.methods:
        sections.append(
            "## 思想方法的目录（编号：名字——一句话）\n"
            + pack.method_lines()
            + "\n这道题主要用到哪一两种，把编号填进 methods；用不上的留空。"
        )
    if form is not None and not form.tied:
        # 成套的题型（阅读、完形、作文）不绑某一个知识点：挑好的薄弱点只当选材的范围。
        if form.focus:
            sections.append(f"## 这一篇优先围绕\n{form.focus}（这个孩子在这一块还不稳）")
        if form.pool:
            sections.append(
                "## 可以顺带考到的知识点\n"
                + "；".join(form.pool)
                + "\n挑一两个就够了，不强求都用到。"
            )
    else:
        sections.append(f"## 知识点\n{knowledge_point}")
    sections += [
        f"## 年级\n{grade_label}",
        f"## 难度分档\n{_tiers(pack)}",
        f"## 这道题的档位\n{tier}：{pack.tier_name(tier)}——{pack.tier_note(tier)}",
    ]
    if form is not None and form.qtype.short_answer:
        sections.append(_SET_SHORT.format(name=form.qtype.name))
    if combination:
        # 岗位说明里写的是“题目只考查指定的知识点”，组合题要把它放宽到列出的这几个。
        sections.append(COMBINATION)
    if stretch:
        sections.append(STRETCH + (STRETCH_ONLY if form is None or form.tied else ""))
    if form is not None:
        sections.append(form.text())
    if flavour:
        sections.append(
            "## 这个孩子感兴趣的（只用来说定题目的情境和选材，不管考什么、出多难）\n"
            f"{flavour}\n用得上就用，用不上不勉强；和这道题不相关的不要硬套。"
        )
    if variant_of:
        sections.append(
            "## 出一道变式题\n学生已经做过下面这道题。"
            + (VARIANT_RESTRUCTURE if variant == VARIANT_RESTRUCTURE_ID else VARIANT_SAME)
            + f"\n{variant_of}"
        )
    if scaffold:
        sections.append(SCAFFOLD)
    if avoid:
        earlier = "## 不要和这些题重复\n" + "\n".join(f"- {stem}" for stem in avoid)
        if combination:
            # 真实模型试出来的：不加这句，同一个组合连着出的题都是同一个图、同一种串法，只换了数字。
            earlier += "\n上面这些题用过的图、情境和串法都换掉，只改数字不算换。"
        sections.append(earlier)
    if feedback:
        sections.append(f"## 上一道题的问题\n{feedback}")
    sections.append(
        "## 要求\n按上面的题型出一道题（连同它的小题）。"
        if form is not None and not form.tied
        else "## 要求\n出一道把它们串起来的新题。final_answer 只写最终答案，"
        "不要写成“考查了什么”的说明。"
        if combination
        else "## 要求\n出一道新题。"
    )
    return _request(ROLES["setter"], system, "\n\n".join(sections))


# 出题员说要配图，画图员画的是哪一种。
_NEED = {
    "question": "只画题目图（draw）：题目里描述的那张图，学生照着它做题。aux 留空。",
    "solution": "只出解答图，不单独摆题目图：先把题目里的图形画进 draw 当底"
    "（学生看到的解答图，就是在这个底上一步一步加线的），"
    "再把解答时加上的线（辅助线、受力、光路、等效电路）按步骤写进 aux。",
    "both": "题目图写进 draw（学生看到的只有它，解答里加的线不要放进来）；"
    "解答时加上的线按步骤写进 aux。",
}


def draftsman_request(
    pack: SubjectPack,
    *,
    stem: str,
    solution: str,
    need: str,
    feedback: str = "",
    figure_note: str = "",
    previous: Figure | None = None,
) -> RoleRequest[Figure]:
    """画图员给一道题写画法。need 是出题员说要哪种图（question、solution、both）。

    feedback 是上一稿的毛病：程序照画法画不出来的原因，或者验题员说图和题目哪里对不上。
    figure_note 是题目原来带着的图的文字描述（录入员看照片写的，学生核对过）：解题辅导的题才有，
    题目图照它重画。
    previous 是上一稿的画法（程序照它画过的那一份）。给了它，这一稿是“照上一稿改”：上一稿和毛病一起
    给画图员，让它只改说错的那一处，不从头另画。用户定的（2026-12-15）：被打回的只改不重画——
    真实模型上，从头另画一稿难题要七八分钟，改一处用不了那么多。
    """
    sections = [
        f"## 学科\n{pack.name}",
        f"## 题目\n{stem}",
        f"## 参考解答\n{solution}",
        f"## 这次要画什么\n{_NEED[need]}",
    ]
    if figure_note:
        # 只要解答图的（照片里本来就有图）：题目图不单独摆，draw 画的只是解答图的底。
        base = "题目图（draw）" if need in ("question", "both") else "底下的图形（draw）"
        sections.append(
            "## 题目原来的图\n题目带着一张图，照片里的原样照不进来。下面是看照片写下来的描述，"
            f"学生核对过。{base}照它画，题目文字里说的条件照样要对得上：\n{figure_note}"
        )
    if previous is not None:
        sections.append(
            "## 上一稿的画法\n程序已经照它画出来了，就是被挑出毛病的那一张。整份画法在下面：\n"
            "```json\n" + json.dumps(previous.model_dump(), ensure_ascii=False) + "\n```"
        )
    if feedback:
        sections.append(
            f"## 上一稿的毛病\n{feedback}\n"
            + (
                "照上一稿改，不要从头另画：只改毛病说的那一处（或者那几样），其余的点、线、标注、"
                "步骤和先后顺序都原样照抄。交上来的还是整份画法。"
                if previous is not None
                else "照着改。改不好的就少画一点，画出来的要和题目一致。"
            )
        )
    if previous is None:
        sections.append("## 例子（写法照这个来，内容换成本题的）\n" + for_subject(pack.id))
        sections.append("写出这道题的画法。")
    else:
        # 照上一稿改的不再给例子：格式照上一稿的就是了，例子只会引着它另画一张。
        sections.append("照上一稿改，交出改好的整份画法。")
    return _request(DRAFT, pack.render("draftsman"), "\n\n".join(sections))


class FigureChecked(Verification):
    """有配图的题：验题员做完，顺便看图和题目对不对得上。"""

    figure_problem: str = Field(
        default="",
        description="配图和题目对不上时写明哪里对不上（画的不是题目说的那个图、标错了、少了题目给的条件）；"
        "对得上、题目没有配图就留空",
    )


VERIFIER_WITH_FIGURE = replace(ROLES["verifier"], schema=FigureChecked)
# 解题辅导里单独核对一张画好的图：不解题，只对着题目看一遍。想得少（见 THINKING_BY_TASK）。
FIGURE_CHECK = replace(ROLES["verifier"], id="figure_check", schema=FigureChecked)


def figure_check_request(
    pack: SubjectPack, *, stem: str, figure_note: str, figure: str
) -> RoleRequest[FigureChecked]:
    """验题员核对一张画好的图：不解题，只看图的文字清单和题目对不对得上。
    解题辅导的图走这里。

    出题流程里的图是验题员解题时顺便核对的；这里题已经解过了，所以只问图。
    """
    sections = [f"## 题目\n{stem}"]
    if figure_note:
        sections.append(f"## 题目原来的图（录入员看照片写的描述，学生核对过）\n{figure_note}")
    sections.append(figure)
    sections.append(
        "不用解题，verdict 填 pass、solution_steps 留空。"
        "只回答一件事：这张图的文字清单和题目对不对得上"
        "——画的是不是题目说的那个图，点、线的名字和题目一致不一致，题目给的长度、角度、位置关系有没有画对。"
        "对得上，figure_problem 留空；对不上，写明哪里对不上。"
    )
    return _request(FIGURE_CHECK, pack.render("verifier"), "\n\n".join(sections))


def verification_request(
    pack: SubjectPack,
    *,
    stem: str,
    grade_label: str,
    tier: int | None = None,
    kps: list[str] | None = None,
    qtype: QType | None = None,
    figure: str = "",
) -> RoleRequest[Verification]:
    """验题员独立解一道题，判断它能不能进题库。它看不到出题员的解答。

    tier 是出题时想要的难度档。给了，验题员就顺便判断这道题是不是名副其实。
    kps 是组合题要用的几个知识点的名称。给了，验题员做完还要报出它的解答里哪些是非用不可的。
    qtype 是练习卷上勾的题型：选择题只报选项字母，按小问编号作答的题型要写全每一问。
    figure 是这道题配图的文字清单（见 harness.drawing.note）。
    给了，验题员做完顺便核对图和题目对不对得上。
    """
    system = pack.render("verifier")
    sections = [f"## 年级\n{grade_label}", f"## 题目\n{stem}"]
    if tier is not None:
        sections.append(
            f"## 这道题想要的难度\n{tier}：{pack.tier_name(tier)}——{pack.tier_note(tier)}"
        )
    if qtype is not None:
        sections.append(f"## 题型\n{qtype.name}。{_HOW_TO_ANSWER[qtype.check]}")
        if qtype.short_answer and tier is not None:
            sections.append(_CHECK_SHORT.format(name=qtype.name))
    if kps:
        sections.append("## 这道题要用到的知识点\n" + "、".join(kps))
    parts = question_parts(stem)
    if len(parts) >= 2:
        # 压轴题常常分小问。只写最后一问的答案，和出题员的答案对不上，好题就被作废了。
        numbered = "、".join(f"({number})" for number in parts)
        sections.append(
            f"## 注意\n这道题分 {numbered} 几个小问。final_answer 要按小问写全，"
            "写成 (1) …；(2) …；每一问都写到（要证明的小问写“略”）。只写最后一问的答案算没写完。"
        )
    if kps:
        sections.append(
            "## 做完之后\n"
            "把上面列的知识点一个一个当作不会，看这道题还做不做得出来。"
            "做不到的那几个，才是你的解答真正用上的：把它们的名称照抄进 kp_used。"
            "做得出来的不要写；一个都没有就留空。"
        )
    if figure:
        sections.append(figure)
    sections.append("独立解这道题，并判断它能不能进题库。" + ("最后对一下配图。" if figure else ""))
    return _request(
        VERIFIER_WITH_FIGURE if figure else ROLES["verifier"], system, "\n\n".join(sections)
    )


# 按题型作答的题，验题员的最终答案怎么写才好比。
_HOW_TO_ANSWER = {
    LETTER_CHECK: "这是选择题：final_answer 只写选项字母，有几个小问就按小问写全。",
    PART_CHECK: "这道题按小问（空格）的编号作答：final_answer 每一问只写该填的内容，"
    "按编号写全，写成“(1) …；(2) …”，不带解释。",
    TEXT_CHECK: "",
}


def review_request(
    pack: SubjectPack, *, stem: str, answer: str, grade_label: str, tier: int
) -> RoleRequest[Verification]:
    """验题员核对一道答案不唯一的题：阅读、写作、简答这类。

    和给出题员的题把关不同：这类题没有唯一答案，对不上“最终答案”。验题员先把题目自己做一遍，
    再看出题员给的参考答案（answer 是它），逐项核对。answer 里先是最终答案，再是解答过程。
    """
    system = pack.render("review")
    sections = [
        f"## 年级\n{grade_label}",
        f"## 这道题想要的难度\n{tier}：{pack.tier_name(tier)}——{pack.tier_note(tier)}",
        f"## 题目\n{stem}",
        f"## 出题员给的参考答案（先把题目自己做一遍，再看它）\n{answer}",
    ]
    return _request(REVIEW, system, "\n\n".join(sections))


def answer_check_request(
    pack: SubjectPack, *, stem: str, mine: str, theirs: str
) -> RoleRequest[AnswerCheck]:
    """核对员判断两个写法不同的最终答案说的是不是同一件事。

    mine 是出题员的答案，theirs 是验题员独立做出来的。两边原样给它，不先加工：
    它得自己看出“8/3 g/cm³”和“2.67×10³ kg/m³”是一回事。
    """
    system = pack.render("answer_check")
    sections = [
        "## 题目",
        stem,
        "## 出题员的最终答案",
        mine,
        "## 验题员的最终答案",
        theirs,
        "判断这两个答案说的是不是同一件事。",
    ]
    return _request(ANSWER_CHECK, system, "\n\n".join(sections))


def solving_request(
    pack: SubjectPack,
    *,
    stem: str,
    grade_label: str,
    figure_note: str = "",
    images: list[ContentPart] | None = None,
) -> RoleRequest[Verification]:
    """验题员独立解一道学生带来的题（自己拍的、卷子上的），写出参考解答。

    和给出题员的题把关不同：这里不问它能不能进题库，只问怎么解。题目的配图随图一起给它。
    """
    system = pack.render("solver")
    sections = [f"## 年级\n{grade_label}", f"## 题目\n{stem}"]
    if figure_note:
        sections.append(f"## 题目配图（录入员看图写的描述）\n{figure_note}")
    parts = question_parts(stem)
    if len(parts) >= 2:
        numbered = "、".join(f"({number})" for number in parts)
        sections.append(
            f"## 注意\n这道题分 {numbered} 几个小问。final_answer 要按小问写全，"
            "写成 (1) …；(2) …；每一问都写到（要证明的小问写“略”）。只写最后一问的答案算没写完。"
        )
    sections.append(
        "解完以后判断一件事：这道题讲给孩子听的时候，要不要配一张图（填 figure）。"
        "应用画得出来的是几何图、函数图象、电路图、受力图、光路图、简单的实验装置；"
        "纯计算、纯文字就能讲清的填 none，不为装饰加图。题目原来带着图的，至少是 question；"
        "讲的时候要作辅助线、画受力、画光路的，是 solution 或者 both。"
    )
    sections.append("独立解这道题，写出完整的解答。")
    text = "\n\n".join(sections)
    content: str | list[ContentPart] = text
    if images:
        content = [text_part(text), *images]
    return _request(SOLVER, system, content)


def _memory_guide(pack: SubjectPack) -> str:
    """这一科写小结时值得多看一眼的地方；学科包没写的就不出这一段。"""
    if not pack.memory_guide:
        return ""
    return "## 这一科写观察时多看一眼的地方\n" + "".join(
        f"- {line}\n" for line in pack.memory_guide
    )


def summary_request(
    pack: SubjectPack,
    *,
    transcript: str,
    knowledge_points: list[tuple[str, str]] | None = None,
) -> RoleRequest[SessionSummary]:
    """记忆管理员给一次会话写小结。"""
    system = pack.render(
        "memory",
        error_types=_error_types(pack),
        knowledge_points=_knowledge_points(knowledge_points),
        memory_guide=_memory_guide(pack),
    )
    return _request(ROLES["memory"], system, f"## 会话记录\n{transcript}\n\n写这次会话的小结。")


def diagnosis_request(
    pack: SubjectPack,
    *,
    answer_log: str,
    knowledge_points: list[tuple[str, str]] | None = None,
) -> RoleRequest[Diagnosis]:
    """诊断员看一批作答记录，判断各知识点的掌握情况。"""
    system = pack.render("diagnoser", knowledge_points=_knowledge_points(knowledge_points))
    return _request(
        ROLES["diagnoser"], system, f"## 作答记录\n{answer_log}\n\n判断各知识点的掌握情况。"
    )


def plan_talk_request(
    pack: SubjectPack,
    stage: StageConfig,
    *,
    coach_name: str,
    student_name: str,
    grade_label: str,
    plan: str,
    topics: str,
    message: str,
    history: list[Message] | None = None,
    subject_name: str | None = None,
    known: str = "",
) -> RoleRequest[PlanTalk]:
    """教练和学生商量周计划：岗位说明、之前商量过的话、现在的草案、学生这次说的话。

    plan 是这一周现在的草案；topics 是能排的知识点和为什么是它。改动能不能落，由代码的规则定。
    """
    system = pack.render(
        "plan_talk",
        coach_name=coach_name,
        student_name=student_name,
        grade_label=grade_label,
        # 商量的周计划是各科一起的：这时候教练不只是哪一科的教练。
        subject_name=subject_name if subject_name is not None else pack.name,
        tone=stage.tone,
    )
    content = (
        f"## 这一周的草案\n{plan}\n\n## 能排的知识点（编号 名称：为什么是它）\n{topics}\n\n"
        f"## 学生这次说的\n{message}\n\n回应他。要改的写进 changes，办不到的在 reply 里说清楚。"
    )
    if known:
        # 家长说过的作息、注意力、近况（见 memory.schedule_notes）：商量排什么时候练该知道。
        content = f"## 家长说过的、商量安排时该知道的\n{known}\n\n" + content
    return _request(PLAN_TALK, system, content, history)


def paper_insight_request(
    pack: SubjectPack,
    *,
    paper_log: str,
    knowledge_points: list[tuple[str, str]] | None = None,
) -> RoleRequest[SessionSummary]:
    """记忆管理员看一份刚录进来的卷子：只写一两条从整份卷子看得出来的观察。"""
    system = pack.render(
        "memory",
        error_types=_error_types(pack),
        knowledge_points=_knowledge_points(knowledge_points),
        memory_guide=_memory_guide(pack),
    )
    content = (
        f"## 一份卷子的情况\n{paper_log}\n\n"
        "这是一份刚录进来的卷子，不是一次练习的记录。只写 memory_notes：从整份卷子看得出来的、"
        "对他以后学这一科有用的一两条观察（跨题的做法和书写习惯、哪类题总丢分、看得出来的学习状态）。"
        "看不出就给空数组 []。别的几项都留空。"
    )
    return _request(ROLES["memory"], system, content)


def consolidation_request(
    pack: SubjectPack,
    *,
    facts: str,
    fresh: str,
    held: str,
    knowledge_points: list[tuple[str, str]] | None = None,
) -> RoleRequest[ConsolidationProposal]:
    """记忆管理员一周一次的巩固：这一周的数字、还没合并的观察、现在已经有的长期结论。"""
    system = pack.render("consolidation", knowledge_points=_knowledge_points(knowledge_points))
    content = (
        f"## 这一周练习的数字（由系统记录，以此为准）\n{facts}\n\n"
        f"## 还没合并的观察（每条前面是它的编号）\n{fresh}\n\n"
        f"## 现在已经有的长期结论（每条前面是它的编号）\n{held}\n\n"
        "合并这些观察，提炼成长期结论。"
    )
    return _request(CONSOLIDATION, system, content)


def recommendation_request(
    pack: SubjectPack, *, student_notes: str, catalogue: str
) -> RoleRequest[Recommendation]:
    """推荐员从拓展库清单里为学生挑课外内容。"""
    system = pack.render("recommender")
    content = f"## 学生情况\n{student_notes}\n\n## 拓展库清单\n{catalogue}\n\n为学生挑课外内容。"
    return _request(ROLES["recommender"], system, content)


def digest_request(
    pack: SubjectPack,
    *,
    title: str,
    url: str,
    text: str,
    knowledge_points: list[tuple[str, str]] | None,
) -> RoleRequest[ExtensionDigest]:
    """推荐员给拓展库里的一条材料写摘要、挂知识点。knowledge_points 是 (编号, 名称) 的列表。"""
    system = pack.render("digest", knowledge_points=_knowledge_points(knowledge_points))
    content = f"## 材料\n标题：{title}\n链接：{url}\n正文（可能不全）：\n{text}"
    return _request(DIGEST, system, content)


def topic_tag_request(
    pack: SubjectPack, *, question: str, knowledge_points: list[tuple[str, str]] | None
) -> RoleRequest[TopicTag]:
    """标注员给一个探索的话题挂知识点。"""
    system = pack.render("topic_tag", knowledge_points=_knowledge_points(knowledge_points))
    return _request(TOPIC_TAG, system, f"## 他想知道的问题\n{question}")


def fact_check_request(
    pack: SubjectPack, *, topic: str, reply: str, claims: list[str]
) -> RoleRequest[FactCheck]:
    """验题员核对教练在探索里说到的事实。"""
    listed = "\n".join(f"{number}. {claim}" for number, claim in enumerate(claims, 1))
    system = pack.render("fact_check")
    content = f"## 聊天的话题\n{topic}\n\n## 老师这一轮说的话\n{reply}\n\n## 要核对的几条\n{listed}"
    return _request(FACT_CHECK, system, content)


def monthly_letter_request(
    pack: SubjectPack,
    *,
    coach_name: str,
    student_name: str,
    grade_label: str,
    account: str,
) -> RoleRequest[MonthlyLetter]:
    """教练写月报：这个月的账（数字由系统数）和叫谁、写给谁。"""
    system = pack.render(
        "letter",
        coach_name=coach_name,
        student_name=student_name,
        grade_label=grade_label,
    )
    return _request(LETTER, system, f"## 这个月的账\n{account}")


def explore_note_request(
    pack: SubjectPack, *, question: str, transcript: str
) -> RoleRequest[ExploreNote]:
    """记忆管理员记下一次探索：他想知道什么、聊到了哪里、对什么着迷。"""
    system = pack.render("explore_note")
    content = f"## 他一开始问的\n{question}\n\n## 聊天记录\n{transcript}"
    return _request(EXPLORE_NOTE, system, content)


def review_order_request(
    pack: SubjectPack,
    *,
    coach_name: str,
    student_name: str,
    grade_label: str,
    listing: str,
) -> RoleRequest[ReviewOrder]:
    """教练给一份卷子的讲评定先后次序：岗位说明和讲评清单。

    清单是系统排好的一版；教练调换得了次序，调换不了有哪些题。
    """
    system = pack.render(
        "review_order",
        coach_name=coach_name,
        student_name=student_name,
        grade_label=grade_label,
        subject_name=pack.name,
    )
    return _request(REVIEW_ORDER, system, f"## 讲评清单\n{listing}\n\n定今天讲评的先后次序。")


def tutor_system_prompt(
    pack: SubjectPack, stage: StageConfig, *, coach_name: str, student_name: str, grade_label: str
) -> str:
    """教练的岗位说明：学科决定怎么教，学段决定语气和放手程度。"""
    return pack.render(
        "tutor",
        coach_name=coach_name,
        student_name=student_name,
        grade_label=grade_label,
        subject_name=pack.name,
        tone=stage.tone,
        autonomy_rule=AUTONOMY_RULES.get(stage.student_autonomy, AUTONOMY_RULES["semi"]),
        orientation=pack.orientation,
    )


def coach_request(
    pack: SubjectPack,
    stage: StageConfig,
    *,
    coach_name: str,
    student_name: str,
    grade_label: str,
    context: str,
    history: list[Message] | None = None,
) -> RoleRequest[CoachTurn]:
    """教练的一轮：岗位说明、最近的几轮对话、这一轮的局面。

    context 是这一轮的局面（学习卡、题目、进展、默认下一步）；history 是最近的几轮对话。
    """
    system = tutor_system_prompt(
        pack, stage, coach_name=coach_name, student_name=student_name, grade_label=grade_label
    )
    return _request(ROLES["tutor"], system, context, history)
