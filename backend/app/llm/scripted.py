# 作者: Niles Yang，商用必究
"""按剧本依次回复的模型接口。测试和回放共用：让整条流程按预定的模型输出走一遍。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from app.llm.base import LLMProvider
from app.llm.types import ChatResult, JsonFormat, LLMError, Message, Thinking, Usage


class ScriptedProvider(LLMProvider):
    """replies 按调用顺序逐条返回，用完后最后一条一直重复。

    errors 和 replies 按调用序号对齐：某一位不是 None，那一次调用就抛这个错。
    seen、thinking_seen、schemas_seen 记下每次调用收到的消息、思考参数和要求的格式名，
    测试可以据此断言哪个角色在什么条件下被调用。
    """

    name = "scripted"

    def __init__(
        self,
        replies: list[str],
        *,
        errors: list[LLMError | None] | None = None,
        finish: list[str | None] | None = None,
    ) -> None:
        self.replies = list(replies)
        # 每次调用怎么结束的（length 是到了输出上限）；没写的当正常写完。
        self.finish: list[str | None] = list(finish or [])
        self.errors: list[LLMError | None] = list(errors or [])
        self.seen: list[list[Message]] = []
        self.thinking_seen: list[Thinking | None] = []
        self.schemas_seen: list[str] = []
        self.model = "scripted"

    async def chat(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_format: JsonFormat | None = None,
        thinking: Thinking | None = None,
    ) -> ChatResult:
        index = len(self.seen)
        self.seen.append(messages)
        self.thinking_seen.append(thinking)
        self.schemas_seen.append(json_format.name if json_format else "")
        if index < len(self.errors) and self.errors[index] is not None:
            raise self.errors[index]
        reply = self.replies[min(index, len(self.replies) - 1)]
        return ChatResult(
            content=reply,
            usage=Usage(input_tokens=10, output_tokens=5),
            model="scripted",
            finish_reason=self.finish[index] if index < len(self.finish) else None,
        )

    async def chat_stream(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        thinking: Thinking | None = None,
    ) -> AsyncIterator[str]:
        yield "x"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] for _ in texts]
