# 作者: Niles Yang，商用必究
"""兜底：每一样都是确定的，带着失败标记，而且过了关卡不会惹出新问题。"""

from __future__ import annotations

import pytest

from app.agents.roles import (
    coach_request,
    grading_request,
    question_reading_request,
    summary_request,
    tagging_request,
    verification_request,
    work_reading_request,
)
from app.agents.schemas import CoachAction, DraftQuestion
from app.grades import grade_label
from app.harness.guards import (
    COACH_FALLBACK_REPLY,
    SETTER_GAVE_UP,
    check_coach_turn,
    check_grading,
    check_new_question,
    check_summary,
    coach_fallback,
    grading_fallback,
    question_reading_fallback,
    summary_fallback,
    tagging_fallback,
    verification_fallback,
    work_reading_fallback,
)
from app.harness.invoke import FALLBACK, Change, invoke
from app.llm.images import image_part
from app.llm.scripted import ScriptedProvider
from app.llm.types import LLMError
from app.packs import load_subject_pack, stage_for_grade

PACK = load_subject_pack("math")
SIXTH = grade_label(6)


async def no_wait(seconds: float) -> None:
    return None


def ask_coach():
    return coach_request(
        PACK,
        stage_for_grade(6),
        coach_name="阿基米德",
        student_name="小舟",
        grade_label=SIXTH,
        context="## 默认下一步\ncontinue_problem",
    )


def a_failing_provider():
    return ScriptedProvider(["{}"], errors=[LLMError("接口不通")] * 5)


def test_the_coach_fallback_keeps_the_child_working_and_never_gives_the_answer():
    fallback = coach_fallback()
    turn = fallback.value
    assert turn.next_action is CoachAction.CONTINUE_PROBLEM and turn.hint_level is None
    assert turn.reply == COACH_FALLBACK_REPLY
    verdict = check_coach_turn(turn, final_answer="$x=2$", solution_steps=["所以 $x=2$"])
    assert verdict.changes == []


def test_the_reading_fallbacks_give_no_lines_and_say_why():
    work, question = work_reading_fallback(), question_reading_fallback()
    assert work.value.lines == [] and work.value.unclear
    assert question.value.stem == "" and question.value.unclear


def test_the_tagging_fallback_leaves_the_knowledge_points_empty():
    tag = tagging_fallback(3).value
    assert tag.kp_ids == [] and tag.confidence == 0 and tag.difficulty_tier == 3


def test_the_grading_fallback_goes_to_a_human_and_is_not_mistaken_for_a_wrong_answer():
    fallback = grading_fallback()
    verdict = check_grading(fallback.value, PACK)
    assert verdict.needs_confirmation
    assert verdict.result.final_correct is False and verdict.result.steps == []
    assert "没能完成批改" in fallback.reason


def test_the_verification_fallback_voids_the_question():
    verdict = check_new_question(
        DraftQuestion(stem="q", solution_steps=["s"], final_answer="1"),
        verification_fallback().value,
    )
    assert not verdict.accepted


def test_the_summary_fallback_contains_only_what_the_code_recorded():
    fallback = summary_fallback(what_practised=["一元一次方程"], errors=[("M6-01", "operation")])
    summary = fallback.value
    assert summary.what_practised == ["一元一次方程"]
    assert [(error.kp_id, error.error_type) for error in summary.errors] == [("M6-01", "operation")]
    assert summary.memory_notes == [] and summary.effective_explanations == []
    checked, changes = check_summary(summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids())
    assert checked is summary and changes == []


def test_the_setters_way_out_tells_the_child_what_to_do_instead():
    assert "拍" in SETTER_GAVE_UP


def fallback_cases():
    """每个角色的请求，配上它的兜底。"""
    image = image_part(b"x")
    return [
        (ask_coach(), coach_fallback()),
        (work_reading_request(PACK, images=[image]), work_reading_fallback()),
        (question_reading_request(PACK, images=[image]), question_reading_fallback()),
        (tagging_request(PACK, question_text="q"), tagging_fallback(2)),
        (
            grading_request(PACK, question="q", reference_solution="a", images=[image]),
            grading_fallback(),
        ),
        (verification_request(PACK, stem="q", grade_label=SIXTH), verification_fallback()),
        (
            summary_request(PACK, transcript="做了两题"),
            summary_fallback(what_practised=["一元一次方程"]),
        ),
    ]


@pytest.mark.parametrize(
    ("sent", "fallback"), fallback_cases(), ids=lambda value: type(value).__name__
)
async def test_every_fallback_flows_through_invoke_when_the_model_is_down(sent, fallback):
    outcome = await invoke(
        a_failing_provider(), sent, student_id=1, fallback=fallback, sleep=no_wait
    )
    assert outcome.used_fallback and outcome.value == fallback.value
    assert isinstance(outcome.value, sent.spec.schema)
    assert outcome.entry.status == FALLBACK and outcome.entry.attempts == 1
    assert outcome.entry.changes == [Change("fallback", fallback.reason)]
