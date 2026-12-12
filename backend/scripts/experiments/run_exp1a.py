"""实验一（上）：手写式子转写。

    uv run python -I scripts/experiments/run_exp1a.py --thinking medium
    uv run python -I scripts/experiments/run_exp1a.py --thinking none --tag nothink

样本是 HME100K 里 35 张中国学生手写数学式子的照片，标准答案来自数据集标注（已人工核对）。
这里只负责调用模型和落盘，评分看 score_exp1a.py。只打印结果，不打印密钥。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    SAMPLES_DIR,
    Store,
    enlarged_png,
    image_part,
    make_provider,
    report_usage,
    run_all,
)

from app.llm.images import text_part  # noqa: E402
from app.llm.types import NO_THINKING, Thinking  # noqa: E402

EXCLUDED = {"images/10.png"}  # 人工核对时发现标注对不上：等号后面的内容被涂掉了


class Transcription(BaseModel):
    latex: str = Field(description="图片里的手写数学式子，写成 LaTeX")
    confidence: Literal["high", "medium", "low"]
    unclear: list[str] = Field(default_factory=list, description="看不清或被划掉的部分，没有就留空")


SYSTEM = """你是录入员。任务：把图片里的手写数学式子原样转写成 LaTeX。

## 规则
- 只转写学生写了什么。不要纠正，不要补全，不要计算。学生写错了也照抄。
- 用标准 LaTeX：分数 \\frac{}{}，根号 \\sqrt{}，角 \\angle，三角形 \\triangle，全等 \\cong，相似 \\sim，度数 ^\\circ，乘号 \\times，点乘 \\cdot，除号 \\div，小于等于 \\leq，大于等于 \\geq，不等于 \\neq。
- 上下标用 ^ 和 _，多于一个字符时加花括号。
- 看不清的字符写 □，并在 unclear 里说明它在哪里。不要猜。
- 被划掉的内容也照抄，用 \\cancel{...} 包起来。
- 图片边缘被切掉一半的字符不算，只转写完整的字符。"""


def build_jobs(provider, items: list[dict], thinking: Thinking, *, upscale: bool):
    jobs = []
    for item in items:
        path = SAMPLES_DIR / "hme100k" / item["file"]
        enlarged = enlarged_png(path) if upscale else None
        if enlarged is not None:
            part = image_part(enlarged, "image/png")
        else:
            part = image_part(path.read_bytes())

        async def call(part=part) -> dict:
            result = await provider.chat_structured(
                Transcription,
                [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": [text_part("转写这张图里的手写式子。"), part]},
                ],
                temperature=0,
                thinking=thinking,
            )
            return result.model_dump()

        jobs.append((item["file"].split("/")[1].removesuffix(".png"), call))
    return jobs


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--thinking", choices=["medium", "none"], default="medium")
    parser.add_argument("--upscale", action="store_true", help="很小的图先放大 3 倍再送")
    parser.add_argument("--tag", default="", help="结果文件夹名后缀，区分不同跑法")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    manifest = json.loads((SAMPLES_DIR / "hme100k" / "manifest.json").read_text(encoding="utf-8"))
    items = [item for item in manifest["items"] if item["file"] not in EXCLUDED]
    provider, recorder, key = make_provider()
    thinking = Thinking(enabled=True, effort="medium") if args.thinking == "medium" else NO_THINKING
    variant = (
        ("up" if args.upscale else "raw")
        + "_"
        + args.thinking
        + ("_" + args.tag if args.tag else "")
    )
    print(f"转写实验：{len(items)} 张，写法 {variant}，思考 {args.thinking}，放大 {args.upscale}")
    store = Store(SAMPLES_DIR / "_results" / f"exp1a_{variant}")
    await run_all(
        build_jobs(provider, items, thinking, upscale=args.upscale),
        store,
        key=key,
        force=args.force,
    )
    report_usage(recorder)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
