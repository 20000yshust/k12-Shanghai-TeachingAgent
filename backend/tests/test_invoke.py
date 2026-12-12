"""调用入口：重试、兜底、决策日志。"""

from __future__ import annotations

import json

import pytest

from app.agents.roles import coach_request, summary_request
from app.agents.schemas import CoachTurn, SessionSummary
from app.grades import grade_label
from app.harness.invoke import (
    ACCEPTED,
    BACKOFF_SECONDS,
    FAILED,
    FALLBACK,
    REWRITTEN,
    RUNNING,
    Change,
    Fallback,
    InMemoryDecisionLog,
    invoke,
    to_row,
)
from app.llm.scripted import ScriptedProvider
from app.llm.types import LLMError
from app.packs import load_subject_pack, stage_for_grade

PACK = load_subject_pack("math")
COACH_OK = '{"reply": "先看看已知条件。", "next_action": "continue_problem", "reason": ""}'
COACH_FALLBACK = Fallback(
    CoachTurn(reply="你先自己做一步，做完告诉我。", next_action="continue_problem"),
    "教练没有回话，用固定的话顶上",
)


def ask_coach():
    return coach_request(
        PACK,
        stage_for_grade(6),
        coach_name="阿基米德",
        student_name="小舟",
        grade_label=grade_label(6),
        context="## 默认下一步\ncontinue_problem",
    )


def retryable() -> LLMError:
    return LLMError("接口超时", retryable=True)


class SleepSpy:
    """替掉真正的等待，并记下本来要等多久。"""

    def __init__(self) -> None:
        self.waited: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waited.append(seconds)


async def test_a_good_reply_is_recorded_and_left_open_until_the_guards_finish():
    log, sleep = InMemoryDecisionLog(), SleepSpy()
    outcome = await invoke(
        ScriptedProvider([COACH_OK]),
        ask_coach(),
        student_id=7,
        session_id=3,
        log=log,
        sleep=sleep,
    )
    assert outcome.value.reply == "先看看已知条件。" and not outcome.used_fallback
    entry = log.entries[0]
    assert (entry.student_id, entry.role, entry.session_id, entry.attempts) == (7, "教练", 3, 1)
    assert entry.status == RUNNING and entry.proposal and not entry.final
    assert sleep.waited == []
    # 把关后回填：没改动的算"采纳"。
    final = outcome.finalise()
    assert final is outcome.value and entry.status == ACCEPTED and entry.final


async def test_a_retryable_failure_is_retried_after_a_short_wait():
    log, sleep = InMemoryDecisionLog(), SleepSpy()
    outcome = await invoke(
        ScriptedProvider([COACH_OK], errors=[retryable(), None]),
        ask_coach(),
        student_id=7,
        log=log,
        sleep=sleep,
        fallback=COACH_FALLBACK,
    )
    assert outcome.value.reply == "先看看已知条件。" and not outcome.used_fallback
    assert outcome.entry.attempts == 2 and outcome.entry.error == ""
    assert sleep.waited == [BACKOFF_SECONDS[0]]


async def test_a_permanent_failure_is_not_retried_and_uses_the_fallback():
    log, sleep = InMemoryDecisionLog(), SleepSpy()
    provider = ScriptedProvider([COACH_OK], errors=[LLMError("密钥不对")])
    outcome = await invoke(
        provider, ask_coach(), student_id=7, log=log, sleep=sleep, fallback=COACH_FALLBACK
    )
    assert outcome.used_fallback and outcome.value.reply == "你先自己做一步，做完告诉我。"
    assert len(provider.seen) == 1 and outcome.entry.attempts == 1
    assert sleep.waited == []
    assert outcome.entry.status == FALLBACK and "密钥不对" in outcome.entry.error
    assert outcome.entry.changes == [Change("fallback", COACH_FALLBACK.reason)]


async def test_retries_run_out_and_then_the_fallback_takes_over():
    log, sleep = InMemoryDecisionLog(), SleepSpy()
    outcome = await invoke(
        ScriptedProvider([COACH_OK], errors=[retryable(), retryable(), retryable()]),
        ask_coach(),
        student_id=7,
        log=log,
        sleep=sleep,
        fallback=COACH_FALLBACK,
    )
    assert outcome.used_fallback and outcome.entry.attempts == 3
    assert sleep.waited == list(BACKOFF_SECONDS)
    assert outcome.entry.status == FALLBACK


async def test_a_reply_that_never_matches_the_format_goes_straight_to_the_fallback():
    log = InMemoryDecisionLog()
    provider = ScriptedProvider(["我不知道"])
    outcome = await invoke(
        provider,
        ask_coach(),
        student_id=7,
        log=log,
        sleep=SleepSpy(),
        fallback=COACH_FALLBACK,
    )
    # 格式重试已经在模型接口那一层做了三次，这里不再重复。
    assert len(provider.seen) == 3 and outcome.entry.attempts == 1
    assert outcome.used_fallback and outcome.entry.status == FALLBACK
    assert "我不知道" in outcome.entry.proposal and "CoachTurn" in outcome.entry.error


async def test_without_a_fallback_the_error_reaches_the_caller_and_is_logged_as_failed():
    log = InMemoryDecisionLog()
    with pytest.raises(LLMError):
        await invoke(
            ScriptedProvider([COACH_OK], errors=[retryable(), retryable(), retryable()]),
            ask_coach(),
            student_id=7,
            log=log,
            sleep=SleepSpy(),
        )
    assert log.entries[0].status == FAILED and "接口超时" in log.entries[0].error


async def test_finalise_records_what_the_guards_changed():
    log = InMemoryDecisionLog()
    outcome = await invoke(
        ScriptedProvider([COACH_OK]), ask_coach(), student_id=7, log=log, sleep=SleepSpy()
    )
    fixed = CoachTurn(reply="再自己试试。", next_action="continue_problem")
    final = outcome.finalise(fixed, [Change("no_answer_leak", "回复里出现了最终答案")])
    assert final is fixed and outcome.value is fixed
    entry = log.entries[0]
    assert entry.status == REWRITTEN
    assert json.loads(entry.proposal)["reply"] == "先看看已知条件。"
    assert json.loads(entry.final)["reply"] == "再自己试试。"
    assert entry.changes == [Change("no_answer_leak", "回复里出现了最终答案")]


async def test_a_fallback_result_passes_through_finalise_untouched():
    outcome = await invoke(
        ScriptedProvider([COACH_OK], errors=[retryable(), retryable(), retryable()]),
        ask_coach(),
        student_id=7,
        log=InMemoryDecisionLog(),
        sleep=SleepSpy(),
        fallback=COACH_FALLBACK,
    )
    other = CoachTurn(reply="别的", next_action="end_session")
    assert outcome.finalise(other, [Change("x", "y")]) is outcome.value
    assert outcome.entry.status == FALLBACK


async def test_a_log_row_is_plain_data_that_can_be_stored():
    log = InMemoryDecisionLog()
    outcome = await invoke(
        ScriptedProvider(["{}"]),
        summary_request(PACK, transcript="做了两题"),
        student_id=2,
        log=log,
        sleep=SleepSpy(),
    )
    outcome.finalise()
    assert isinstance(outcome.value, SessionSummary)
    row = to_row(log.entries[0])
    assert json.loads(json.dumps(row, default=str))["role"] == "记忆管理员"
