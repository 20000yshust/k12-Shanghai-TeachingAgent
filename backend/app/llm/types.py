# 作者: Niles Yang，商用必究
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# OpenAI 兼容的消息格式。content 是纯文本，或由"文本 + 图片"内容块组成的数组。
Message = dict[str, Any]
ContentPart = dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    # 思考消耗的 token。已经算在 output_tokens 里，单独记是为了看清楚钱花在哪。
    reasoning_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class ChatResult:
    content: str
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    latency_ms: int = 0
    finish_reason: str | None = None


@dataclass(frozen=True)
class Thinking:
    """让模型先想再答。effort 是思考强度，各家取值不同，原样传给接口。"""

    enabled: bool
    effort: str | None = None


# 不需要模型思考的小调用用它：连通性测试等。思考的 token 也算在输出上限里。
NO_THINKING = Thinking(enabled=False)


@dataclass
class Capabilities:
    """一家模型接口实际支持什么。由探测得出，不靠文档假设。"""

    chat: bool = False
    vision: bool = False
    json_schema: bool = False
    json_object: bool = False
    embedding: bool = False
    thinking: bool = False
    context_window: int | None = None
    model: str = ""
    base_url: str = ""
    probed_at: str | None = None
    is_mock: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class JsonFormat:
    """要求模型按某个 JSON Schema 输出。"""

    name: str
    schema: dict[str, Any]


class LLMError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


class StructuredOutputError(LLMError):
    """模型连续几次都没有给出合法的结构化结果。调用方应转人工确认。"""

    def __init__(self, message: str, *, raw: str, errors: str):
        super().__init__(message)
        self.raw = raw
        self.errors = errors
