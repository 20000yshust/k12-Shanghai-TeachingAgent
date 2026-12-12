"""把一批小图拼成一张对照表，方便人工核对标注。

    uv run python -I scripts/experiments/contact_sheet.py 清单.json 输出.jpg [--cell 640x120] [--cols 2]

清单是一个列表，每项 {"file": 图片路径, "note": 说明}。每行左侧写序号，note 只打印不画在图上。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def build(
    items: list[dict], output: Path, *, cell: tuple[int, int], columns: int, zoom: float
) -> None:
    width, height = cell
    rows = -(-len(items) // columns)
    font = ImageFont.load_default(size=22)
    gutter = 70
    sheet = Image.new("RGB", (columns * (gutter + width), rows * (height + 8)), "white")
    draw = ImageDraw.Draw(sheet)
    for number, item in enumerate(items, start=1):
        column, row = (number - 1) % columns, (number - 1) // columns
        x0 = column * (gutter + width)
        y0 = row * (height + 8)
        with Image.open(item["file"]) as source:
            picture = source.convert("RGB")
        scale = min(width / picture.width, height / picture.height) * zoom
        scale = max(scale, 0.05)
        size = (max(1, int(picture.width * scale)), max(1, int(picture.height * scale)))
        picture = picture.resize(size, Image.Resampling.LANCZOS)
        draw.rectangle([x0, y0, x0 + gutter + width, y0 + height], outline=(200, 200, 200))
        draw.text((x0 + 8, y0 + 8), str(number), fill=(200, 0, 0), font=font)
        sheet.paste(picture, (x0 + gutter, y0 + (height - size[1]) // 2))
        print(f"{number:>3} | {item.get('note', '')}")
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, quality=90)
    print(f"\n已生成 {output}（{sheet.width}x{sheet.height}）")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cell", default="640x120")
    parser.add_argument("--cols", type=int, default=2)
    parser.add_argument("--zoom", type=float, default=0.96, help="贴满格子的程度")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int, default=0, help="到第几条为止，0 表示全部")
    args = parser.parse_args()
    items = json.loads(args.manifest.read_text(encoding="utf-8"))
    items = items[args.start - 1 : args.end or len(items)]
    width, height = (int(part) for part in args.cell.lower().split("x"))
    build(items, args.output, cell=(width, height), columns=args.cols, zoom=args.zoom)
    return 0


if __name__ == "__main__":
    sys.exit(main())
