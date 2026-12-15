# 作者: Niles Yang，商用必究
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from string import Template
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.llm.types import (
    Capabilities,
    ChatResult,
    JsonFormat,
    LLMError,
    Message,
    StructuredOutputError,
    Thinking,
)

T = TypeVar("T", bound=BaseModel)

# 格式要求既写进提示词，又通过接口参数下发。各家接口支持程度不一，两样都做最稳。
JSON_INSTRUCTION = Template(
    "你的输出必须是 JSON，并且符合下面的 JSON Schema。只输出 JSON 本身，"
    "不要加解释，不要用代码块。\n<schema>\n$schema\n</schema>"
)
# 最后一条消息的末尾再嘱咐一遍。模型读完长长的岗位说明，常常只记得"好好说话"，忘了要 JSON。
JSON_REMINDER = "现在按最前面给的 JSON Schema 输出：只输出 JSON 本身，不要输出别的格式。"
RETRY_INSTRUCTION = Template(
    "你上一次的输出不合格，原因：\n$errors\n"
    "请重新输出。只输出符合要求的 JSON 本身，不要加解释，不要用代码块。"
)

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", flags=re.S)


def extract_json(text: str) -> Any:
    """从模型输出里取出 JSON：容忍代码块和前后多余的说明文字。"""
    text = text.strip()
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
    if not starts:
        raise ValueError("输出里没有 JSON")
    return decoder.raw_decode(text, min(starts))[0]


class LLMProvider(ABC):
    """所有模型接口的统一形态：对话、流式对话、向量、探测、结构化输出。"""

    name: str = "base"
    model: str = ""
    embedding_model: str | None = None
    # 这家接口支持哪种 JSON 模式："schema"、"object" 或 None（只能靠提示词约束）。
    json_mode: str | None = "schema"

    @abstractmethod
    async def chat(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_format: JsonFormat | None = None,
        thinking: Thinking | None = None,
    ) -> ChatResult: ...

    @abstractmethod
    def chat_stream(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        thinking: Thinking | None = None,
    ) -> AsyncIterator[str]: ...

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]: ...

    async def probe(self, *, context_window: int | None = None) -> Capabilities:
        from app.llm.probe import probe_capabilities

        return await probe_capabilities(self, context_window=context_window)

    async def chat_structured(
        self,
        schema: type[T],
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        max_retries: int = 2,
        thinking: Thinking | None = None,
    ) -> T:
        """让模型按 schema 输出，校验失败就把错误告诉它重试。"""
        json_schema = schema.model_json_schema()
        first = _remind(
            _with_instruction(
                messages,
                JSON_INSTRUCTION.substitute(schema=json.dumps(json_schema, ensure_ascii=False)),
            ),
            JSON_REMINDER,
        )
        attempt = first
        json_format = JsonFormat(name=schema.__name__, schema=json_schema)
        raw, errors = "", ""
        for _ in range(max_retries + 1):
            result = await self.chat(
                attempt,
                temperature=temperature,
                max_tokens=max_tokens,
                json_format=json_format,
                thinking=thinking,
            )
            try:
                return schema.model_validate(extract_json(result.content))
            except (ValueError, ValidationError) as error:
                if result.finish_reason == "length":
                    # 到了输出上限还没写完（多半是想着想着想满了）。一样的问法再问一遍，
                    # 多半还是想到上限：不重试，马上交给调用方。
                    raise StructuredOutputError(
                        f"模型想到输出上限（{result.usage.output_tokens} 个 token）"
                        f"还没写出符合 {schema.__name__} 的 JSON",
                        raw=result.content if result.content.strip() else raw,
                        errors="模型的回答到了输出上限，被截断了",
                    ) from error
                # 空的不记：把最后一段有内容的话留给调用方，也许还能用。
                raw = result.content if result.content.strip() else raw
                blank = not result.content.strip()
                errors = "模型回了一段空的" if blank else str(error)
                retry = RETRY_INSTRUCTION.substitute(errors=errors)
                if not blank:
                    # 带上它上一次的输出和问题，让它照着改。
                    attempt = [
                        *attempt,
                        {"role": "assistant", "content": raw},
                        {"role": "user", "content": retry},
                    ]
                else:
                    # 开着思考时，模型有时只想不答，回一段空的。带着这句空话重试还是空的，
                    # 所以不带上一轮，从头再问一遍。
                    attempt = [*first, {"role": "user", "content": retry}]
        raise StructuredOutputError(
            f"模型连续 {max_retries + 1} 次没有输出符合 {schema.__name__} 的 JSON",
            raw=raw,
            errors=errors,
        )


def _remind(messages: list[Message], reminder: str) -> list[Message]:
    """在最后一条消息的末尾再写一句。内容带图片时（批改员），文字加在图片后面。"""
    last = messages[-1]
    content = last["content"]
    if isinstance(content, str):
        return [*messages[:-1], {**last, "content": f"{content}\n\n{reminder}"}]
    return [*messages[:-1], {**last, "content": [*content, {"type": "text", "text": reminder}]}]


def _with_instruction(messages: list[Message], instruction: str) -> list[Message]:
    """把格式要求放进消息。已有 system 消息就并进去，避免出现两条 system。"""
    if messages and messages[0].get("role") == "system" and isinstance(messages[0]["content"], str):
        return [
            {"role": "system", "content": instruction + "\n\n" + messages[0]["content"]},
            *messages[1:],
        ]
    return [{"role": "system", "content": instruction}, *messages]


__all__ = [
    "LLMError",
    "LLMProvider",
    "StructuredOutputError",
    "extract_json",
]
