"""用真实模型走一遍批改员的完整流程：造一张手写体字体的解答图片，让模型逐步批改。

    uv run python scripts/smoke_grade.py

这只是打通流程的冒烟测试，字体是印刷体的手写风格，代替不了学生的真实笔迹。
真正的准确率要等阶段 0 的实验一，用学生自己的手写照片来测。
只打印结果，不打印密钥。
"""

from __future__ import annotations

import asyncio
import json
import random
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app import secrets
from app.agents.roles import grade_handwritten
from app.llm.images import load_image_part
from app.llm.openai_compat import OpenAICompatProvider
from app.llm.usage import InMemoryRecorder, LoggingProvider
from app.packs import load_subject_pack

BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-flash"
HANDWRITING_FONTS = (
    "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
    "/System/Library/Fonts/Supplemental/Chalkboard.ttc",
)

QUESTION = "解方程 $2(x-3)=10$。"
REFERENCE = "去括号：$2x-6=10$。移项：$2x=16$。系数化为 1：$x=8$。"
# 学生的作答：第一步去括号时漏乘了 3，后面一路错下去。
STUDENT_LINES = ["2x - 3 = 10", "2x = 10 + 3", "2x = 13", "x = 13/2", "x = 6.5"]
EXPECTED_FIRST_ERROR_STEP = 1


def handwriting_font() -> str | None:
    return next((item for item in HANDWRITING_FONTS if Path(item).exists()), None)


def make_work_image(path: Path) -> None:
    font = handwriting_font()
    face = ImageFont.truetype(font, 54) if font else ImageFont.load_default(size=54)
    paper = Image.new("RGB", (900, 520), (251, 249, 243))
    draw = ImageDraw.Draw(paper)
    y = 40
    for line in STUDENT_LINES:
        draw.text((120 + random.randint(-8, 8), y), line, fill=(38, 40, 62), font=face)
        y += 88
    # 轻微倾斜和噪点，让它不那么像打印稿。
    paper = paper.rotate(-1.2, expand=False, fillcolor=(251, 249, 243))
    pixels = paper.load()
    for _ in range(6000):
        x, noise_y = random.randint(0, paper.width - 1), random.randint(0, paper.height - 1)
        shade = random.randint(215, 240)
        pixels[x, noise_y] = (shade, shade, shade - 3)
    paper.save(path)


async def main() -> int:
    key, source = secrets.resolve_key(None, BASE_URL)
    if not key:
        print("没有找到密钥。")
        return 1
    print(f"密钥来源：{source}    模型：{MODEL}")
    recorder = InMemoryRecorder()
    provider = LoggingProvider(
        OpenAICompatProvider(base_url=BASE_URL, api_key=key, model=MODEL, timeout=180.0), recorder
    )
    pack = load_subject_pack("math")

    with tempfile.TemporaryDirectory() as folder:
        image_path = Path(folder) / "work.png"
        make_work_image(image_path)
        font_name = Path(handwriting_font() or "default").name
        print(f"图片：{image_path.name}，{image_path.stat().st_size} 字节；字体：{font_name}")
        started = time.perf_counter()
        result = await grade_handwritten(
            provider,
            pack,
            question=QUESTION,
            reference_solution=REFERENCE,
            images=[load_image_part(image_path)],
        )

    elapsed = time.perf_counter() - started
    print(f"\n耗时 {elapsed:.1f} 秒")
    for record in recorder.records:
        print(
            f"调用：角色={record.context.role} 用途={record.context.purpose} 成功={record.success} "
            f"耗时={record.latency_ms} 毫秒 入={record.input_tokens} 出={record.output_tokens} "
            f"其中思考={record.reasoning_tokens}"
        )
        if record.error:
            print(f"  错误：{secrets.redact(record.error, key)}")

    print("\n批改结果：")
    print(secrets.redact(json.dumps(result.model_dump(), ensure_ascii=False, indent=2), key))
    print(f"\n错因：{pack.error_type_name(result.error_type)}")
    hit = result.first_error_step == EXPECTED_FIRST_ERROR_STEP
    verdict = "对" if hit else "不对"
    print(
        f"定位：第一个出错的步骤是第 {result.first_error_step} 步，"
        f"期望第 {EXPECTED_FIRST_ERROR_STEP} 步 → {verdict}"
    )
    return 0 if result.steps and hit else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
