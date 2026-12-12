"""兜底：每个角色拿不到模型结果时，确定要顶上去的东西。全是写死的，不靠模型。

兜底不是"假装成功"。每一样都带着明确的失败标记，让流程知道该转人工、该作废，还是该跳过。
"""

from __future__ import annotations

from collections.abc import Sequence

from app.agents.schemas import (
    CoachAction,
    CoachTurn,
    GradingResult,
    PaperPage,
    QuestionTag,
    SessionSummary,
    SummaryError,
    TranscribedQuestion,
    TranscribedWork,
    Verification,
)
from app.harness.invoke import Fallback
from app.llm.base import StructuredOutputError

COACH_FALLBACK_REPLY = "我这边卡了一下。你先按自己的思路往下做一步，做完告诉我。"
READ_FAILED = "模型没能读出这张图"
GRADE_FAILED = "模型没能完成批改"
VERIFY_FAILED = "验题员没能解出这道题"
# 出题员连着失败两次后对学生说的话。没有哪道题能适合所有知识点，所以不硬塞。
SETTER_GAVE_UP = "我一时想不出合适的题。你可以拍一道自己想练的题，我们来练它。"


def coach_fallback() -> Fallback[CoachTurn]:
    """教练没回话：用一句固定的鼓励顶上，下一步仍然是继续当前题目。"""
    return Fallback(
        CoachTurn(
            reply=COACH_FALLBACK_REPLY,
            next_action=CoachAction.CONTINUE_PROBLEM,
            reason="模型没有回话，用固定的话顶上",
        ),
        "教练没有回话",
    )


# 下一步的说法是流程里的叫法，换成教练的决定。
_DEFAULT_ACTIONS = {
    "step_up": CoachAction.NEXT_PROBLEM,
    "next_problem": CoachAction.NEXT_PROBLEM,
    "give_hint": CoachAction.GIVE_HINT,
}


def salvage_reply(failure: Exception, *, default_next: str) -> CoachTurn | None:
    """教练没写成 JSON，但好好说了一段话：话照用，下一步用代码给的默认决定。

    下一步本来就该由代码定，所以丢不了什么。回的是空话、或者回的是一段写坏的 JSON，就不救：
    那种话不能直接给孩子看。
    """
    if not isinstance(failure, StructuredOutputError):
        return None
    words = failure.raw.strip()
    if not words or len(words) > 400 or words.startswith(("{", "[", "```")):
        return None
    return CoachTurn(
        reply=words,
        next_action=_DEFAULT_ACTIONS.get(default_next, CoachAction.CONTINUE_PROBLEM),
        reason="模型没有写成 JSON，只说了话；下一步用了系统的默认决定",
    )


def work_reading_fallback() -> Fallback[TranscribedWork]:
    """没读出手写作答：一行都不给，标上看不清，由流程请学生自己检查或打字。"""
    return Fallback(TranscribedWork(lines=[], unclear=[READ_FAILED]), READ_FAILED)


def question_reading_fallback() -> Fallback[TranscribedQuestion]:
    """没读出题目：题干留空，由流程请学生打字或换一张照片。"""
    return Fallback(TranscribedQuestion(stem="", unclear=[READ_FAILED]), READ_FAILED)


def paper_reading_fallback() -> Fallback[PaperPage]:
    """没读出这一页试卷：一道题都不给，标上看不清。整份卷子一题都没读出来时，流程请家长换照片或重读。"""
    return Fallback(PaperPage(questions=[], unclear=[READ_FAILED]), READ_FAILED)


def tagging_fallback(tier: int) -> Fallback[QuestionTag]:
    """没标出知识点：留空、把握为 0，流程会把它记成"待补"。档位用代码按学生定的那个。"""
    return Fallback(
        QuestionTag(kp_ids=[], difficulty_tier=tier, question_type="解答题", confidence=0.0),
        "模型没有标出知识点，留空待补",
    )


def grading_fallback() -> Fallback[GradingResult]:
    """没能批改：一个步骤都不给。批改把关看到空步骤会转人工，不会把"没批"当成"做错"。"""
    return Fallback(
        GradingResult(final_correct=False, first_error_step=None, error_type="other", steps=[]),
        GRADE_FAILED,
    )


def verification_fallback() -> Fallback[Verification]:
    """验题员没解出来：按不合格处理，这道题作废。宁可不出，也不出没验过的题。"""
    return Fallback(Verification(verdict="fail", reasons=[VERIFY_FAILED]), VERIFY_FAILED)


def summary_fallback(
    *, what_practised: Sequence[str], errors: Sequence[tuple[str, str]] = ()
) -> Fallback[SessionSummary]:
    """记忆管理员没写小结：用代码已经记下的事实拼一份，不加任何推测。

    errors 是 (知识点编号, 错因编号)。这里出现的全部是流程里真实发生过的。
    """
    summary = SessionSummary(
        what_practised=list(what_practised),
        errors=[SummaryError(kp_id=kp_id, error_type=error_type) for kp_id, error_type in errors],
        next_suggestion="这次的小结没能写成。",
    )
    return Fallback(summary, "记忆管理员没有写小结，用代码记下的事实顶上")
