"""实验二（补）：题目框的两步定位。

    uv run python -I scripts/experiments/run_exp2z.py run [--thinking low] [--concurrency 8]
    uv run python -I scripts/experiments/run_exp2z.py score

第一步的框（exp2_pages_grid 的结果）偏得多：上下沿一半在半厘米内，但有 15% 偏出一整道题。
这里试第二步：按第一步的框把那一带裁出来放大，两边画上整页的刻度，把这道题的开头几句告诉模型，
让它重新报框。score 把新旧两版框和数据集标注比。只打印结果和统计，不打印密钥。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import sys
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import SAMPLES_DIR, Store, image_part, make_provider, report_usage, run_all  # noqa: E402

from app.llm.images import text_part  # noqa: E402
from app.llm.types import NO_THINKING, Thinking  # noqa: E402

OLD_FOLDER = SAMPLES_DIR / "_results" / "exp2_pages_grid"
REACH = 70  # 第一步的框上下各多裁多少（页高的千分比）
STRIP_WIDTH = 900
RULER = 64

SYSTEM = """你是录入员。这是一页试卷的一段的放大图，左右两边标着刻度，是整页的纵坐标（页高的千分比，0 在页顶，1000 在页底）。图上每 10 个千分比画了一条极浅的横线。
任务：找到指定的一道题在这段图里的位置，报出它的框。
## 规则
- box 写 [x0, y0, x1, y1]，都是相对整页的千分比。y0、y1 照两边的刻度读；x0 写 0，x1 写 1000。
- 这道题从题号那一行的上沿开始，到它的最后一行（有作答就是作答的末尾，没有作答就是题目的末尾）的下沿结束。不包括相邻的题。
- 给你的题干开头是用来认题的。先找到题号，再定上下沿。"""


class Box(BaseModel):
    box: list[int] = Field(description="[x0, y0, x1, y1]，相对整页的千分比")
    found: Literal["yes", "not_in_view"] = Field(
        default="yes", description="这道题不在这段图里（被裁掉了）就填 not_in_view"
    )


def valid(box: object) -> bool:
    return (
        isinstance(box, list)
        and len(box) == 4
        and all(isinstance(number, int) for number in box)
        and 0 <= box[0] < box[2] <= 1000
        and 0 <= box[1] < box[3] <= 1000
    )


def digits(text: str) -> str:
    return "".join(character for character in text if character.isdigit())


def strip_bytes(path: Path, box: list[int]) -> tuple[bytes, int, int]:
    """按第一步的框裁出上下各多 70‰ 的一段，两边画上整页刻度。返回（JPEG 数据, 这段的上沿, 下沿，都是千分比）。"""
    with Image.open(path) as source:
        page = source.convert("RGB")
        page.thumbnail((1600, 1600))
    width, height = page.size
    top = max(0, box[1] - REACH)
    bottom = min(1000, box[3] + REACH)
    if bottom - top < 60:  # 太短的一段看不出行，拉宽到 60‰
        middle = (top + bottom) // 2
        top, bottom = max(0, middle - 30), min(1000, middle + 30)
    piece = page.crop((0, top * height // 1000, width, bottom * height // 1000))
    scale = STRIP_WIDTH / piece.width
    piece = piece.resize((STRIP_WIDTH, max(1, round(piece.height * scale))))
    canvas = Image.new("RGB", (STRIP_WIDTH + 2 * RULER, piece.height), "white")
    canvas.paste(piece, (RULER, 0))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=15)
    for value in range(0, 1001, 10):
        if not top <= value <= bottom:
            continue
        y = round((value - top) / (bottom - top) * piece.height)
        if value % 50 == 0:
            draw.line([(0, y), (canvas.width, y)], fill=(225, 228, 232), width=1)
        draw.line([(0, y), (RULER - 34, y)], fill=(170, 30, 30), width=1)
        draw.line([(canvas.width - RULER + 34, y), (canvas.width, y)], fill=(170, 30, 30), width=1)
        if value % 20 == 0:
            draw.text((RULER - 31, y - 8), str(value), fill=(170, 30, 30), font=font)
            draw.text((canvas.width - RULER + 3, y - 8), str(value), fill=(170, 30, 30), font=font)
    buffer = io.BytesIO()
    canvas.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue(), top, bottom


def jobs() -> list[tuple[str, object, dict]]:
    manifest = json.loads(
        (SAMPLES_DIR / "exam_papers" / "manifest.json").read_text(encoding="utf-8")
    )
    found = []
    for item in manifest["items"]:
        name = Path(item["file"]).stem
        path = OLD_FOLDER / f"{name}.json"
        if not path.exists():
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        if not result.get("ok"):
            continue
        for question in result["questions"]:
            if valid(question.get("box")):
                found.append(
                    (
                        f"{name}-q{digits(str(question['number']))}",
                        SAMPLES_DIR / "exam_papers" / item["file"],
                        question,
                    )
                )
    return found


async def run(args: argparse.Namespace) -> int:
    provider, recorder, key = make_provider()
    thinking = (
        Thinking(enabled=True, effort=args.thinking) if args.thinking != "none" else NO_THINKING
    )

    def build(sample_id: str, path: Path, question: dict):
        data, top, bottom = strip_bytes(path, question["box"])
        part = image_part(data)
        head = " ".join(str(question.get("stem", "")).split())[:70]

        async def call(part=part, top=top, bottom=bottom) -> dict:
            box = await provider.chat_structured(
                Box,
                [
                    {"role": "system", "content": SYSTEM},
                    {
                        "role": "user",
                        "content": [
                            text_part(
                                f"这段图是整页的第 {top} 到 {bottom} 千分比。\n"
                                f"找第 {question['number']} 题。题干开头：{head}\n报出它的框。"
                            ),
                            part,
                        ],
                    },
                ],
                temperature=0,
                thinking=thinking,
            )
            return {
                "box": box.box,
                "found": box.found,
                "old": question["box"],
                "span": [top, bottom],
            }

        return (sample_id, call)

    pairs = [build(*found) for found in jobs()]
    print(f"两步定位：{len(pairs)} 道题，思考 {args.thinking}")
    store = Store(SAMPLES_DIR / "_results" / "exp2_zoom")
    await run_all(pairs, store, key=key, force=args.force, concurrency=args.concurrency)
    report_usage(recorder)
    return 0


def score() -> int:
    manifest = json.loads(
        (SAMPLES_DIR / "exam_papers" / "manifest.json").read_text(encoding="utf-8")
    )
    store = Store(SAMPLES_DIR / "_results" / "exp2_zoom")
    old, new = (
        {"top": [], "bottom": [], "left": [], "right": []},
        {"top": [], "bottom": [], "left": [], "right": []},
    )
    misses = outside = total = found_not = 0
    for item in manifest["items"]:
        name = Path(item["file"]).stem
        width, height = item["width"], item["height"]
        truth = {}
        for box in item["boxes"]:
            number = digits(box["question_id"])
            relative = [
                round(v * 1000 / (width if index % 2 == 0 else height))
                for index, v in enumerate(box["xyxy"])
            ]
            truth.setdefault(number, []).append(relative)
        for sample_id, _path, question in jobs():
            if not sample_id.startswith(f"{name}-q"):
                continue
            saved = store.get(sample_id)
            number = digits(str(question["number"]))
            if (
                saved is None
                or not saved.get("ok")
                or number not in truth
                or len(truth[number]) != 1
            ):
                continue
            total += 1
            target = truth[number][0]
            for label, box in (("old", saved["old"]), ("new", saved.get("box"))):
                if not valid(box):
                    continue
                table = old if label == "old" else new
                table["top"].append(box[1] - target[1])
                table["bottom"].append(box[3] - target[3])
                table["left"].append(box[0] - target[0])
                table["right"].append(box[2] - target[2])
            if saved.get("found") == "not_in_view":
                found_not += 1
            top, bottom = saved.get("span", [0, 1000])
            if not top - 5 <= target[1] or not target[3] <= bottom + 5:
                outside += 1  # 真实的框本来就有一截在放大图之外，模型没法报对
    print(
        f"比了 {total} 道题；其中真实的框有一部分在放大图之外的 {outside} 道；模型说“不在这段图里”的 {found_not} 道"
    )
    for label, table in (("第一步（整页估）", old), ("第二步（局部放大）", new)):
        print(label)
        for edge, name in (
            ("top", "上沿"),
            ("bottom", "下沿"),
            ("left", "左沿"),
            ("right", "右沿"),
        ):
            values = sorted(abs(value) for value in table[edge])
            if not values:
                continue
            print(
                f"  {name}偏差：中位 {statistics.median(values):.0f}‰；"
                f"10‰ 内 {sum(v <= 10 for v in values)}，20‰ 内 {sum(v <= 20 for v in values)}，"
                f"超过 40‰ 的 {sum(v > 40 for v in values)}（共 {len(values)}）"
            )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("part", choices=["run", "score"])
    parser.add_argument("--thinking", choices=["low", "medium", "none"], default="low")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run(args)) if args.part == "run" else score()


if __name__ == "__main__":
    sys.exit(main())
