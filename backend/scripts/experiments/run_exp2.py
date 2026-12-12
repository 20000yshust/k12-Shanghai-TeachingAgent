"""实验二：试卷解析。切题、题干和公式识别、对错和扣分判读。

    uv run python -I scripts/experiments/run_exp2.py pages [--grid] [--thinking medium] [--tag 名字]
    uv run python -I scripts/experiments/run_exp2.py marked [--tag 名字]

pages：4 份印刷试卷共 14 页，题目框有 AI 标注（交叉复核过，没有逐个人工核对），用来量切题准不准。
marked：3 张带老师批改痕迹的练习照片，量对错和扣分读得准不准。没有标准答案，靠人工对照。
这里只调用模型和落盘，评分看 score_exp2.py。只打印结果，不打印密钥。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    SAMPLES_DIR,
    Store,
    image_part,
    make_provider,
    report_usage,
    run_all,
    view_bytes,
)

from app.llm.images import text_part  # noqa: E402
from app.llm.types import NO_THINKING, Thinking  # noqa: E402


class ExamQuestion(BaseModel):
    number: str = Field(description="题号，照卷面的写法，例如 1、17、(13)")
    box: list[int] = Field(description="[x0, y0, x1, y1]，这道题在页面上的位置，相对页宽页高的千分比")
    stem: str = Field(description="题干原文，公式用 LaTeX，填空的横线写 ____")
    options: list[str] = Field(default_factory=list, description="选项原文，一项一条；没有就留空")
    has_figure: bool = Field(default=False, description="这道题有没有配图")
    figure_note: str = Field(default="", description="配图里有什么，一句话")
    kind: Literal["choice", "fill", "solve"] = Field(description="选择题、填空题、解答题")


class ExamPage(BaseModel):
    title: str = Field(default="", description="卷首的标题，例如“高三数学”")
    questions: list[ExamQuestion]


class MarkedQuestion(BaseModel):
    number: str = Field(description="题号，照卷面的写法")
    box: list[int] = Field(description="[x0, y0, x1, y1]，从题号到这道题作答的末尾，相对页宽页高的千分比")
    stem: str = Field(default="", description="题目原文，公式用 LaTeX")
    student_answer: str = Field(default="", description="学生写的作答，原样转写；没写就是空字符串")
    mark: Literal["correct", "wrong", "partial", "blank"]
    score_awarded: float | None = Field(default=None, description="这道题实得的分；卷面没写数字填 null")
    score_deducted: float | None = Field(default=None, description="被扣的分；卷面没写数字填 null")
    comment: str = Field(default="", description="老师写的评语")


class MarkedPage(BaseModel):
    questions: list[MarkedQuestion]
    total_score: float | None = Field(default=None, description="卷面写的总分；没写填 null")
    unclear: list[str] = Field(default_factory=list)


PAGES_SYSTEM = """你是录入员。任务：把一页试卷读出来，按小题切开。

## 规则
- 按题号把这一页切成小题。每道小题给一个框，要紧贴这道题：从题号那一行开始，到这道题的最后一行结束，选项、答题横线都算在内；不包括下一题。
- box 写 [x0, y0, x1, y1]，是相对页面宽和高的千分比，各是 0 到 1000 的整数。(x0, y0) 是左上角，(x1, y1) 是右下角。
- 题干原样转写，公式用 LaTeX：\\frac{}{}、\\sqrt{}、^\\circ、\\times、\\pi、\\leq、\\geq。填空的横线写 ____。
- 选择题的选项放进 options，一项一条，不写选项字母。
- 配图（图形、表格、坐标图）不要转写，用一句话写在 figure_note 里。
- 大题的小问 (1)(2)(3) 和各小问的分值留在题干里。
- 页眉、注意事项、页脚不算题。看不清的字写"[看不清]"，不要猜。"""

GRID_NOTE = """
- 图上画了浅色的方格，每格是页宽、页高的十分之一，边上标了 0 到 1000 的刻度。估 box 的位置时照着刻度读。"""

MARKED_SYSTEM = """你是录入员。任务：读一页老师批改过的练习或试卷。

