"""实验一（上）评分：把模型的转写和标准答案归一化后逐张对比，打印对照表供人工裁定。

    uv run python -I scripts/experiments/score_exp1a.py raw_medium

自动指标只是初筛：写法等价（\\triangle 和 △、大小写）不算错，真正的等价性在 truth/hme100k_verdicts.json 里人工裁定。
"""

from __future__ import annotations

import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import SAMPLES_DIR, TRUTH_DIR  # noqa: E402

SYMBOLS = {
    "\\triangle": "\\Delta",
    "△": "\\Delta",
    "∠": "\\angle",
    "≌": "\\cong",
    "≤": "\\leq",
    "≥": "\\geq",
    "≠": "\\neq",
    "×": "\\times",
    "÷": "\\div",
    "·": "\\cdot",
    "π": "\\pi",
    "α": "\\alpha",
    "β": "\\beta",
    "√": "\\sqrt",
    "∈": "\\in",
    "⇒": "\\Rightarrow",
    "→": "\\rightarrow",
    "±": "\\pm",
    "□": "\\square",
    "④": "\\textcircled{4}",
    "°": "^{\\circ}",
    "﹣": "-",
    "−": "-",
    "～": "\\sim",
}
DROPPED_COMMANDS = ("left", "right", "displaystyle", "quad", "qquad", "text", "mathrm")


def normalise(text: str) -> str:
    text = text.replace("\\cancel{", "{").replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    text = text.replace("\\leqslant", "\\leq").replace("\\geqslant", "\\geq")
    text = text.replace("\\vert", "|").replace("\\lvert", "|").replace("\\rvert", "|")
    for name in DROPPED_COMMANDS:
        text = text.replace(f"\\{name}", "")
    text = re.sub(r"\\[,;!]", "", text)
    text = text.replace("\\ ", "")  # LaTeX 里显式写的空格
    text = text.replace("^{\\prime}", "'").replace("^{′}", "'")
    for symbol, command in SYMBOLS.items():
        text = text.replace(symbol, command)
    text = re.sub(r"[\s{}]", "", text)
    return text.rstrip(".,，。")


def load_truth() -> tuple[dict[str, str], dict[str, str]]:
    truth = json.loads((TRUTH_DIR / "hme100k_truth.json").read_text(encoding="utf-8"))
    labels = {
        item["file"]: truth["overrides"].get(item["file"], {}).get("text", item["text"])
        for item in json.loads((SAMPLES_DIR / "hme100k" / "manifest.json").read_text(encoding="utf-8"))["items"]
    }
    return labels, truth["excluded"]


def table(variant: str) -> list[dict]:
    labels, excluded = load_truth()
    folder = SAMPLES_DIR / "_results" / f"exp1a_{variant}"
    rows = []
    for name, label in labels.items():
        if name in excluded:
            continue
        sample_id = Path(name).stem
        result = json.loads((folder / f"{sample_id}.json").read_text(encoding="utf-8"))
        guess = normalise(result["latex"]) if result.get("ok") else ""
        rows.append(
            {
                "id": sample_id,
                "ok": bool(result.get("ok")),
                "gt": normalise(label),
                "pred": guess,
                "raw_pred": result.get("latex", result.get("error", "")),
                "confidence": result.get("confidence"),
                "unclear": result.get("unclear", []),
            }
        )
    return rows


def main() -> int:
    variant = sys.argv[1] if len(sys.argv) > 1 else "raw_medium"
    rows = table(variant)
    exact = sum(row["ok"] and row["pred"] == row["gt"] for row in rows)
    case = sum(row["ok"] and row["pred"].lower() == row["gt"].lower() for row in rows)
    distance = 0
    total = 0
    for row in rows:
        gt, pred = row["gt"], row["pred"]
        total += len(gt)
        distance += round((1 - SequenceMatcher(None, gt, pred).ratio()) * (len(gt) + len(pred)) / 2)
    print(f"写法 {variant}：{len(rows)} 张")
    print(f"  归一化后完全一致 {exact}/{len(rows)}")
    print(f"  忽略大小写后一致 {case}/{len(rows)}")
    print(f"  字符错误率 {distance / total:.1%}")
    print(f"  自报低信心 {sum(r['confidence'] == 'low' for r in rows)} 张，标了看不清 {sum(bool(r['unclear']) for r in rows)} 张")
    print("\n不一致的：")
    for row in rows:
        if not row["ok"] or row["pred"].lower() != row["gt"].lower():
            flag = "" if row["ok"] else "【失败】"
            print(f"{row['id']} {flag}标准 {row['gt']}")
            print(f"      模型 {row['raw_pred']}  信心={row['confidence']} 看不清={row['unclear']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
