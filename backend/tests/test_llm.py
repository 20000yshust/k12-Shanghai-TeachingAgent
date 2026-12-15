# 作者: Niles Yang，商用必究
from __future__ import annotations

import math

import pytest

from app.agents.schemas import CoachTurn, GradingResult
from app.llm.base import JSON_REMINDER, LLMError, StructuredOutputError, extract_json
from app.llm.mock import EMBEDDING_DIMENSIONS, MockProvider
from app.llm.scripted import ScriptedProvider
from app.llm.types import JsonFormat
from app.llm.usage import InMemoryRecorder, LoggingProvider, call_context

VALID = (
    '{"reply": "先画一个受力图试试。", "next_action": "give_hint", "hint_level": 1, '
    '"target": "", "student_state": "stuck", "reason": ""}'
)


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True)) / (
        math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('好的，结果如下：\n{"a": 1}\n希望有帮助', {"a": 1}),
        ("[1, 2, 3]", [1, 2, 3]),
    ],
)
def test_extract_json_tolerates_fences_and_extra_text(text, expected):
    assert extract_json(text) == expected


def test_extract_json_rejects_text_without_json():
    with pytest.raises(ValueError):
        extract_json("我不知道")


async def test_mock_returns_data_matching_the_schema():
    provider = MockProvider()
    turn = await provider.chat_structured(CoachTurn, [{"role": "user", "content": "你好"}])
    assert isinstance(turn, CoachTurn)
    grading = await provider.chat_structured(GradingResult, [{"role": "user", "content": "批改"}])
    assert isinstance(grading.steps, list) and grading.steps[0].index == 1


async def test_structured_retries_with_the_error_and_then_recovers():
    provider = ScriptedProvider(["这不是 JSON", VALID])
    turn = await provider.chat_structured(CoachTurn, [{"role": "user", "content": "你好"}])
    assert turn.hint_level == 1
    assert len(provider.seen) == 2
    # 第二次调用时，模型要看到自己的坏输出和具体的错误原因。
    second = provider.seen[1]
    assert second[-2] == {"role": "assistant", "content": "这不是 JSON"}
    assert "不合格" in second[-1]["content"]


async def test_an_empty_reply_is_asked_again_from_the_start():
    """开着思考时模型有时只想不答，回一段空的。带着这句空话重试还是空的，所以不带上一轮，从头再问。"""
    provider = ScriptedProvider(["", "   ", VALID])
    turn = await provider.chat_structured(CoachTurn, [{"role": "user", "content": "你好"}])
    assert turn.hint_level == 1
    second, third = provider.seen[1], provider.seen[2]
    assert len(second) == len(third)  # 第二次也是空的，第三次没有在它后面接着问
    assert all(message["role"] != "assistant" for message in second)
    assert "模型回了一段空的" in second[-1]["content"]


@pytest.mark.parametrize("cut_off", ["", '{"reply": "写到一半'])
async def test_a_reply_cut_off_by_the_output_limit_is_not_asked_again(cut_off):
    """想着想着到了输出上限，一个字没写出来，或者只写了半截。一样的问法再问一遍，
    多半还是想到上限（真实模型上连着两回都是这样，每回五分钟）：不重试，马上交给调用方。"""
    provider = ScriptedProvider([cut_off, VALID], finish=["length"])
    with pytest.raises(StructuredOutputError) as caught:
        await provider.chat_structured(CoachTurn, [{"role": "user", "content": "你好"}])
    assert len(provider.seen) == 1
    assert "输出上限" in str(caught.value)
    assert "被截断" in caught.value.errors


async def test_the_format_is_reminded_again_at_the_end_of_the_last_message():
    """JSON 要求写在岗位说明最前面，隔着一大段话。最后一条消息的末尾再嘱咐一遍。"""
    provider = ScriptedProvider([VALID])
    await provider.chat_structured(CoachTurn, [{"role": "user", "content": "学生做对了。"}])
    assert provider.seen[0][-1]["content"].endswith(JSON_REMINDER)
    assert "学生做对了。" in provider.seen[0][-1]["content"]

    pictures = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]
    grading = '{"final_correct": true, "error_type": "other", "steps": []}'
    provider = ScriptedProvider([grading])
    await provider.chat_structured(
        GradingResult,
        [
            {"role": "system", "content": "你是批改员。"},
            {"role": "user", "content": [*pictures, {"type": "text", "text": "批改这张图。"}]},
        ],
    )
    assert provider.seen[0][-1]["content"][-1] == {"type": "text", "text": JSON_REMINDER}


async def test_structured_gives_up_after_max_retries():
    provider = ScriptedProvider(["不知道", "还是不知道", "依然不知道"])
    with pytest.raises(StructuredOutputError) as info:
        await provider.chat_structured(
            CoachTurn, [{"role": "user", "content": "你好"}], max_retries=2
        )
    assert len(provider.seen) == 3
    assert "依然不知道" in info.value.raw


async def test_the_last_reply_with_content_is_kept_for_the_caller():
    provider = ScriptedProvider(['{"reply": "好', "", "  "])
    with pytest.raises(StructuredOutputError) as info:
        await provider.chat_structured(CoachTurn, [{"role": "user", "content": "你好"}])
    assert info.value.raw == '{"reply": "好'  # 后两次是空的，不算


async def test_plain_chat_without_json_format_is_not_wrapped():
    result = await MockProvider().chat([{"role": "user", "content": "在吗"}])
    assert "模拟" in result.content


async def test_mock_embeddings_put_similar_text_close():
    base, similar, different = await MockProvider().embed(
        ["浮力计算题", "浮力的计算", "英语时态练习"]
    )
    assert len(base) == EMBEDDING_DIMENSIONS
    assert cosine(base, similar) > cosine(base, different)


async def test_usage_is_recorded_with_purpose_role_and_student():
    recorder = InMemoryRecorder()
    provider = LoggingProvider(MockProvider(), recorder)
    with call_context(purpose="grading", role="批改员", student_id=7):
        await provider.chat([{"role": "user", "content": "批改"}])
    with call_context(purpose="connectivity_test", role="系统"):
        await provider.embed(["测试"])
    assert [(record.context.purpose, record.context.student_id) for record in recorder.records] == [
        ("grading", 7),
        ("connectivity_test", None),
    ]
    grading = recorder.records[0]
    assert grading.context.role == "批改员"
    assert grading.success and grading.input_tokens > 0 and grading.latency_ms >= 0


async def test_failed_calls_are_recorded_and_reraised():
    recorder = InMemoryRecorder()
    provider = LoggingProvider(MockProvider(fail_times=1), recorder)
    with pytest.raises(LLMError):
        await provider.chat([{"role": "user", "content": "批改"}])
    assert len(recorder.records) == 1
    failure = recorder.records[0]
    assert failure.success is False and "模拟的调用失败" in failure.error


async def test_probe_on_mock_reports_everything_supported():
    capabilities = await MockProvider().probe(context_window=8192)
    assert capabilities.chat and capabilities.vision and capabilities.json_schema
    assert capabilities.thinking
    assert capabilities.context_window == 8192 and capabilities.is_mock


def test_json_format_carries_the_schema():
    fmt = JsonFormat("probe", {"type": "object"})
    assert fmt.name == "probe" and fmt.schema == {"type": "object"}
