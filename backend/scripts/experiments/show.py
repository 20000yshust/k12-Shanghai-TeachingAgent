"""打印某一批样本的题目和参考信息，人工定标准答案时看。

    uv run python -I scripts/experiments/show.py scratchmath 1 5
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SAMPLES = Path(__file__).resolve().parents[3] / "samples"


def main() -> int:
    name, start, end = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    items = json.loads((SAMPLES / name / "manifest.json").read_text(encoding="utf-8"))["items"]
    for number in range(start, end + 1):
        item = items[number - 1]
        print(f"===== {number} =====")
        for key, value in item.items():
            if key in ("file", "width", "height", "question_id") or not value:
                continue
            text = str(value).replace("\n", " ")
            if key == "solution":
                text = text[:700]
            print(f"[{key}] {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
