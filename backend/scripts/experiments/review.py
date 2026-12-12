"""导出"模型看到的图"，供人工核对标准答案时看。

    uv run python -I scripts/experiments/review.py 手写草稿
    uv run python -I scripts/experiments/review.py 试卷

图放在 samples/_review/ 下，和送进模型的字节完全一样（长图另外给切片版）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import tile_bytes, view_bytes  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[3] / "samples"
REVIEW = SAMPLES / "_review"


def dump(source: Path, target: Path, *, tile: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if tile:
        for number, data in enumerate(tile_bytes(source), start=1):
            target.with_name(f"{target.stem}_t{number}.jpg").write_bytes(data)
    else:
        target.write_bytes(data := view_bytes(source))
        print(f"{target.name} {len(data) // 1024} KB")


def scratchmath() -> None:
    manifest = json.loads((SAMPLES / "scratchmath" / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest["items"]:
        source = SAMPLES / "scratchmath" / item["file"]
        dump(
            source,
            REVIEW / "scratchmath" / f"{source.stem}.jpg",
            tile=item["height"] > item["width"] * 1.5,
        )


def exam() -> None:
    manifest = json.loads((SAMPLES / "exam_papers" / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest["items"]:
        source = SAMPLES / "exam_papers" / item["file"]
        dump(
            source,
            REVIEW / "exam" / f"{source.stem}.jpg",
            tile=item["height"] > item["width"] * 1.5,
        )


def main() -> int:
    {"scratchmath": scratchmath, "exam": exam}[sys.argv[1]]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
