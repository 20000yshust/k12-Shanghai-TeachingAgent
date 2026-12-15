# 作者: Niles Yang，商用必究
"""模型角色的输出格式（合约）。harness 按这些格式检查角色的决定有没有越线。"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class CoachAction(StrEnum):
    CONTINUE_PROBLEM = "continue_problem"
    GIVE_HINT = "give_hint"
    EXPLAIN = "explain"
    NEXT_PROBLEM = "next_problem"
    CHANGE_DIFFICULTY = "change_difficulty"
    TAKE_BREAK = "take_break"
    END_SESSION = "end_session"
    HANDLE_OFFPLAN = "handle_offplan"
    TRY_VARIANT = "try_variant"  # 讲评试卷时：这道题讲完了，让学生马上做一道变式题


class StudentState(StrEnum):
    FOCUSED = "focused"
    STUCK = "stuck"
    TIRED = "tired"
    FRUSTRATED = "frustrated"
    EXCITED = "excited"


class CoachTurn(BaseModel):
    """教练每一轮的输出：对学生说的话、下一步的决定、对学生的观察。"""

    reply: str
    next_action: CoachAction
    hint_level: int | None = Field(default=None, ge=1, le=4)
    target: str = ""
    student_state: StudentState = StudentState.FOCUSED
    reason: str = ""
    stated_answer: str = (
        ""  # 讲评试卷时：这一轮说的这道题的最终答案，照 reply 里写的原样抄；没讲到留空
    )
    claims: list[str] = Field(
        default_factory=list,
        description="只在课外探索时填：这一轮说到的、需要核对的事实，一句一条；纯数学推导不用列",
    )


class StepAssessment(BaseModel):
    index: int
    student_text: str
    is_correct: bool
    issue: str = ""
    # 题目挂了几个知识点时（组合题），这一步用到的是哪一个的编号；只能从题目列的里面选，
    # 看不出来留空。
    kp_id: str = ""


class GradingResult(BaseModel):
    """批改员的输出：逐步判定，以及第一个出错的步骤。"""

    final_correct: bool
    first_error_step: int | None = None
    error_type: str
    steps: list[StepAssessment]
    comment: str = ""


class RubricPoint(BaseModel):
    """一个采分点：写到没有。"""

    point: str = Field(description="采分点，一句话：写到什么算拿到这一分", max_length=120)
    # 这一条值几分：各条加起来等于满分。总分由程序照拿到的那些加出来（见 guards.check_rubric）。
    value: float = Field(default=0, ge=0, le=1000, description="这一条值几分")
    got: bool
    note: str = Field(
        default="", max_length=200, description="学生这一处怎么写的、缺什么；拿到了留空"
    )


class RubricGrade(BaseModel):
    """按采分点批改一道答案不唯一的题（作文、阅读、简答）。"""

    points: list[RubricPoint] = Field(min_length=1, max_length=10)
    score_got: float = Field(ge=0, description="学生拿到的分")
    advice: str = Field(default="", max_length=300, description="先改哪一处最涨分")


class QuestionTag(BaseModel):
    """标注员的输出：题目的知识点、难度档、题型。"""

    kp_ids: list[str] = []
    difficulty_tier: int = Field(ge=1, le=6)
    question_type: str
    confidence: float = Field(ge=0, le=1)


class TranscribedQuestion(BaseModel):
    """录入员读一道题的结果。"""

    stem: str = Field(description="题目原文，公式用 LaTeX")
    has_figure: bool = Field(default=False, description="题目有没有配图")
    figure_note: str = Field(default="", description="配图里有什么，用文字描述")
    unclear: list[str] = Field(default_factory=list, description="看不清的地方，没有就留空")


class TranscribedWork(BaseModel):
    """录入员读学生手写作答的结果。"""

    lines: list[str] = Field(description="按书写顺序，一行一条，公式用 LaTeX")
    unclear: list[str] = Field(default_factory=list, description="看不清的地方，没有就留空")


class PaperQuestion(BaseModel):
    """录入员读一页试卷时读出的一道题：题目、学生的作答、老师的批改，和它在页面上的位置。"""

    number: str = Field(description="题号，照卷面的写法，例如 1、17")
    box: list[int] = Field(
        description="[x0, y0, x1, y1]，这道题在页面上的位置，相对页宽页高的千分比，各是 0 到 1000"
    )
    continued: bool = Field(
        default=False, description="这一页只有上一页某道题的后半部分，题干在上一页"
    )
    stem: str = Field(
        default="",
        description="题目原文，公式用 LaTeX，填空的横线写 ____；小问和分值留在题干里",
    )
    options: list[str] = Field(
        default_factory=list, description="选择题的选项，一项一条，不写选项字母；没有就留空"
    )
    kind: Literal["choice", "fill", "solve"] = Field(
        default="solve", description="选择题、填空题、其余"
    )
    figure_note: str = Field(default="", description="配图里有什么，一句话；没有配图留空")
    student_answer: str = Field(
        default="",
        description=(
            "学生在卷面上写的这道题的作答，原样转写，公式用 LaTeX，一行一条；"
            "选择题写他选的字母；没写就是空字符串"
        ),
    )
    teacher_mark: str = Field(
        default="",
        description=(
            "老师画在这道题上的记号或写的分数，原样抄下来；老师没有在这道题上留下记号就是空字符串"
        ),
    )
    score_full: float | None = Field(
        default=None, description="这道题的满分；卷面写了数字才填，没写填 null"
    )
    score_got: float | None = Field(
        default=None, description="学生这道题的得分；卷面写了数字才填，没写填 null"
    )
    unclear: list[str] = Field(default_factory=list, description="这道题里看不清的地方；没有就留空")


class PaperPage(BaseModel):
    """录入员读一页试卷的结果。"""

    title: str = Field(default="", description="卷首的标题；这一页没有就留空")
    questions: list[PaperQuestion]
    unclear: list[str] = Field(default_factory=list, description="这一页看不清的地方；没有就留空")


class PaperBox(BaseModel):
    """录入员在放大的一段上给一道题重新定位的结果。"""

    top: int = Field(ge=0, le=1000, description="这道题第一行（题号那一行）的上沿，整页的千分比")
    bottom: int = Field(ge=0, le=1000, description="这道题最后一行的下沿，整页的千分比")
    found: Literal["yes", "not_in_view"] = Field(
        default="yes", description="这道题不在这段图里就填 not_in_view"
    )


class DraftQuestion(BaseModel):
    """出题员的输出：一道题和它的参考解答。"""

    stem: str = Field(description="题目本身，公式用 LaTeX")
    solution_steps: list[str] = Field(description="参考解答，每一步一条")
    final_answer: str = Field(description="只写最终答案")
    key_idea: str = Field(default="", description="一句话写关键想法：从哪里下手，为什么要这样做")
    # 这道题主要用到的思想方法：从输入里给的目录（编号：名字）里挑一两种，填编号；用不上的留空。
    methods: list[str] = Field(default_factory=list)
    notes: str = Field(default="", description="出题时的说明，比如考查了哪些先修知识")
    figure: Literal["none", "question", "solution", "both"] = Field(
        default="none",
        description=(
            "要不要配图。none 不要；question 题目里有一张图（几何图、函数图象、电路、受力、光路、"
            "简单的实验装置这类应用画得出来的）；solution 题目不用图，解答时画图有帮助（作辅助线、"
            "受力分析、光路、等效电路）；both 两样都要。"
            "不是 none 的时候，图里的条件照样在题目文字里写全"
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _answer_in_the_last_step(cls, data):
        """出题员漏了 final_answer、把最终答案写成了最后一步（化学真实跑出来的）。

        那一步就是最终答案。

        不这么做，这道题只能重出。取错了也不怕：验题员独立做的答案和它对不上，这道题照样不收。
        """
        if isinstance(data, dict) and not str(data.get("final_answer") or "").strip():
            steps = data.get("solution_steps")
            if (
                isinstance(steps, list)
                and steps
                and isinstance(steps[-1], str)
                and steps[-1].strip()
            ):
                data = {**data, "final_answer": steps[-1].strip()}
        return data


class Verification(BaseModel):
    """验题员的输出：独立解一遍之后的结论。"""

    verdict: Literal["pass", "fail"]
    reasons: list[str] = Field(default_factory=list, description="不合格的原因，合格时留空")
    solution_steps: list[str] = Field(default_factory=list)
    final_answer: str = Field(default="", description="只写最终答案，和解答的最后一步一致")
    key_idea: str = Field(default="", description="一句话写关键想法：从哪里下手，为什么要这样做")
    difficulty_match: Literal["ok", "too_easy", "too_hard"] = Field(
        default="ok", description="对照想要的难度，这道题的实际难度差不多、明显偏容易、还是明显偏难"
    )
    difficulty_note: str = Field(default="", description="难度不符时写理由")
    kp_used: list[str] = Field(
        default_factory=list,
        description=(
            "组合题才填：输入里列出的知识点里，你的解答非用不可的那几个，照抄名称；"
            "只顺带用一下、不算不知道也做得出来的，不要写。不是组合题就留空"
        ),
    )
    # 解题辅导用：讲这道题的时候要不要配一张图（见 roles.solving_request）。
    figure: Literal["none", "question", "solution", "both"] = Field(
        default="none",
        description=(
            "none 不要：纯计算、纯文字就能讲清，或者应用画不出来（表格、统计图、地图、实物照片）。"
            "question 题目原来带着一张图，应用照题目重画一张干净的；"
            "solution 题目不用图，讲的时候画出来才看得懂"
            "（几何辅助线、函数图象、受力分析、光路、等效电路）；"
            "both 两样都要。应用画得出来的是：几何图、函数图象、电路图、受力图、光路图、"
            "简单的实验装置"
        ),
    )


class SummaryError(BaseModel):
    kp_id: str = Field(default="", description="知识点编号，只能用输入里给出的，拿不准留空")
    error_type: str = Field(default="", description="错因编号，只能用输入里给出的，拿不准留空")


class SummaryNote(BaseModel):
    """记忆管理员提炼的一条长期观察。"""

    text: str = Field(description="一两句话，写具体发生了什么")
    kp_ids: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="只和某几个知识点有关的，填它们的编号（最多三个）；关于学生整体的留空",
    )
    kp_id: str = Field(
        default="", description="只和一个知识点有关时填它的编号，和 kp_ids 是一个意思"
    )
    same_as: list[int] = Field(
        default_factory=list,
        description="这条和“你已经知道的”里哪几条（[#编号]）说的是同一件事：填了编号就不另记一条，只当那条又见了一回",
    )


class SessionSummary(BaseModel):
    """记忆管理员的输出：一次会话的小结。"""

    what_practised: list[str] = Field(default_factory=list, description="练了哪些知识点，写名称")
    errors: list[SummaryError] = Field(default_factory=list)
    effective_explanations: list[str] = Field(
        default_factory=list, description="这次学生听懂了的讲法"
    )
    student_mood: str = Field(default="", description="这次的状态，一两句")
    next_suggestion: str = Field(default="", description="下次先练什么")
    memory_notes: list[SummaryNote] = Field(
        default_factory=list,
        description="值得长期记住的关于这个学生的观察，一两句一条；这场看不出什么教学上的规律就给空数组",
    )
    resolved_memory_ids: list[int] = Field(
        default_factory=list,
        description="“你已经知道的”里哪几条（[#编号]）这场看出来已经好了、不再是那样了：填编号，那条当场收起来",
    )


class DiagnosisFinding(BaseModel):
    kp_id: str
    status: Literal["mastered", "shaky", "missing"]
    evidence: str = ""


class Diagnosis(BaseModel):
    """诊断员的输出：哪些知识点稳、哪些不稳、哪些不会。"""

    findings: list[DiagnosisFinding] = Field(default_factory=list)
    focus: list[str] = Field(default_factory=list, description="建议优先补的知识点编号，最多 3 个")


class PlanChange(BaseModel):
    """教练对周计划提的一处改动。提了不算数，要过代码的规则才落得到日程上。"""

    op: Literal["move", "skip", "add"] = Field(
        default="move", description="move 挪到另一天；skip 去掉这一项；add 加一项练习"
    )
    day: str = Field(
        default="",
        description="哪一天：写“周三”“明天”“今天”或日期；move、skip 是动的那一天，add 是加在哪一天",
    )
    kind: Literal["practice", "review", "diagnose"] = Field(
        default="practice", description="这一项是练习、错题复习还是补漏诊断"
    )
    kp_id: str = Field(default="", description="练习：哪个知识点的编号，照候选里的编号写")
    to: str = Field(default="", description="move：挪到哪一天")


class PlanTalk(BaseModel):
    """教练和学生商量周计划的一轮。"""

    reply: str = Field(default="", description="对学生说的话")
    changes: list[PlanChange] = Field(
        default_factory=list, description="这次要做的改动。学生没提要求、或者要求办不到，就留空"
    )
    reason: str = Field(default="", description="一句话：为什么这么改，或者为什么不改")


class ReviewReason(BaseModel):
    """教练把一道题挪了位置的理由。"""

    number: str = Field(default="", description="题号，照清单里的写法")
    reason: str = Field(default="", description="一句话：为什么把它放在这个位置")


class ExtensionDigest(BaseModel):
    """推荐员给拓展库里的一条材料写的：中文摘要、相关的知识点、适合的年级。"""

    summary: str = ""
    kp_ids: list[str] = Field(default_factory=list)
    suitable_grades: list[int] = Field(default_factory=list)
    kind: str = ""


class TopicTag(BaseModel):
    """标注员给一个探索的话题挂知识点。"""

    kp_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0, ge=0, le=1)


class FactVerdict(BaseModel):
    """验题员对一句事实的判断。"""

    claim: str = ""
    verdict: str  # ok 对；wrong 错；unsure 拿不准
    note: str = ""  # 错在哪、拿不准为什么，一句


class FactCheck(BaseModel):
    """验题员核对教练在探索里说的事实：一句一条。"""

    checks: list[FactVerdict] = Field(default_factory=list)


class AnswerCheck(BaseModel):
    """核对员的判断：出题员和验题员写法不同的两个最终答案，说的是不是同一件事。

    same 只是它的判断；mine、theirs 是它从两边答案里原样抄下来的一条条结论，
    程序拿它们核对有没有漏看（见 harness.guards.check_answer_judge）。
    """

    same: bool
    reason: str = Field(
        default="",
        max_length=300,
        description="一两句话：是同一个答案的理由，或者对不上在哪一问、差在哪",
    )
    mine: list[str] = Field(
        default_factory=list,
        description="出题员的答案拆成的一条条结论，原样抄下来，不改写、不换算、不省略；一条只写一个结论",
    )
    theirs: list[str] = Field(
        default_factory=list,
        description="验题员的答案拆成的一条条结论，原样抄下来，不改写、不换算、不省略",
    )


class ExploreNote(BaseModel):
    """记忆管理员在一次探索聊完时记的：聊了什么、他对什么着迷。"""

    summary: str = ""
    interests: list[str] = Field(default_factory=list)


class ReviewOrder(BaseModel):
    """教练给一份卷子的讲评清单定的次序。提了不算数：和清单对不上就仍按系统排的来。"""

    order: list[str] = Field(
        default_factory=list, description="题号的先后次序：清单里的题号每个正好写一次"
    )
    reasons: list[ReviewReason] = Field(
        default_factory=list, description="挪过位置的题各写一句为什么；没挪就留空"
    )


class MemoryMerge(BaseModel):
    """记忆管理员提炼的一条长期结论，和它是从哪几条观察来的。"""

    text: str = Field(default="", description="一两句话，写具体发现了什么")
    kp_ids: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="只和某几个知识点有关的，填它们的编号（最多三个）；关于学生整体的留空",
    )
    kp_id: str = Field(
        default="", description="只和一个知识点有关时填它的编号，和 kp_ids 是一个意思"
    )
    sources: list[int] = Field(
        default_factory=list, description="这条结论合并了输入里哪几条观察，写它们的编号"
    )


class ConsolidationProposal(BaseModel):
    """记忆管理员一周一次的巩固：把攒下的观察合并成长期结论，收回被推翻的旧结论。"""

    conclusions: list[MemoryMerge] = Field(default_factory=list)
    settled: list[int] = Field(
        default_factory=list, description="哪几条旧的长期结论被这一周的记录推翻或取代了，写编号"
    )
    note: str = Field(default="", description="给家长看的一两句：这一周对他的了解多了什么")


class MonthlyLetter(BaseModel):
    """教练一个月写给孩子自己的一封信。

    数字在信前面的账里，信里不报；每一条都对得回账上的一件事。
    """

    opening: str = Field(
        default="", max_length=200, description="开头一两句：这个月你看到他做了什么"
    )
    # 每一段最多几条由关卡来裁（见 guards.check_letter）：写多了裁掉，比整封作废好。
    proud: list[str] = Field(default_factory=list, description="这个月最值得说的几件事，一句一条")
    grew: list[str] = Field(default_factory=list, description="哪里长进了")
    still: list[str] = Field(default_factory=list, description="还没拿下、下个月接着来的")
    curious: list[str] = Field(
        default_factory=list, description="他这个月想知道过的东西，挑一两件说说"
    )
    next_month: list[str] = Field(
        default_factory=list, description="下个月想请他试试的，都是做得到的"
    )
    closing: str = Field(default="", max_length=200, description="结尾一两句")


class RecommendedItem(BaseModel):
    id: int = 0  # 拓展库里的编号；没写也不要紧，代码按标题对
    title: str
    url: str = ""
    reason: str = Field(description="推荐理由：和学生的什么有关，难易是否合适")
    kp_ids: list[str] = Field(default_factory=list)
    license_tag: str = Field(default="", description="授权标签，照抄拓展库里的登记")


class Recommendation(BaseModel):
    """推荐员的输出：从拓展库里挑出来的内容。"""

    items: list[RecommendedItem] = Field(default_factory=list)
    note: str = Field(default="", description="没有合适的内容时说明原因")


class GuideAnswer(BaseModel):
    """向导的输出：说给家长的话，和它依据的使用指导小节。"""

    reply: str = Field(description="说给家长的话")
    sections: list[str] = Field(
        default_factory=list,
        description="这条回答依据的使用指导小节的编号，只能用输入里列出的，最多 4 个",
    )
