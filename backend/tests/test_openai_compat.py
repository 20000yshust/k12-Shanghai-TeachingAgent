"""用一个不联网的假服务，把 OpenAI 兼容实现的真实调用路径走一遍。

这些测试不经过模拟模型，而是经过真实的 openai 库和 HTTP 层，
所以库升级后接口有变化，这里会先报错。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest

from app.agents.schemas import CoachTurn
from app.llm.images import image_part, text_part
from app.llm.openai_compat import OpenAICompatProvider
from app.llm.types import NO_THINKING, JsonFormat, LLMError, Thinking

Handler = Callable[[httpx.Request], httpx.Response]


def completion(
    content: str,
    *,
    prompt_tokens: int = 12,
    completion_tokens: int = 6,
    reasoning_tokens: int = 0,
) -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": "fake-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
        },
    }


def error_body(message: str, kind: str = "invalid_request_error") -> dict:
    return {"error": {"message": message, "type": kind, "code": kind}}


def make_provider(handler: Handler, **kwargs) -> tuple[OpenAICompatProvider, list[dict]]:
    """返回接口实例，以及假服务收到的每个请求体。"""
    bodies: list[dict] = []

    def record(request: httpx.Request) -> httpx.Response:
        if request.content:
            bodies.append(json.loads(request.content))
        return handler(request)

    transport = httpx.MockTransport(record)
    client = httpx.AsyncClient(transport=transport)
    settings = {"base_url": "https://fake.invalid/v1", "api_key": "sk-test", "model": "fake-model"}
    settings.update(kwargs)
    return OpenAICompatProvider(http_client=client, **settings), bodies


async def test_chat_parses_content_usage_and_finish_reason():
    provider, bodies = make_provider(
        lambda request: httpx.Response(200, json=completion("连接成功"))
    )
    result = await provider.chat(
        [{"role": "user", "content": "你好"}], temperature=0.2, max_tokens=16
    )
    assert result.content == "连接成功"
    assert result.usage.input_tokens == 12 and result.usage.output_tokens == 6
    assert result.finish_reason == "stop" and result.model == "fake-model"
    assert result.latency_ms >= 0
    assert bodies[0]["model"] == "fake-model"
    assert bodies[0]["messages"] == [{"role": "user", "content": "你好"}]
    assert bodies[0]["temperature"] == 0.2 and bodies[0]["max_tokens"] == 16
    assert "response_format" not in bodies[0]


async def test_json_schema_mode_is_used_first():
    provider, bodies = make_provider(
        lambda request: httpx.Response(200, json=completion('{"ok": true}'))
    )
    result = await provider.chat(
        [{"role": "user", "content": "输出 JSON"}],
        json_format=JsonFormat("probe", {"type": "object"}),
    )
    assert result.content == '{"ok": true}'
    assert bodies[0]["response_format"]["type"] == "json_schema"
    assert bodies[0]["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert provider.json_mode == "schema"


async def test_json_mode_steps_down_when_the_endpoint_rejects_it():
    def rejecting_json_schema(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["response_format"]["type"] == "json_schema":
            return httpx.Response(
                400, json=error_body("response_format json_schema is not supported")
            )
        return httpx.Response(200, json=completion('{"ok": true}'))

    provider, bodies = make_provider(rejecting_json_schema)
    result = await provider.chat(
        [{"role": "user", "content": "输出 JSON"}],
        json_format=JsonFormat("probe", {"type": "object"}),
    )
    assert result.content == '{"ok": true}'
    assert [body["response_format"]["type"] for body in bodies] == ["json_schema", "json_object"]
    assert provider.json_mode == "object"


async def test_json_mode_falls_back_to_prompt_only_then_remembers_it():
    def rejecting_every_json_mode(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json=error_body("Unsupported parameter: response_format"))

    provider, bodies = make_provider(rejecting_every_json_mode)
    with pytest.raises(LLMError) as info:
        await provider.chat(
            [{"role": "user", "content": "输出 JSON"}],
            json_format=JsonFormat("probe", {"type": "object"}),
        )
    assert info.value.status == 400
    assert [body.get("response_format", {}).get("type", "none") for body in bodies] == [
        "json_schema",
        "json_object",
        "none",
    ]


async def test_an_unrelated_400_is_not_mistaken_for_a_json_mode_problem():
    provider, bodies = make_provider(
        lambda request: httpx.Response(400, json=error_body("model not found"))
    )
    with pytest.raises(LLMError) as info:
        await provider.chat([{"role": "user", "content": "hi"}], json_format=JsonFormat("p", {}))
    assert info.value.status == 400 and "model not found" in str(info.value)
    assert len(bodies) == 1


@pytest.mark.parametrize(
    ("status", "kind", "message", "retryable"),
    [
        (401, "authentication_error", "invalid api key", False),
        (404, "invalid_request_error", "model not found", False),
        (500, "server_error", "internal error", True),
    ],
)
async def test_http_errors_are_reported_with_status_and_retryability(
    status, kind, message, retryable
):
    provider, _ = make_provider(
        lambda request: httpx.Response(status, json=error_body(message, kind))
    )
    with pytest.raises(LLMError) as info:
        await provider.chat([{"role": "user", "content": "hi"}])
    assert info.value.status == status
    assert info.value.retryable is retryable
    assert message in str(info.value)


async def test_rate_limit_is_retryable():
    provider, _ = make_provider(lambda request: httpx.Response(429, json=error_body("slow down")))
    with pytest.raises(LLMError) as info:
        await provider.chat([{"role": "user", "content": "hi"}])
    assert info.value.retryable and info.value.status == 429
    assert "限流" in str(info.value)


async def test_connection_failure_is_retryable():
    def disconnect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    provider, _ = make_provider(disconnect)
    with pytest.raises(LLMError) as info:
        await provider.chat([{"role": "user", "content": "hi"}])
    assert info.value.retryable and "连不上模型接口" in str(info.value)


async def test_timeout_is_retryable():
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    provider, _ = make_provider(hang)
    with pytest.raises(LLMError) as info:
        await provider.chat([{"role": "user", "content": "hi"}])
    assert info.value.retryable and "超时" in str(info.value)


async def test_stream_yields_text_pieces_in_order():
    chunks = [
        {"delta": {"content": "先画"}},
        {"delta": {"content": "一个"}},
        {"delta": {"content": "受力图。"}},
        {"delta": {}, "finish_reason": "stop"},
    ]
    events = [
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "model": "fake-model",
            "choices": [{"index": 0, **chunk}],
        }
        for chunk in chunks
    ]
    wire = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"

    provider, bodies = make_provider(
        lambda request: httpx.Response(
            200, content=wire.encode(), headers={"content-type": "text/event-stream"}
        )
    )
    pieces = [
        piece async for piece in provider.chat_stream([{"role": "user", "content": "卡住了"}])
    ]
    assert "".join(pieces) == "先画一个受力图。"
    assert bodies[0]["stream"] is True


async def test_images_are_sent_as_url_parts():
    provider, bodies = make_provider(lambda request: httpx.Response(200, json=completion("47")))
    await provider.chat(
        [
            {
                "role": "user",
                "content": [text_part("图里是什么数字？"), image_part(b"abc", "image/png")],
            }
        ]
    )
    parts = bodies[0]["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "图里是什么数字？"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,YWJj"


async def test_structured_output_through_the_real_client():
    reply = '```json\n{"reply": "试试看。", "next_action": "continue_problem"}\n```'
    provider, bodies = make_provider(lambda request: httpx.Response(200, json=completion(reply)))
    turn = await provider.chat_structured(CoachTurn, [{"role": "user", "content": "你好"}])
    assert turn.reply == "试试看。"
    assert bodies[0]["messages"][0]["role"] == "system"
    assert "JSON Schema" in bodies[0]["messages"][0]["content"]


async def test_embeddings_are_returned_in_input_order():
    def embedding_response(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        # 故意倒着返回，接口实现必须按 index 排回输入顺序。
        data = [
            {"object": "embedding", "index": index, "embedding": [float(len(text)), 1.0]}
            for index, text in reversed(list(enumerate(inputs)))
        ]
        return httpx.Response(200, json={"object": "list", "data": data, "model": "fake-embedding"})

    provider, bodies = make_provider(embedding_response, embedding_model="fake-embedding")
    vectors = await provider.embed(["a", "longer"])
    assert vectors == [[1.0, 1.0], [6.0, 1.0]]
    assert bodies[0]["model"] == "fake-embedding"


async def test_embeddings_require_a_model_name():
    provider, _ = make_provider(lambda request: httpx.Response(200, json={}))
    with pytest.raises(LLMError):
        await provider.embed(["a"])


def test_a_missing_key_is_refused_up_front():
    with pytest.raises(LLMError):
        OpenAICompatProvider(base_url="https://fake.invalid", api_key="", model="m")


def _body_of(bodies: list[dict]) -> dict:
    return bodies[-1]


async def test_thinking_is_sent_as_the_deepseek_style_body():
    provider, bodies = make_provider(lambda request: httpx.Response(200, json=completion("OK")))
    await provider.chat([{"role": "user", "content": "hi"}], thinking=Thinking(True, "high"))
    body = _body_of(bodies)
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"


async def test_thinking_can_be_switched_off_without_an_effort():
    provider, bodies = make_provider(lambda request: httpx.Response(200, json=completion("OK")))
    await provider.chat([{"role": "user", "content": "hi"}], thinking=NO_THINKING)
    body = _body_of(bodies)
    assert body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body


async def test_no_thinking_key_is_sent_when_the_caller_says_nothing():
    provider, bodies = make_provider(lambda request: httpx.Response(200, json=completion("OK")))
    await provider.chat([{"role": "user", "content": "hi"}])
    assert "thinking" not in _body_of(bodies)


async def test_an_endpoint_that_rejects_thinking_is_retried_once_and_remembered():
    calls: list[dict] = []

    def rejecting(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "thinking" in body:
            return httpx.Response(
                400, json=error_body("Unrecognized request argument supplied: thinking")
            )
        return httpx.Response(200, json=completion("OK"))

    provider, _ = make_provider(rejecting)
    result = await provider.chat(
        [{"role": "user", "content": "hi"}], thinking=Thinking(True, "low")
    )
    assert result.content == "OK"
    # 第一次被拒，去掉思考参数后第二次成功。
    assert ["thinking" in body for body in calls] == [True, False]
    assert provider.thinking_supported is False
    # 以后不再发思考参数，一次就成功。
    await provider.chat([{"role": "user", "content": "hi"}], thinking=Thinking(True, "low"))
    assert "thinking" not in calls[-1] and len(calls) == 3


async def test_an_unrelated_400_is_not_blamed_on_thinking():
    provider, bodies = make_provider(
        lambda request: httpx.Response(400, json=error_body("model not found"))
    )
    with pytest.raises(LLMError) as info:
        await provider.chat([{"role": "user", "content": "hi"}], thinking=Thinking(True, "low"))
    assert "model not found" in str(info.value)
    assert len(bodies) == 1 and provider.thinking_supported is None


async def test_reasoning_tokens_are_reported_separately():
    provider, _ = make_provider(
        lambda request: httpx.Response(
            200, json=completion("OK", completion_tokens=120, reasoning_tokens=100)
        )
    )
    result = await provider.chat([{"role": "user", "content": "hi"}])
    assert result.usage.output_tokens == 120
    assert result.usage.reasoning_tokens == 100


async def test_stream_carries_the_thinking_parameter_too():
    chunk = json.dumps(
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "model": "fake-model",
            "choices": [{"index": 0, "delta": {"content": "好"}}],
        }
    )
    events = [f"data: {chunk}\n\n", "data: [DONE]\n\n"]
    provider, bodies = make_provider(
        lambda request: httpx.Response(
            200, content="".join(events).encode(), headers={"content-type": "text/event-stream"}
        )
    )
    pieces = [
        piece
        async for piece in provider.chat_stream(
            [{"role": "user", "content": "hi"}], thinking=NO_THINKING
        )
    ]
    assert pieces == ["好"]
    assert bodies[0]["thinking"] == {"type": "disabled"}


async def test_no_more_requests_than_the_cap_are_in_flight_at_once():
    """接口的并发上限跟账号余额挂钩：同时最多发 concurrency 路，超出的在应用里排队，不报错。"""
    flying = {"now": 0, "most": 0}

    async def slow(request: httpx.Request) -> httpx.Response:
        flying["now"] += 1
        flying["most"] = max(flying["most"], flying["now"])
        await asyncio.sleep(0.02)
        flying["now"] -= 1
        return httpx.Response(200, json=completion("好"))

    provider, _ = make_provider(slow, concurrency=2)
    hello = [{"role": "user", "content": "你好"}]
    await asyncio.gather(*(provider.chat(hello) for _ in range(6)))

    assert flying["most"] == 2
