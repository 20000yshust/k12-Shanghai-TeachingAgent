# 作者: Niles Yang，商用必究
"""调用入口：重试、兜底、决策日志。"""

from __future__ import annotations

import asyncio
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
    RATE_LIMIT_WAITS,
    REWRITTEN,
    RUNNING,
    THOUGHT_KEEP,
    Change,
    Fallback,
    InMemoryDecisionLog,
    at_work,
    invoke,
    thinking_of,
    to_row,
)
from app.llm import usage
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


def crowded() -> LLMError:
    return LLMError("模型接口限流，请稍后再试（429）", retryable=True, status=429)


async def test_a_rate_limit_is_waited_out_patiently_instead_of_falling_back_at_once():
    """限流和别的出错不一样：接口的并发上限跟账号余额挂钩，挤到了要多等几回。

    放弃得太快，孩子看到的就是兜底的话，比多等几秒糟得多。
    """
    log, sleep = InMemoryDecisionLog(), SleepSpy()
    outcome = await invoke(
        ScriptedProvider([COACH_OK], errors=[crowded(), crowded(), crowded(), None]),
        ask_coach(),
        student_id=7,
        log=log,
        sleep=sleep,
        fallback=COACH_FALLBACK,
    )

    assert outcome.value.reply == "先看看已知条件。" and not outcome.used_fallback
    assert sleep.waited == [1, 2, 4] and log.entries[0].attempts == 4


async def test_when_waiting_out_a_rate_limit_fails_the_fallback_takes_over():
    log, sleep = InMemoryDecisionLog(), SleepSpy()
    provider = ScriptedProvider([COACH_OK], errors=[crowded()] * 8)
    outcome = await invoke(
        provider, ask_coach(), student_id=7, log=log, sleep=sleep, fallback=COACH_FALLBACK
    )

    assert outcome.used_fallback
    assert sleep.waited == list(RATE_LIMIT_WAITS)  # 一共等 15 秒
    assert log.entries[0].attempts == len(RATE_LIMIT_WAITS) + 1


async def test_a_call_that_belongs_to_a_practice_shows_who_is_working_on_it():
    """界面轮询时拿这个显示“进行到哪一步了”：挂在练习上的调用才算，调用完了就撤。"""
    entered, let_go = asyncio.Event(), asyncio.Event()

    class Held(ScriptedProvider):
        async def chat(self, messages, **options):
            entered.set()
            await let_go.wait()
            return await super().chat(messages, **options)

    provider = Held([COACH_OK])
    waiting = asyncio.create_task(
        invoke(provider, ask_coach(), student_id=7, session_id=12, sleep=SleepSpy())
    )
    await entered.wait()
    assert at_work(12) == [{"role": "教练", "task": "tutor", "count": 1}]

    let_go.set()
    await waiting
    assert at_work(12) == []
    # 不挂在练习上的调用（练习卷、后台备题）不显示：没人盯着屏幕等它。
    await invoke(ScriptedProvider([COACH_OK]), ask_coach(), student_id=7, sleep=SleepSpy())
    assert at_work(12) == []


async def test_a_practice_can_show_what_the_model_is_thinking_while_it_waits():
    """界面轮询时拿这个摆“在想……”：挂在练习上的调用才算，调用完了就撤。"""
    entered, let_go = asyncio.Event(), asyncio.Event()

    class Thinking(ScriptedProvider):
        async def chat(self, messages, **options):
            usage.note_reasoning("先看条件……")
            entered.set()
            await let_go.wait()
            usage.note_reasoning("再换个角度。")
            return await super().chat(messages, **options)

    provider = Thinking([COACH_OK])
    waiting = asyncio.create_task(
        invoke(provider, ask_coach(), student_id=7, session_id=12, sleep=SleepSpy())
    )
    await entered.wait()
    [shown] = thinking_of(12)
    assert (shown["role"], shown["task"]) == ("教练", "tutor")
    assert shown["chars"] == 6 and shown["text"] == "先看条件……"
    assert 0 <= shown["seconds"] < 5

    let_go.set()
    await waiting
    assert thinking_of(12) == []
    # 不挂在练习上的调用（练习卷、后台备题）不留：没人盯着屏幕等它。
    await invoke(Thinking([COACH_OK]), ask_coach(), student_id=7, sleep=SleepSpy())
    assert thinking_of(12) == []


async def test_only_the_last_stretch_of_a_long_thought_is_kept():
    entered, let_go = asyncio.Event(), asyncio.Event()

    class Rambling(ScriptedProvider):
        async def chat(self, messages, **options):
            usage.note_reasoning("甲" * 10_000)
            usage.note_reasoning("乙" * 10)
            entered.set()
            await let_go.wait()
            return await super().chat(messages, **options)

    waiting = asyncio.create_task(
        invoke(Rambling([COACH_OK]), ask_coach(), student_id=7, session_id=12, sleep=SleepSpy())
    )
    await entered.wait()
    [shown] = thinking_of(12)
    assert shown["chars"] == 10_010  # 一共想了多少照实说
    assert len(shown["text"]) == THOUGHT_KEEP  # 留下的只有最后一段
    assert shown["text"].endswith("乙" * 10)
    let_go.set()
    await waiting
