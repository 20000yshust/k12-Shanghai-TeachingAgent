"""从一张图里裁出一块并放大，人工核对细节时用。

    uv run python -I scripts/experiments/crop.py 原图 输出.jpg x0 y0 x1 y1 [放大倍数]

坐标是 0–1 的比例。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image


def main() -> int:
    source, output = Path(sys.argv[1]), Path(sys.argv[2])
    x0, y0, x1, y1 = (float(part) for part in sys.argv[3:7])
    zoom = float(sys.argv[7]) if len(sys.argv) > 7 else 2.0
    with Image.open(source) as image:
        image = image.convert("RGB")
        box = (int(x0 * image.width), int(y0 * image.height), int(x1 * image.width), int(y1 * image.height))
        piece = image.crop(box)
    piece = piece.resize((int(piece.width * zoom), int(piece.height * zoom)), Image.Resampling.LANCZOS)
    output.parent.mkdir(parents=True, exist_ok=True)
    piece.save(output, quality=92)
    print(f"{output.name} {piece.size[0]}x{piece.size[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
