# 作者: Niles Yang，商用必究
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import AsyncIterator
from typing import Any

from app.llm.base import LLMProvider
from app.llm.types import ChatResult, JsonFormat, LLMError, Message, Thinking, Usage

PLAIN_REPLY = "（模拟模型）这是一条模拟回复。配置密钥后会换成真实模型的回答。"
IMAGE_REPLY = "（模拟模型）已收到图片。"
EMBEDDING_DIMENSIONS = 128


def _has_image(messages: list[Message]) -> bool:
    return any(
        isinstance(message.get("content"), list)
        and any(part.get("type") == "image_url" for part in message["content"])
        for message in messages
    )


def _texts(messages: list[Message]) -> list[str]:
    texts: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            texts.extend(part.get("text", "") for part in content if part.get("type") == "text")
    return texts


def _token_estimate(texts: list[str]) -> int:
    # 中文大约一个字一个 token，其他字符大约四个一个 token。只用于估算。
    characters = sum(len(text) for text in texts)
    return max(1, characters // 2)


class MockProvider(LLMProvider):
    """没有密钥时顶替真实模型。返回结构合法的示例数据，让全部流程都能开发和测试。

    calls 记录每次收到的消息，测试时可以断言模型到底看到了什么。
    """

    name = "mock"

    def __init__(
        self,
        *,
        model: str = "mock-model",
        embedding_model: str | None = "mock-embedding",
        fail_times: int = 0,
    ) -> None:
        self.model = model
        self.embedding_model = embedding_model
        self.fail_times = fail_times
        self.calls: list[list[Message]] = []

    async def chat(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_format: JsonFormat | None = None,
        thinking: Thinking | None = None,
    ) -> ChatResult:
        self.calls.append(messages)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise LLMError("模拟的调用失败", retryable=True)
        content = self._reply(messages, json_format)
        return ChatResult(
            content=content,
            usage=Usage(
                input_tokens=_token_estimate(_texts(messages)),
                output_tokens=_token_estimate([content]),
            ),
            model=self.model,
            finish_reason="stop",
        )

    async def chat_stream(
        self,
        messages: list[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        thinking: Thinking | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append(messages)
        content = self._reply(messages, None)
        for start in range(0, len(content), 4):
            yield content[start : start + 4]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.embedding_model:
            raise LLMError("没有配置向量模型")
        return [self._vector(text) for text in texts]

    def _reply(self, messages: list[Message], json_format: JsonFormat | None) -> str:
        if json_format is not None:
            return json.dumps(sample_from_schema(json_format.schema), ensure_ascii=False)
        if _has_image(messages):
            return IMAGE_REPLY
        return PLAIN_REPLY

    @classmethod
    def _vector(cls, text: str) -> list[float]:
        """按字符二元组做哈希，所以意思相近的文本向量也相近。"""
        vector = [0.0] * EMBEDDING_DIMENSIONS
        for gram in cls._grams(text):
            digest = hashlib.sha1(gram.encode("utf-8")).digest()
            vector[int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS] += 1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]

    @staticmethod
    def _grams(text: str) -> list[str]:
        chars = [char for char in text if not char.isspace()]
        return ["".join(pair) for pair in zip(chars, chars[1:], strict=False)] or chars


# ---------- 按 JSON Schema 造示例 ----------
# 按 JSON Schema 造一份示例数据，供模拟模型返回结构合法的结果。

_MAX_DEPTH = 10


def sample_from_schema(schema: dict[str, Any], root: dict[str, Any] | None = None) -> Any:
    return _sample(schema, root or schema, 0)


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"不支持的引用：{ref}")
        node: Any = root
        for part in ref[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        schema = node
    return schema


def _pick(options: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    for option in options:
        if _resolve(option, root).get("type") != "null":
            return option
    return options[0]


def _sample(schema: dict[str, Any], root: dict[str, Any], depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return None
    schema = _resolve(schema, root)
    for key in ("const", "enum"):
        if key in schema:
            value = schema[key]
            return value if key == "const" else value[0]
    if schema.get("examples"):
        return schema["examples"][0]
    if "default" in schema:
        return schema["default"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return _sample(_pick(schema[key], root), root, depth + 1)
    if "allOf" in schema:
        return _sample(schema["allOf"][0], root, depth + 1)

    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((item for item in kind if item != "null"), kind[0])

    if kind == "string":
        if schema.get("format") in ("date-time",):
            return "2026-01-01T00:00:00Z"
        if schema.get("format") == "date":
            return "2026-01-01"
        if schema.get("format") == "uuid":
            return "00000000-0000-0000-0000-000000000000"
        return f"示例{schema.get('title') or '文本'}"
    if kind in ("integer", "number"):
        low, high = schema.get("minimum"), schema.get("maximum")
        value = low if low is not None else (1 if kind == "integer" else 0.5)
        if high is not None and value > high:
            value = high
        return int(value) if kind == "integer" else float(value)
    if kind == "boolean":
        return True
    if kind == "null":
        return None
    if kind == "array":
        count = min(max(1, schema.get("minItems", 1)), schema.get("maxItems", 1))
        return [_sample(schema.get("items", {}), root, depth + 1) for _ in range(count)]
    if kind == "object":
        return {
            name: _sample(prop, root, depth + 1)
            for name, prop in schema.get("properties", {}).items()
        }
    return None
