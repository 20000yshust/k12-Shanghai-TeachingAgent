# 作者: Niles Yang，商用必究
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass
from typing import Any, TypeVar

import openai
from httpx import AsyncClient
from openai import AsyncOpenAI

from app.config import DEFAULT_CONCURRENCY
from app.llm.base import LLMProvider
from app.llm.dialects import dialect_for
from app.llm.types import ChatResult, JsonFormat, LLMError, Message, Thinking, Usage
from app.llm.usage import note_reasoning

_T = TypeVar("_T")


def _response_format(json_format: JsonFormat, mode: str) -> dict[str, Any]:
    if mode == "schema":
        return {
            "type": "json_schema",
            "json_schema": {
                "name": json_format.name,
                "strict": False,
                "schema": json_format.schema,
            },
        }
    return {"type": "json_object"}


def _is_response_format_error(error: LLMError) -> bool:
    text = str(error).lower()
    return error.status == 400 and any(word in text for word in ("response_format", "json"))


def _sends_thinking(kwargs: dict[str, Any]) -> bool:
    return "thinking" in (kwargs.get("extra_body") or {})


def _is_thinking_error(error: LLMError) -> bool:
    text = str(error).lower()
    return error.status == 400 and any(
        word in text for word in ("thinking", "reasoning", "unrecognized", "unknown", "unsupported")
    )


def _milliseconds_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


_SDK_PREFIX = re.compile(r"^Error code: \d+ - ")


def _status_error(error: openai.APIStatusError, prefix: str = "模型接口报错") -> LLMError:
    # 限流、超时类状态码和服务端错误值得重试；4xx 的其他错误重试也没用。
    retryable = error.status_code in (408, 409, 425, 429) or error.status_code >= 500
    message = _SDK_PREFIX.sub("", error.message)
    return LLMError(
        f"{prefix}（{error.status_code}）：{message}",
        retryable=retryable,
        status=error.status_code,
    )


def _usage(usage: openai.types.CompletionUsage | None) -> Usage:
    if usage is None:
        return Usage()
    details = usage.completion_tokens_details
    reasoning = (getattr(details, "reasoning_tokens", None) or 0) if details else 0
    return Usage(
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        reasoning_tokens=reasoning,
    )


@dataclass(frozen=True)
class _Reply:
    """一次回答里我们要的东西。非流式拿到的、流式收完的，都先归成这一种。"""

    content: str
    usage: Usage
    model: str
    finish_reason: str | None


def _reply_of(response: openai.types.chat.ChatCompletion) -> _Reply:
    choice = response.choices[0]
    return _Reply(
        content=choice.message.content or "",
        usage=_usage(response.usage),
        model=response.model or "",
        finish_reason=choice.finish_reason,
    )


def _to_result(reply: _Reply, latency_ms: int) -> ChatResult:
    return ChatResult(
        content=reply.content,
        usage=reply.usage,
        model=reply.model,
        latency_ms=latency_ms,
        finish_reason=reply.finish_reason,
    )


async def _mapped(call: Awaitable[_T]) -> _T:
    """把库的异常翻译成我们自己的错误，带上"值不值得重试"。"""
    try:
        return await call
    except openai.APITimeoutError as error:
        raise LLMError("模型接口超时", retryable=True) from error
    except openai.APIConnectionError as error:
        raise LLMError("连不上模型接口，请检查地址和网络", retryable=True) from error
    except openai.RateLimitError as error:
        raise _status_error(error, "模型接口限流，请稍后再试") from error
    except openai.APIStatusError as error:
        raise _status_error(error) from error


async def _chunks(stream: AsyncIterator[Any]) -> AsyncIterator[Any]:
    """流式回答里的一段段。库的异常是从迭代里冒出来的，包不进 await，所以在这里翻译。"""
    try:
        async for chunk in stream:
            yield chunk
    except openai.APITimeoutError as error:
        raise LLMError("模型接口超时", retryable=True) from error
    except openai.APIConnectionError as error:
        raise LLMError("连不上模型接口，请检查地址和网络", retryable=True) from error
    except openai.APIStatusError as error:
        raise _status_error(error) from error


