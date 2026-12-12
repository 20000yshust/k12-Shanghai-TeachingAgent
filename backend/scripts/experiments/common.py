"""验证实验共用的小工具：连上真实模型、按应用同样的方式压缩图片、带缓存的并发执行、调用统计。

只打印结果和统计，不打印密钥。
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import statistics
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from PIL import Image

from app import secrets
from app.llm.openai_compat import OpenAICompatProvider
from app.llm.types import ContentPart, LLMError
from app.llm.usage import InMemoryRecorder, LoggingProvider

BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-flash"
# 和 app.llm.images 保持一致：实验里模型看到的图，就是应用里会送出去的图。
MAX_SIDE = 1600
JPEG_QUALITY = 88
CONCURRENCY = 4
SAMPLES_DIR = Path(__file__).resolve().parents[3] / "samples"
TRUTH_DIR = Path(__file__).resolve().parent / "truth"


def make_provider(model: str = MODEL) -> tuple[LoggingProvider, InMemoryRecorder, str]:
    key, source = secrets.resolve_key(None, BASE_URL)
    if not key:
        raise SystemExit("没有找到密钥。把密钥放进 backend/.env 后再跑。")
    print(f"模型 {model}    密钥来源：{source}")
    recorder = InMemoryRecorder()
    provider = LoggingProvider(
        OpenAICompatProvider(base_url=BASE_URL, api_key=key, model=model, timeout=300.0), recorder
    )
    return provider, recorder, key


def view_bytes(path: Path, *, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> bytes:
    """读一张图，缩到最长边不超过 max_side，转成 JPEG。"""
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def image_part(data: bytes, media_type: str = "image/jpeg") -> ContentPart:
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}}


def enlarged_png(path: Path, *, threshold: int = 120, factor: int = 3) -> bytes | None:
    """很小的图（裁出来的单行式子）先放大，返回 PNG；不需要放大时返回 None。"""
    with Image.open(path) as image:
        image = image.convert("RGB")
        if min(image.size) >= threshold:
            return None
        image = image.resize(
            (image.width * factor, image.height * factor), Image.Resampling.LANCZOS
        )
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    return buffer.getvalue()


def tile_bytes(path: Path, *, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> list[bytes]:
    """竖着很长的图（整页草稿）切成几段，段与段之间留一点重叠，免得一行字被切断。"""
    with Image.open(path) as image:
        image = image.convert("RGB")
        width, height = image.size
        piece = int(width * 0.9)
        count = -(-height // piece)
        if count == 1:
            return [view_bytes(path, max_side=max_side, quality=quality)]
        tiles = []
        for index in range(count):
            top = max(0, index * piece - int(piece * 0.06))
            bottom = min(height, (index + 1) * piece + int(piece * 0.06))
            tile = image.crop((0, top, width, bottom))
            tile.thumbnail((max_side, max_side))
            buffer = io.BytesIO()
            tile.save(buffer, format="JPEG", quality=quality)
            tiles.append(buffer.getvalue())
    return tiles


class Store:
    """每个样本的原始结果落在磁盘上，重跑评分时不重复调用模型。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def path(self, sample_id: str) -> Path:
        return self.folder / f"{sample_id}.json"

    def get(self, sample_id: str) -> dict[str, Any] | None:
        path = self.path(sample_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def put(self, sample_id: str, payload: dict[str, Any]) -> None:
        self.path(sample_id).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )


async def run_all(
    jobs: list[tuple[str, Callable[[], Awaitable[dict[str, Any]]]]],
    store: Store,
    *,
    key: str,
    force: bool = False,
    concurrency: int = CONCURRENCY,
    only: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    semaphore = asyncio.Semaphore(concurrency)

    async def one(sample_id: str, call: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        if not force and (cached := store.get(sample_id)) and cached.get("ok"):
            return cached
        if only and sample_id not in only:
            return store.get(sample_id) or {"ok": False, "error": "未运行"}
        async with semaphore:
            for attempt in range(4):
                try:
                    started = time.perf_counter()
                    payload = await call()
                    payload.update(ok=True, seconds=round(time.perf_counter() - started, 1))
                    store.put(sample_id, payload)
                    print(f"  {sample_id} 完成 {payload['seconds']} 秒")
                    return payload
                except LLMError as error:
                    message = secrets.redact(str(error), key)
                    if not error.retryable or attempt == 3:
                        payload = {"ok": False, "error": message}
                        store.put(sample_id, payload)
                        print(f"  {sample_id} 失败：{message[:200]}")
                        return payload
                    await asyncio.sleep(3 * (attempt + 1))
                except Exception as error:  # 输出不合格等，不算接口故障，直接记下
                    payload = {
                        "ok": False,
                        "error": secrets.redact(f"{type(error).__name__}: {error}", key),
                    }
                    store.put(sample_id, payload)
                    print(f"  {sample_id} 失败：{payload['error'][:200]}")
                    return payload
        raise AssertionError("unreachable")

    results = await asyncio.gather(*(one(sample_id, call) for sample_id, call in jobs))
    return dict(zip([job[0] for job in jobs], results, strict=True))


def report_usage(recorder: InMemoryRecorder) -> None:
    records = recorder.records
    if not records:
        print("没有新的模型调用（全部读的是缓存）。")
        return
    seconds = [record.latency_ms / 1000 for record in records]
    print(
        f"调用 {len(records)} 次，失败 {sum(not r.success for r in records)} 次，"
        f"单次耗时 中位 {statistics.median(seconds):.1f} 秒 / 最长 {max(seconds):.1f} 秒"
    )
    print(
        f"token：输入 {sum(r.input_tokens for r in records)}，"
        f"输出 {sum(r.output_tokens for r in records)}，"
        f"其中思考 {sum(r.reasoning_tokens for r in records)}"
    )
    for record in records:
        if record.error:
            print("  错误：", record.error[:200])