## 规则
- 按题号切开。每道题给一个框：从题号那一行开始，到学生这道题的作答结束。box 写 [x0, y0, x1, y1]，是相对页面宽和高的千分比，各是 0 到 1000 的整数。
- 题目原文写在 stem 里，公式用 LaTeX。
- 学生写的作答原样转写在 student_answer 里，公式用 LaTeX。这道题没写就是空字符串。
- mark 是老师给的记号：对（勾、满分）是 correct；错（叉、圈、斜杠）是 wrong；部分对（半勾、扣了几分）是 partial；没做是 blank。
- score_awarded 是这道题实得的分，score_deducted 是被扣的分。卷面上没有写数字就填 null，不要按满分去推。
- 老师写的评语抄在 comment 里。
- 看不清的写"[看不清]"，不要猜。"""


def grid_bytes(path: Path) -> bytes:
    """在图上画十分之一的方格和刻度，帮模型估坐标。"""
    from PIL import Image, ImageDraw

    with Image.open(path) as source:
        image = source.convert("RGB")
        image.thumbnail((1600, 1600))
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for step in range(1, 10):
        x, y = width * step // 10, height * step // 10
        draw.line([(x, 0), (x, height)], fill=(90, 140, 230), width=1)
        draw.line([(0, y), (width, y)], fill=(90, 140, 230), width=1)
    for step in range(11):
        label = str(step * 100)
        draw.text((width * step // 10 + 2, 2), label, fill=(200, 40, 40))
        draw.text((2, height * step // 10 + 2), label, fill=(200, 40, 40))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("part", choices=["pages", "marked"])
    parser.add_argument("--grid", action="store_true", help="pages：图上画方格和刻度再送")
    parser.add_argument("--thinking", choices=["low", "medium", "none"], default="low")
    parser.add_argument("--tag", default="v1")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()

    provider, recorder, key = make_provider()
    thinking = Thinking(enabled=True, effort=args.thinking) if args.thinking != "none" else NO_THINKING

    if args.part == "pages":
        manifest = json.loads(
            (SAMPLES_DIR / "exam_papers" / "manifest.json").read_text(encoding="utf-8")
        )
        system = PAGES_SYSTEM + (GRID_NOTE if args.grid else "")

        def build(item: dict):
            path = SAMPLES_DIR / "exam_papers" / item["file"]
            data = grid_bytes(path) if args.grid else view_bytes(path)
            part = image_part(data)

            async def call(part=part) -> dict:
                page = await provider.chat_structured(
                    ExamPage,
                    [
                        {"role": "system", "content": system},
                        {
                            "role": "user",
                            "content": [text_part("读出这一页，按小题切开。"), part],
                        },
                    ],
                    temperature=0,
                    thinking=thinking,
                )
                return page.model_dump()

            return (Path(item["file"]).stem, call)

        jobs = [build(item) for item in manifest["items"]]
        label = f"exp2_pages_{args.tag}"
    else:
        system = MARKED_SYSTEM

        def build(path: Path):
            part = image_part(view_bytes(path))

            async def call(part=part) -> dict:
                page = await provider.chat_structured(
                    MarkedPage,
                    [
                        {"role": "system", "content": system},
                        {
                            "role": "user",
                            "content": [text_part("读出这一页上的题目、作答和老师的批改。"), part],
                        },
                    ],
                    temperature=0,
                    thinking=thinking,
                )
                return page.model_dump()

            return (path.stem, call)

        jobs = [build(path) for path in sorted((SAMPLES_DIR / "graded_papers" / "web").glob("*.jpg"))]
        label = f"exp2_marked_{args.tag}"

    print(f"试卷解析实验（{args.part}）：{len(jobs)} 页，标签 {args.tag}，思考 {args.thinking}")
    store = Store(SAMPLES_DIR / "_results" / label)
    await run_all(jobs, store, key=key, force=args.force, concurrency=args.concurrency)
    report_usage(recorder)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
