# 作者: Niles Yang，商用必究
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.llm.base import LLMProvider, extract_json
from app.llm.images import image_part, probe_image_png, text_part
from app.llm.types import Capabilities, JsonFormat, LLMError, Thinking

_PROBE_DIGITS = "47"
_PROBE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
# 小调用一律关掉思考：思考的 token 也算在输出上限里，不关的话正文可能被挤成空的。
# 接口不认这个参数时，OpenAI 兼容实现会自动去掉它重试，并记住。
_NO_THINKING = Thinking(enabled=False)


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


async def probe_capabilities(
    provider: LLMProvider, *, context_window: int | None = None
) -> Capabilities:
    """用五次很小的调用，实际测出这家接口支持什么。总共几百到一千多个 token。"""
    if provider.name == "mock":
        # 模拟模型不读图也不调接口，直接报告全部支持，让流程在没有密钥时也能走通。
        return Capabilities(
            chat=True,
            vision=True,
            json_schema=True,
            json_object=True,
            embedding=provider.embedding_model is not None,
            thinking=True,
            context_window=context_window,
            model=provider.model,
            is_mock=True,
            probed_at=now_iso(),
        )
    capabilities = Capabilities(
        model=provider.model,
        context_window=context_window,
        base_url=getattr(provider, "base_url", ""),
        probed_at=now_iso(),
    )
    notes = capabilities.notes
    say_ok = [{"role": "user", "content": "只回复两个字母：OK"}]

    # 1. 对话
    try:
        await provider.chat(say_ok, max_tokens=64, thinking=_NO_THINKING)
        capabilities.chat = True
    except LLMError as error:
        notes.append(f"对话不可用：{error}")
        return capabilities
    # 这个口和别处不一样的地方（比如思考关不掉）先说在前面。
    notes.extend(getattr(provider, "notes", ()))

    # 2. 思考模式：让模型先想再答。批改和诊断靠它提高准确率。
    try:
        await provider.chat(say_ok, max_tokens=1024, thinking=Thinking(enabled=True, effort="low"))
        capabilities.thinking = getattr(provider, "thinking_supported", True) is not False
        if not capabilities.thinking:
            notes.append("接口不认思考参数，所有调用都按不开思考处理。")
    except LLMError as error:
        notes.append(f"思考模式不可用：{error}")

    # 3. JSON
    try:
        result = await provider.chat(
            [{"role": "user", "content": "输出一个 JSON 对象，字段 ok 的值为 true。"}],
            max_tokens=64,
            json_format=JsonFormat("probe", _PROBE_SCHEMA),
            thinking=_NO_THINKING,
        )
        extract_json(result.content)
        mode = provider.json_mode
        capabilities.json_schema = mode == "schema"
        capabilities.json_object = mode in ("schema", "object")
        if mode is None:
            notes.append("接口不支持 JSON 模式，结构化输出只能靠提示词约束，偶尔需要重试。")
    except (LLMError, ValueError) as error:
        notes.append(f"JSON 输出不可用：{error}")

    # 4. 图片：给它一张写着数字的图，看能不能读出来
    try:
        result = await provider.chat(
            [
                {
                    "role": "user",
                    "content": [
                        text_part("图里写的是什么数字？只回复数字。"),
                        image_part(probe_image_png(_PROBE_DIGITS), "image/png"),
                    ],
                }
            ],
            max_tokens=64,
            thinking=_NO_THINKING,
        )
        capabilities.vision = _PROBE_DIGITS in result.content
        if not capabilities.vision:
            notes.append(f"接口接受了图片，但没有读出图中的数字（回答：{result.content[:40]}）。")
    except LLMError as error:
        notes.append(f"图片输入不可用：{error}")

    # 5. 向量
    if provider.embedding_model:
        try:
            vectors = await provider.embed(["测试"])
            capabilities.embedding = bool(vectors) and len(vectors[0]) > 0
        except LLMError as error:
            notes.append(f"向量接口不可用：{error}")
    else:
        notes.append("没有配置向量模型。")
    return capabilities