class OpenAICompatProvider(LLMProvider):
    """任何 OpenAI 兼容的接口：DeepSeek、智谱或者第三方网关都能直接接。
    各家和 OpenAI 的标准不一样的地方见 app/llm/dialects.py。"""

    name = "openai-compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        embedding_model: str | None = None,
        timeout: float = 60.0,
        http_client: AsyncClient | None = None,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> None:
        if not api_key:
            raise LLMError("没有配置密钥")
        # 同时最多发这么多请求，超出的在这里排队。接口的并发上限各家不同，自己先限住，
        # 一张练习卷几十道一起出时才不会把自己挤到 429。
        self._gate = asyncio.Semaphore(max(1, concurrency))
        self.model = model
        self.embedding_model = embedding_model
        self.base_url = base_url.rstrip("/")
        # 这家接口和 OpenAI 的标准有哪些不一样（按主机名和模型名认），发请求时照它来。
        self.dialect = dialect_for(self.base_url, model)
        # 这家接口认不认思考参数：None 是还不知道，被拒绝过一次就记成 False。
        self.thinking_supported: bool | None = None
        # 从哪种 JSON 模式试起：不认 JSON Schema 的接口（智谱）直接从普通的 JSON 模式来。
        self.json_mode: str | None = self.dialect.json_modes[0]
        # 给家长看的说明：这个口和别处有什么不一样。探测的时候摆到能力那一栏。
        self.notes: list[str] = list(self.dialect.notes)
        self._client = AsyncOpenAI(
            base_url=self.base_url,
            api_key=api_key,
            timeout=timeout,
            max_retries=1,
            http_client=http_client,  # 测试时换成一个不联网的假服务
        )

    async def chat(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_format: JsonFormat | None = None,
        thinking: Thinking | None = None,
    ) -> ChatResult:
        kwargs = self._kwargs(messages, temperature, max_tokens, thinking)
        if json_format is None:
            started = time.perf_counter()
            return _to_result(await self._request(kwargs), _milliseconds_since(started))

        last_error: LLMError | None = None
        modes = self.dialect.json_modes
        for mode in list(modes[modes.index(self.json_mode) :]):
            if mode is None:
                kwargs.pop("response_format", None)
            else:
                kwargs["response_format"] = _response_format(json_format, mode)
            started = time.perf_counter()
            try:
                response = await self._request(kwargs)
            except LLMError as error:
                if mode is not None and _is_response_format_error(error):
                    last_error = error
                    continue
                raise
            self.json_mode = mode
            return _to_result(response, _milliseconds_since(started))
        assert last_error is not None
        raise last_error

    async def chat_stream(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        thinking: Thinking | None = None,
    ) -> AsyncIterator[str]:
        kwargs = self._kwargs(messages, temperature, max_tokens, thinking, stream=True)
        # 流式回答从发出到结束都占着一路并发，所以整段时间都守着闸门。
        async with self._gate:
            stream = await self._open_stream(kwargs)
            async for chunk in _chunks(stream):
                delta = chunk.choices[0].delta if chunk.choices else None
                if delta is None:
                    continue
                # 思考过程在 reasoning_content 里：交给正在盯着看的人（usage.reasoning_to），
                # 这里只往外吐正文。
                thought = getattr(delta, "reasoning_content", None)
                if thought:
                    note_reasoning(thought)
                if delta.content:
                    yield delta.content

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.embedding_model:
            raise LLMError("没有配置向量模型")
        async with self._gate:
            response = await _mapped(
                self._client.embeddings.create(model=self.embedding_model, input=texts)
            )
        return [item.embedding for item in sorted(response.data, key=lambda item: item.index)]

    def _kwargs(
        self,
        messages: list[Message],
        temperature: float | None,
        max_tokens: int | None,
        thinking: Thinking | None,
        *,
        stream: bool = False,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages}
        if stream:
            kwargs["stream"] = True
        if temperature is not None:
            kwargs["temperature"] = temperature
        limit = self._limit(max_tokens)
        if limit is not None:
            kwargs["max_tokens"] = limit
        if self.thinking_supported is False:
            return kwargs
        ways = self.dialect
        if thinking is None:
            # 调用方没说。这家接口的默认档不合适时（GLM-5.4 不说就是最慢最贵的 max）替它定一档。
            if ways.default_effort is None:
                return kwargs
            effort: str | None = ways.default_effort
        elif not thinking.enabled and not ways.thinking_always_on:
            kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
            return kwargs
        else:
            # 开着思考；关不掉的模型，“不要思考”也只能开着，按最低一档发。
            effort = thinking.effort
            if ways.efforts is not None:
                wanted = effort or (ways.default_effort if thinking.enabled else "low")
                effort = ways.efforts.get(wanted or "", ways.default_effort)
        kwargs["extra_body"] = {"thinking": {"type": "enabled"}}
        if effort:
            kwargs["reasoning_effort"] = effort
        return kwargs

    def _limit(self, max_tokens: int | None) -> int | None:
        """输出上限：这家接口有最低数就抬到它，调用方没说就用这家接口的默认数。"""
        floor = self.dialect.max_tokens_floor
        if max_tokens is None:
            return self.dialect.max_tokens_default
        return max(max_tokens, floor)

    async def _request(self, kwargs: dict[str, Any]) -> _Reply:
        try:
            return await self._answer(kwargs)
        except LLMError as error:
            if not _sends_thinking(kwargs) or not _is_thinking_error(error):
                raise
            return await self._answer(self._drop_thinking(kwargs))

    async def _answer(self, kwargs: dict[str, Any]) -> _Reply:
        # 想得久的模型（智谱的，思考关不掉）用流式收：不用等它全部想完才开始收字，超时只在
        # “迟迟没有一个字”时才会到。不这样的话，想三分钟的难题每回都在超时上被掐掉，再从头想一遍。
        if self.dialect.stream:
            return await self._collect(kwargs)
        return _reply_of(await self._create(kwargs))

    async def _collect(self, kwargs: dict[str, Any]) -> _Reply:
        pieces: list[str] = []
        usage, model, finish = Usage(), "", None
        # 从发出到收完都占着一路并发，整段时间守着闸门。
        async with self._gate:
            stream = await self._open_stream({**kwargs, "stream": True})
            async for chunk in _chunks(stream):
                # 最后一块带用量，那一块没有 choices。
                if chunk.usage is not None:
                    usage = _usage(chunk.usage)
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.delta is None:
                    continue
                # 思考过程在 reasoning_content 里：交给正在盯着看的人，这里只收正文。
                thought = getattr(choice.delta, "reasoning_content", None)
                if thought:
                    note_reasoning(thought)
                if choice.delta.content:
                    pieces.append(choice.delta.content)
                finish = choice.finish_reason or finish
                model = chunk.model or model
        text = "".join(pieces)
        if not usage.total_tokens:
            usage = Usage(output_tokens=len(text) // 2)  # 接口没给用量：照长度估
        return _Reply(text, usage, model, finish)

    async def _open_stream(self, kwargs: dict[str, Any]) -> openai.AsyncStream:
        try:
            return await self._create_stream(kwargs)
        except LLMError as error:
            if not _sends_thinking(kwargs) or not _is_thinking_error(error):
                raise
            return await self._create_stream(self._drop_thinking(kwargs))

    def _drop_thinking(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        # 这家接口不认思考参数：去掉重试一次，以后不再发。
        self.thinking_supported = False
        kwargs.pop("extra_body", None)
        kwargs.pop("reasoning_effort", None)
        return kwargs

    async def _create(self, kwargs: dict[str, Any]) -> openai.types.chat.ChatCompletion:
        async with self._gate:
            return await _mapped(self._client.chat.completions.create(**kwargs))

    async def _create_stream(self, kwargs: dict[str, Any]) -> openai.AsyncStream:
        return await _mapped(self._client.chat.completions.create(**kwargs))
