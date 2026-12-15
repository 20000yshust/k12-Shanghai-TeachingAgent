# 作者: Niles Yang，商用必究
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
from app.llm.usage import reasoning_to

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


# ---------- 智谱 GLM-5.4：和 OpenAI 的标准不一样的地方（见 app/llm/dialects.py） ----------

GLM = "https://open.bigmodel.cn/api/paas/v4"
GLM_CODING = "https://open.bigmodel.cn/api/coding/paas/v4"
SAY = [{"role": "user", "content": "hi"}]
PROBE_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def glm_provider(handler: Handler, **kwargs) -> tuple[OpenAICompatProvider, list[dict]]:
    settings = {"base_url": GLM, "api_key": "test-key", "model": "glm-5.4"}
    settings.update(kwargs)
    return make_provider(handler, **settings)


def _ok(request: httpx.Request) -> httpx.Response:
    # 智谱的口现在是流式收的（见下面“想得久的模型”那一段）：要流的就回一段流。
    body = json.loads(request.content) if request.content else {}
    if body.get("stream"):
        return _wire([_event({"content": "OK"}, finish="stop")])
    return httpx.Response(200, json=completion("OK"))


async def test_glm_5_4_is_never_asked_to_switch_thinking_off():
    provider, bodies = glm_provider(_ok)
    await provider.chat(SAY, thinking=NO_THINKING)
    await provider.chat(SAY, thinking=Thinking(False, "low"))
    for body in bodies:
        # 关掉思考它会报错：改成开着、按最低一档想。
        assert body["thinking"] == {"type": "enabled"}
        assert body["reasoning_effort"] == "low"
    assert provider.thinking_supported is not False


async def test_glm_5_4_is_only_asked_for_the_three_efforts_it_knows():
    provider, bodies = glm_provider(_ok)
    for asked, sent in (("low", "low"), ("medium", "high"), ("high", "high"), ("max", "max")):
        await provider.chat(SAY, thinking=Thinking(True, asked))
        assert _body_of(bodies)["reasoning_effort"] == sent


async def test_glm_5_4_is_given_an_effort_even_when_the_caller_says_nothing():
    provider, bodies = glm_provider(_ok)
    await provider.chat(SAY)
    await provider.chat(SAY, thinking=Thinking(True))
    # 不说的话接口按 max 来，最慢最贵；这里替它定成 high。
    assert [body["reasoning_effort"] for body in bodies] == ["high", "high"]


async def test_small_calls_on_glm_get_room_for_the_thinking():
    provider, bodies = glm_provider(_ok)
    await provider.chat(SAY, max_tokens=64, thinking=NO_THINKING)
    assert _body_of(bodies)["max_tokens"] == 1024
    await provider.chat(SAY, max_tokens=64)
    assert _body_of(bodies)["max_tokens"] == 1024
    await provider.chat(SAY, max_tokens=4096)
    assert _body_of(bodies)["max_tokens"] == 4096
    # 没说上限：给到接口的最大值（见下一条）。
    await provider.chat(SAY)
    assert _body_of(bodies)["max_tokens"] == 131072


async def test_the_output_limit_is_the_most_the_interface_allows():
    """输出上限给到接口的最大值 131072（128K）：思考也算输出，给小了难题想到一半就被截成空的。"""
    for model in ("glm-5.4", "glm-5.3-flash", "glm-5.2"):
        provider, bodies = glm_provider(_ok, model=model)
        await provider.chat(SAY)
        assert _body_of(bodies)["max_tokens"] == 131072, model
    # 更早的模型上限更小，照旧给 32768。
    provider, bodies = glm_provider(_ok, model="glm-4.5-air")
    await provider.chat(SAY)
    assert _body_of(bodies)["max_tokens"] == 32768


async def test_glm_is_asked_for_plain_json_never_for_a_schema():
    provider, bodies = glm_provider(
        lambda request: _wire([_event({"content": '{"ok": true}'}, finish="stop")])
    )
    result = await provider.chat(
        SAY, json_format=JsonFormat("probe", PROBE_SCHEMA), thinking=NO_THINKING
    )
    assert result.content == '{"ok": true}'
    assert _body_of(bodies)["response_format"] == {"type": "json_object"}
    assert provider.json_mode == "object"


