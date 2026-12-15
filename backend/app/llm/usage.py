# 作者: Niles Yang，商用必究
from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker

from app import dates
from app.db.models import LlmCallLog
from app.llm.base import LLMProvider
from app.llm.types import ChatResult, JsonFormat, Message, Thinking, Usage


def utcnow() -> datetime:
    """现在的时间，不带时区的 UTC。整个应用的时钟只有一个，在 app.dates。"""
    return dates.now_utc()


@dataclass(frozen=True)
class CallContext:
    purpose: str = "unspecified"
    role: str | None = None
    student_id: int | None = None
    detail: dict[str, Any] | None = None


_DEFAULT_CONTEXT = CallContext()
_current: ContextVar[CallContext] = ContextVar("llm_call_context", default=_DEFAULT_CONTEXT)


@contextmanager
def call_context(*, purpose: str, role: str | None = None, student_id: int | None = None, **detail):
    """标明接下来这次调用的用途、角色和学生。用量记录会带上这些信息。"""
    token = _current.set(
        CallContext(purpose=purpose, role=role, student_id=student_id, detail=detail or None)
    )
    try:
        yield
    finally:
        _current.reset(token)


_reasoning_sink: ContextVar[Callable[[str], None] | None] = ContextVar(
    "llm_reasoning_sink", default=None
)


@contextmanager
def reasoning_to(sink: Callable[[str], None] | None):
    """接下来的调用里，模型边想边吐出来的那段文字交给 sink。

    只有流式收的接口才会有（智谱的模型思考关不掉，想得久，正好边想边看）；
    一次性回整段的接口，等它的时候没有东西可给。
    """
    token = _reasoning_sink.set(sink)
    try:
        yield
    finally:
        _reasoning_sink.reset(token)


def note_reasoning(piece: str) -> None:
    """模型又吐出了一小段思考。没有人盯着看（没设 sink）就扔掉。"""
    sink = _reasoning_sink.get()
    if sink is not None and piece:
        sink(piece)


@dataclass(frozen=True)
class CallRecord:
    ts: datetime
    context: CallContext
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    success: bool
    error: str | None = None
    reasoning_tokens: int = 0


class CallRecorder(Protocol):
    def record(self, record: CallRecord) -> None: ...


class InMemoryRecorder:
    def __init__(self) -> None:
        self.records: list[CallRecord] = []

    def record(self, record: CallRecord) -> None:
        self.records.append(record)


class DbCallRecorder:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sessions = session_factory

    def record(self, record: CallRecord) -> None:
        with self._sessions() as session:
            session.add(
                LlmCallLog(
                    ts=record.ts,
                    purpose=record.context.purpose,
                    role=record.context.role,
                    student_id=record.context.student_id,
                    provider=record.provider,
                    model=record.model,
                    input_tokens=record.input_tokens,
                    output_tokens=record.output_tokens,
                    reasoning_tokens=record.reasoning_tokens,
                    latency_ms=record.latency_ms,
                    success=record.success,
                    error=record.error,
                    detail=record.context.detail,
                )
            )
            session.commit()


class LoggingProvider(LLMProvider):
    """包在真实或模拟模型外面，记录每次调用的用量、耗时和成败。"""

    def __init__(self, inner: LLMProvider, recorder: CallRecorder | None = None) -> None:
        self._inner = inner
        self._recorder = recorder

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def model(self) -> str:
        return self._inner.model

    @property
    def embedding_model(self) -> str | None:
        return self._inner.embedding_model

    @property
    def json_mode(self) -> str | None:
        return self._inner.json_mode

    @json_mode.setter
    def json_mode(self, value: str | None) -> None:
        self._inner.json_mode = value

    def __getattr__(self, item: str) -> Any:
        if item.startswith("_"):
            raise AttributeError(item)
        return getattr(self._inner, item)

    async def chat(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_format: JsonFormat | None = None,
        thinking: Thinking | None = None,
    ) -> ChatResult:
        started = time.perf_counter()
        try:
            result = await self._inner.chat(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                json_format=json_format,
                thinking=thinking,
            )
        except Exception as error:
            self._emit(started, Usage(), error)
            raise
        self._emit(started, result.usage, None)
        return result

    async def chat_stream(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        thinking: Thinking | None = None,
    ) -> AsyncIterator[str]:
        started = time.perf_counter()
        pieces: list[str] = []
        try:
            async for piece in self._inner.chat_stream(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                thinking=thinking,
            ):
                pieces.append(piece)
                yield piece
        except Exception as error:
            self._emit(started, Usage(), error)
            raise
        # 流式接口一般不回传用量，这里按输出长度估算。
        self._emit(started, Usage(output_tokens=sum(len(piece) for piece in pieces) // 2), None)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        started = time.perf_counter()
        try:
            vectors = await self._inner.embed(texts)
        except Exception as error:
            self._emit(started, Usage(), error)
            raise
        self._emit(started, Usage(input_tokens=sum(len(text) for text in texts) // 2), None)
        return vectors

    def _emit(self, started: float, usage: Usage, error: Exception | None) -> None:
        if self._recorder is None:
            return
        self._recorder.record(
            CallRecord(
                ts=utcnow(),
                context=_current.get(),
                provider=self.name,
                model=self.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                reasoning_tokens=usage.reasoning_tokens,
                latency_ms=int((time.perf_counter() - started) * 1000),
                success=error is None,
                error=None if error is None else f"{type(error).__name__}: {error}",
            )
        )
