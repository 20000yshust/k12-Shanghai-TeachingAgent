"""用真实接口摸清模型行为。只打印结果，不打印密钥。

uv run python scripts/explore_model.py
"""

from __future__ import annotations

import asyncio
import json
import time

from openai import AsyncOpenAI

from app import secrets
from app.llm.images import image_part, probe_image_png, text_part

BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-flash"

KEY = secrets.key_from_env_file() or secrets.key_from_environment() or ""
client = AsyncOpenAI(api_key=KEY or "missing", base_url=BASE_URL, timeout=180, max_retries=0)


def show(label: str, value: object) -> None:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    print(f"--- {label} ---")
    print(secrets.redact(text, KEY or None)[:1500])


def describe(response: object, seconds: float) -> None:
    choice = response.choices[0]
    message = choice.message.model_dump()
    message.pop("audio", None)
    usage = response.usage.model_dump() if response.usage else None
    content = message.get("content") or ""
    reasoning = message.get("reasoning_content")
    show(
        "耗时与用量",
        {
            "seconds": round(seconds, 2),
            "finish_reason": choice.finish_reason,
            "content_chars": len(content),
            "reasoning_chars": len(reasoning) if reasoning else 0,
            "message_keys": sorted(message.keys()),
            "usage": usage,
        },
    )
    show("回答", content)
    if reasoning:
        show("思考（前 200 字）", reasoning[:200])


async def attempt(label: str, coroutine) -> None:
    started = time.perf_counter()
    try:
        response = await coroutine
    except Exception as error:  # noqa: BLE001  探查脚本：任何失败都要原样看清
        status = getattr(error, "status_code", None)
        body = getattr(error, "body", None) or getattr(error, "message", "") or str(error)
        show(f"{label}：失败 status={status} type={type(error).__name__}", body)
        return
    print(f"\n===== {label} =====")
    describe(response, time.perf_counter() - started)


PROMPT = [{"role": "user", "content": "只回复两个字母：OK"}]


async def main() -> None:
    if not KEY:
        print("没有找到密钥。")
        return

    try:
        models = await client.models.list()
        show("可用模型", [model.id for model in models.data])
    except Exception as error:  # noqa: BLE001
        show("模型列表：失败", getattr(error, "body", None) or str(error))

    await attempt(
        "1 普通调用，不带任何思考参数",
        client.chat.completions.create(model=MODEL, messages=PROMPT, max_tokens=64),
    )

    await attempt(
        "2 参考调用：thinking 开启 + reasoning_effort=high",
        client.chat.completions.create(
            model=MODEL,
            messages=PROMPT,
            max_tokens=2048,
            reasoning_effort="high",
            extra_body={"thinking": {"type": "enabled"}},
        ),
    )

    await attempt(
        "3 thinking 关闭",
        client.chat.completions.create(
            model=MODEL,
            messages=PROMPT,
            max_tokens=64,
            extra_body={"thinking": {"type": "disabled"}},
        ),
    )

    for effort in ("low", "medium", "minimal", "none"):
        await attempt(
            f"4 reasoning_effort={effort}（thinking 开启）",
            client.chat.completions.create(
                model=MODEL,
                messages=PROMPT,
                max_tokens=2048,
                reasoning_effort=effort,
                extra_body={"thinking": {"type": "enabled"}},
            ),
        )

    vision_messages = [
        {
            "role": "user",
            "content": [
                text_part("图里写的是什么数字？只回复数字。"),
                image_part(probe_image_png("47"), "image/png"),
            ],
        }
    ]
    await attempt(
        "5 读图（不思考）",
        client.chat.completions.create(
            model=MODEL,
            messages=vision_messages,
            max_tokens=32,
            extra_body={"thinking": {"type": "disabled"}},
        ),
    )
    await attempt(
        "6 读图（thinking 开启，effort=low）",
        client.chat.completions.create(
            model=MODEL,
            messages=vision_messages,
            max_tokens=2048,
            reasoning_effort="low",
            extra_body={"thinking": {"type": "enabled"}},
        ),
    )

    json_messages = [{"role": "user", "content": "输出一个 JSON 对象，字段 ok 的值为 true。"}]
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    }
    await attempt(
        "7 JSON Schema 模式",
        client.chat.completions.create(
            model=MODEL,
            messages=json_messages,
            max_tokens=64,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "probe", "strict": False, "schema": schema},
            },
            extra_body={"thinking": {"type": "disabled"}},
        ),
    )
    await attempt(
        "8 JSON Object 模式",
        client.chat.completions.create(
            model=MODEL,
            messages=json_messages,
            max_tokens=64,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "disabled"}},
        ),
    )

    print("\n===== 9 流式（thinking 开启）：看增量里有哪些字段 =====")
    started = time.perf_counter()
    first_text_at = None
    kinds: dict[str, int] = {}
    try:
        stream = await client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": "用一句话说明什么是浮力。"}],
            stream=True,
            max_tokens=2048,
            reasoning_effort="low",
            extra_body={"thinking": {"type": "enabled"}},
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta.model_dump()
            for field, value in delta.items():
                if value:
                    kinds[field] = kinds.get(field, 0) + 1
                    if field == "content" and first_text_at is None:
                        first_text_at = round(time.perf_counter() - started, 2)
        show(
            "增量字段计数与正文首字出现时间（秒）",
            {
                "fields": kinds,
                "first_text_at": first_text_at,
                "total": round(time.perf_counter() - started, 2),
            },
        )
    except Exception as error:  # noqa: BLE001
        show("流式：失败", getattr(error, "body", None) or str(error))

    print("\n===== 10 向量接口 =====")
    for name in ("deepseek-embedding", "text-embedding-3-small"):
        await attempt(
            f"向量模型 {name}",
            client.embeddings.create(model=name, input=["测试"]),
        )


if __name__ == "__main__":
    asyncio.run(main())