async def test_glm_steps_down_to_the_prompt_alone_when_even_json_object_is_refused():
    def rejecting(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "response_format" in body:
            return httpx.Response(400, json=error_body("response_format 参数不支持"))
        return _wire([_event({"content": '{"ok": true}'}, finish="stop")])

    provider, bodies = glm_provider(rejecting)
    result = await provider.chat(
        SAY, json_format=JsonFormat("probe", PROBE_SCHEMA), thinking=NO_THINKING
    )
    assert result.content == '{"ok": true}'
    assert "response_format" not in _body_of(bodies)
    assert provider.json_mode is None


def test_the_glm_notes_say_what_is_different_and_the_probe_passes_them_on():
    provider, _ = glm_provider(_ok)
    assert any("思考关不掉" in note for note in provider.notes)
    assert any("JSON Schema" in note for note in provider.notes)


def test_both_glm_addresses_are_treated_the_same_and_older_models_differ():
    for base_url in (GLM, GLM_CODING):
        provider = OpenAICompatProvider(base_url=base_url, api_key="k", model="GLM-5.4")
        assert provider.dialect.thinking_always_on
        assert provider.json_mode == "object"
    for model in ("glm-5.3-flash", "glm-5.3-flashx"):
        assert OpenAICompatProvider(
            base_url=GLM, api_key="k", model=model
        ).dialect.thinking_always_on
    for model in ("glm-5.2", "glm-4.7-flash"):
        assert not OpenAICompatProvider(
            base_url=GLM, api_key="k", model=model
        ).dialect.thinking_always_on


async def test_older_glm_models_still_switch_thinking_off_and_are_asked_for_no_effort():
    provider, bodies = glm_provider(_ok, model="glm-4.7-flash")
    await provider.chat(SAY, thinking=NO_THINKING)
    assert _body_of(bodies)["thinking"] == {"type": "disabled"}
    await provider.chat(SAY, thinking=Thinking(True, "high"))
    assert _body_of(bodies)["thinking"] == {"type": "enabled"}
    assert "reasoning_effort" not in _body_of(bodies)


def test_deepseek_and_gateways_that_are_not_glm_talk_the_way_they_always_did():
    for base_url, model in (
        ("https://api.deepseek.com", "deepseek-flash"),
        ("https://fake.invalid/v1", "fake-model"),
    ):
        provider = OpenAICompatProvider(base_url=base_url, api_key="k", model=model)
        assert not provider.dialect.thinking_always_on
        assert provider.json_mode == "schema"
        assert provider.notes == []
        assert provider._limit(64) == 64 and provider._limit(None) is None


# ---------- 想得久的模型：平时的调用也用流式收（见 OpenAICompatProvider._answer） ----------


def _wire(events: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def _event(delta: dict, finish: str | None = None, usage: dict | None = None) -> dict:
    if usage is not None:
        # 最后一块只带用量，没有 choices。
        return {
            "id": "c",
            "object": "chat.completion.chunk",
            "model": "glm-5.3-flash",
            "choices": [],
            "usage": usage,
        }
    return {
        "id": "c",
        "object": "chat.completion.chunk",
        "model": "glm-5.3-flash",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


async def test_glm_answers_are_collected_from_a_stream_so_long_thinking_is_not_cut_off():
    wire = _wire(
        [
            _event({"role": "assistant", "content": "", "reasoning_content": "先想"}),
            _event({"reasoning_content": "再想", "content": None}),
            _event({"content": "连接"}),
            _event({"content": "成功"}, finish="stop"),
            _event(
                {},
                usage={
                    "prompt_tokens": 21,
                    "completion_tokens": 9,
                    "total_tokens": 30,
                    "completion_tokens_details": {"reasoning_tokens": 5},
                },
            ),
        ]
    )
    provider, bodies = glm_provider(lambda request: wire)
    result = await provider.chat(SAY, thinking=Thinking(True, "high"))
    assert bodies[0]["stream"] is True
    assert result.content == "连接成功"  # 思考的话不混进正文
    assert (
        result.usage.input_tokens,
        result.usage.output_tokens,
        result.usage.reasoning_tokens,
    ) == (21, 9, 5)
    assert result.model == "glm-5.3-flash" and result.finish_reason == "stop"


async def test_a_streamed_answer_that_comes_without_usage_is_estimated():
    provider, _ = glm_provider(
        lambda request: _wire([_event({"content": "连接成功"}, finish="stop")])
    )
    result = await provider.chat(SAY)
    assert result.usage.output_tokens == 2  # 四个字，照长度估


async def test_json_is_still_asked_for_over_the_stream():
    provider, bodies = glm_provider(
        lambda request: _wire([_event({"content": '{"ok": true}'}, finish="stop")])
    )
    result = await provider.chat(
        SAY, json_format=JsonFormat("probe", PROBE_SCHEMA), thinking=NO_THINKING
    )
    assert result.content == '{"ok": true}'
    assert bodies[0]["response_format"] == {"type": "json_object"}
    assert bodies[0]["stream"] is True


async def test_the_streamed_request_goes_out_at_most_as_often_as_the_cap_allows():
    import asyncio

    live, peak = 0, 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal live, peak
        live, peak = live + 1, max(peak, live + 1)
        await asyncio.sleep(0.05)
        live -= 1
        return _wire([_event({"content": "OK"}, finish="stop")])

    provider, _ = glm_provider(slow, concurrency=2)
    await asyncio.gather(*(provider.chat(SAY) for _ in range(5)))
    assert peak == 2


async def test_interfaces_that_answer_quickly_are_still_asked_without_a_stream():
    provider, bodies = make_provider(_ok)
    await provider.chat(SAY)
    assert "stream" not in _body_of(bodies)


async def test_the_thinking_that_arrives_over_the_stream_is_handed_to_whoever_is_watching():
    wire = _wire(
        [
            _event({"role": "assistant", "content": "", "reasoning_content": "先想"}),
            _event({"reasoning_content": "再想"}),
            _event({"content": "OK"}, finish="stop"),
        ]
    )
    provider, _ = glm_provider(lambda request: wire)
    pieces: list[str] = []
    with reasoning_to(pieces.append):
        result = await provider.chat(SAY, thinking=Thinking(True, "high"))
    assert result.content == "OK"  # 思考的话没混进正文
    assert "".join(pieces) == "先想再想"
    # 没人盯着看的时候，什么也不留。
    await provider.chat(SAY, thinking=Thinking(True, "high"))
    assert pieces == ["先想", "再想"]


async def test_streamed_replies_hand_over_the_thinking_too():
    wire = _wire(
        [
            _event({"role": "assistant", "content": "", "reasoning_content": "先想"}),
            _event({"reasoning_content": "再想"}),
            _event({"content": "OK"}, finish="stop"),
        ]
    )
    provider, _ = glm_provider(lambda request: wire)
    pieces: list[str] = []
    with reasoning_to(pieces.append):
        said = [piece async for piece in provider.chat_stream(SAY)]
    assert "".join(said) == "OK" and "".join(pieces) == "先想再想"
