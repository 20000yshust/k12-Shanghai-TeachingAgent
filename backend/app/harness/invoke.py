"""所有角色调用的唯一入口：重试、兜底、记决策日志。

角色只负责组请求（app.agents.roles）。这里负责发出去，并且保证三件事：
- 可以重试的错误会退避重试，最多两次；
- 实在拿不到结果时，用这个角色事先写好的兜底顶上，不让流程断掉；
- 每次调用在决策日志里有一行：模型原本说了什么，把关后最终用了什么，改了哪里。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

from app.agents.roles import RoleRequest, call_role
from app.llm.base import LLMProvider, StructuredOutputError
from app.llm.types import LLMError
from app.llm.usage import utcnow

T = TypeVar("T", bound=BaseModel)

# 一次调用在日志里的状态。
RUNNING = "running"  # 模型回了话，还没把关
ACCEPTED = "accepted"  # 模型的提议原样生效
REWRITTEN = "rewritten"  # 提议越线，被把关改写
FALLBACK = "fallback"  # 模型没给出可用的结果，用了兜底
FAILED = "failed"  # 模型失败且没有兜底，交给上层处理

# 重试前的等待秒数。给接口一点恢复时间，又不让孩子等太久。
BACKOFF_SECONDS = (0.5, 1.5)

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class Change:
    """把关时改了什么：哪条规则、为什么。"""

    rule: str
    note: str


@dataclass
class DecisionEntry:
    """一次角色调用在决策日志里的一行。"""

    student_id: int
    purpose: str
    role: str
    session_id: int | None = None
    status: str = RUNNING
    proposal: str = ""  # 模型的原始输出
    final: str = ""  # 最终生效的输出
    changes: list[Change] = field(default_factory=list)
    error: str = ""
    attempts: int = 0
    latency_ms: int = 0
    ts: datetime = field(default_factory=utcnow)
    id: int | None = None  # 由写入日志的一方填


class DecisionLog(Protocol):
    """决策日志怎么存。数据库实现见 app.harness.store，测试用内存实现。"""

    def record(self, entry: DecisionEntry) -> None: ...

    def update(self, entry: DecisionEntry) -> None: ...


class InMemoryDecisionLog:
    def __init__(self) -> None:
        self.entries: list[DecisionEntry] = []

    def record(self, entry: DecisionEntry) -> None:
        entry.id = len(self.entries) + 1
        self.entries.append(entry)

    def update(self, entry: DecisionEntry) -> None:
        pass  # 内存里存的就是同一个对象，改了就是改了


@dataclass(frozen=True)
class Fallback(Generic[T]):
    """某个角色拿不到模型结果时，确定要顶上去的东西。"""

    value: T
    reason: str


@dataclass
class Outcome(Generic[T]):
    """一次调用的结果：模型提议了什么，最终用了什么，中间改了什么。"""

    value: T
    entry: DecisionEntry
    used_fallback: bool = False
    log: DecisionLog | None = None
    notes: list[Change] = field(default_factory=list)  # 过关卡之前，代码已经改过的地方

    def finalise(self, final: T | None = None, changes: Sequence[Change] = ()) -> T:
        """把关之后调用：写下最终生效的输出和改动，返回最终输出。

        兜底来的结果是代码写的，本来就安全，原样返回。
        """
        if self.used_fallback:
            return self.value
        value = final if final is not None else self.value
        self.value = value
        self.entry.final = _json(value)
        self.entry.changes = [*self.notes, *changes]
        self.entry.status = REWRITTEN if self.entry.changes else ACCEPTED
        if self.log is not None:
            self.log.update(self.entry)
        return value


def to_row(entry: DecisionEntry) -> dict:
    """把一行日志变成能存进数据库的字段。"""
    row = asdict(entry)
    row["changes"] = [asdict(change) for change in entry.changes]
    return row


async def invoke(
    provider: LLMProvider,
    request: RoleRequest[T],
    *,
    student_id: int,
    session_id: int | None = None,
    log: DecisionLog | None = None,
    fallback: Fallback[T] | None = None,
    retries: int = 2,
    sleep: Sleep = asyncio.sleep,
    salvage: Callable[[Exception], T | None] | None = None,
) -> Outcome[T]:
    """发一次角色请求。失败时重试，再失败用兜底；没有兜底就把错误交给上层。

    模型没按格式回话时，先看 salvage 能不能从它说的话里取回能用的部分，取不到才用兜底。

    拿到模型结果后日志里是一行"未结"的记录，等把关后调用 Outcome.finalise 回填。
    """
    entry = DecisionEntry(
        student_id=student_id,
        purpose=request.spec.purpose,
        role=request.spec.name,
        session_id=session_id,
    )
    started = time.perf_counter()
    failure: Exception | None = None
    for attempt in range(retries + 1):
        entry.attempts = attempt + 1
        try:
            value = await call_role(provider, request, student_id=student_id)
        except StructuredOutputError as error:
            # 连续几次都不合格，再问也一样：直接走兜底。
            failure = error
            entry.proposal = error.raw
            break
        except LLMError as error:
            failure = error
            if not error.retryable or attempt == retries:
                break
            await sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
        else:
            entry.latency_ms = _elapsed(started)
            entry.proposal = _json(value)
            if log is not None:
                log.record(entry)
            return Outcome(value, entry, log=log)

    entry.latency_ms = _elapsed(started)
    entry.error = describe_failure(failure)
    assert failure is not None
    saved = salvage(failure) if salvage is not None else None
    if saved is not None:
        note = Change("salvaged", "模型没有按要求写成 JSON；代码从它说的话里取回了能用的部分")
        entry.status = REWRITTEN
        entry.changes = [note]
        entry.final = _json(saved)
        entry.error = ""
        if log is not None:
            log.record(entry)
        return Outcome(saved, entry, log=log, notes=[note])
    if log is not None:
        log.record(entry)
    if fallback is None:
        entry.status = FAILED
        if log is not None:
            log.update(entry)
        assert failure is not None
        raise failure
    entry.status = FALLBACK
    entry.final = _json(fallback.value)
    entry.changes = [Change("fallback", fallback.reason)]
    if log is not None:
        log.update(entry)
    return Outcome(fallback.value, entry, used_fallback=True, log=log)


def describe_failure(failure: Exception) -> str:
    """决策日志里记的失败原因。

    格式不合格时带上具体哪里不合格：是字段填错了，还是模型什么都没回。记录页上看得懂。
    """
    if isinstance(failure, StructuredOutputError):
        return f"{failure}。{' '.join(failure.errors.split())[:300]}"
    return f"{type(failure).__name__}: {failure}"


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _json(value: BaseModel) -> str:
    return value.model_dump_json(ensure_ascii=False)
