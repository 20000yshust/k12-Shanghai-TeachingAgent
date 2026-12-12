"""实验一（下）评分：模型指的第一个错步，和人工核对的标准答案是不是同一行。

    uv run python -I scripts/experiments/score_exp1b.py v1 [--detail] [--show 01]

模型的分步和标准答案的分行不一定一样，所以按文字对齐：模型的每一步去对最像的一条标准行。
判定（对着模型的第一个判错步骤）：
  命中   对上的正是标准答案里第一个出错的行；
  偏早   把标准答案里没错的一行（在第一个错行之前）判成了错；
  偏晚   对上了第一个错行之后的某一行；
  漏判   没找到错步，或者判了全对；
  没对上 模型的步骤和标准行对不上（多半是读错了），要人工看（--show 编号）。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import SAMPLES_DIR, TRUTH_DIR  # noqa: E402

CANON = {
    "\\times": "×",
    "\\Delta": "Δ",
    "\\cdot": "·",
    "\\div": "÷",
    "\\leq": "≤",
    "\\geq": "≥",
    "\\neq": "≠",
    "\\pi": "π",
    "\\sqrt": "√",
    "\\triangle": "△",
    "\\angle": "∠",
    "\\cong": "≌",
    "\\sim": "∽",
    "\\left": "",
    "\\right": "",
    "\\,": "",
    "\\;": "",
    "\\!": "",
    "\\quad": "",
    "\\text": "",
    "\\mathrm": "",
    "\\mathbf": "",
    "\\dfrac": "\\frac",
    "\\cancel": "",
    "^{\\circ}": "°",
    "^\\circ": "°",
}


def normalise(text: str) -> str:
    text = re_strip_note(text)
    for source, target in sorted(CANON.items(), key=lambda item: -len(item[0])):
        text = text.replace(source, target)
    text = text.replace("\\(", "").replace("\\)", "").replace("$", "")
    text = re.sub(r"[\s{}]", "", text)
    for source, target in (("−", "-"), ("—", "-"), ("－", "-"), ("＝", "="), ("＋", "+")):
        text = text.replace(source, target)
    return text.lower().strip(".,，。;；")


def re_strip_note(text: str) -> str:
    """去掉行尾的括注：标准答案里的“（常数项处有涂改）”这类说明。"""
    return re.sub(r"[（(][^（）()]*[）)]\s*$", "", text.strip())


def similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def align(text: str, truth_lines: list[str], *, floor: float = 0.55) -> tuple[int | None, float]:
    """模型的这一步最像标准答案的哪一行（从 1 数）。不像哪一行就返回 None。"""
    best, score = None, 0.0
    mine = normalise(text)
    for index, line in enumerate(truth_lines, start=1):
        ratio = similarity(mine, normalise(line))
        if ratio > score:
            best, score = index, ratio
    return (best, score) if score >= floor else (None, score)


def judge(grading: dict, truth: dict) -> dict:
    steps = grading.get("steps", [])
    wrong = [step for step in steps if not step.get("is_correct", True)]
    target = truth["first_error_line"]
    lines = [line["text"] for line in truth["lines"]]
    out = {"verdict": "没对上", "aligned": None, "score": 0.0, "false_alarms": 0, "type": grading.get("error_type", "")}
    if grading.get("final_correct") or not wrong:
        out["verdict"] = "漏判"
        return out
    # 优先看模型自己报的第一个错步；它和逐步判定不一致时，看第一个被判错的步骤。
    declared = [step for step in steps if step.get("index") == grading.get("first_error_step")]
    for step in ([*declared, *wrong] if declared else wrong):
        out["aligned"], out["score"] = align(step.get("student_text", ""), lines)
        if out["aligned"] is not None:
            break
    if out["aligned"] is None:
        return out
    if out["aligned"] == target:
        out["verdict"] = "命中"
    elif out["aligned"] < target:
        out["verdict"] = "偏早"
    else:
        out["verdict"] = "偏晚"
    truth_ok = {index for index, line in enumerate(lines, start=1) if truth["lines"][index - 1]["ok"]}
    alarms = 0
    for step in wrong:
        index, _ = align(step.get("student_text", ""), lines)
        if index in truth_ok:
            alarms += 1
    out["false_alarms"] = alarms
    return out


def load(tag: str) -> list[dict]:
    folder = SAMPLES_DIR / "_results" / f"exp1b_{tag}"
    rows = []
    for path in sorted((TRUTH_DIR / "scratchmath").glob("*.json")):
        result_path = folder / path.name
        if not result_path.exists():
            continue
        result = json.loads(result_path.read_text(encoding="utf-8"))
        truth = json.loads(path.read_text(encoding="utf-8"))
        rows.append({"id": path.stem, "truth": truth, "result": result})
    return rows


def reading_quality(result: dict, truth: dict) -> tuple[float, int]:
    """读出来的每一行，最像标准答案的哪一行，像到什么程度。返回（平均相似度，读出的行数）。"""
    lines = [line["text"] for line in truth["lines"]]
    read = result.get("read", {}).get("lines", [])
    scores = [max((similarity(normalise(line), normalise(other)) for other in lines), default=0.0) for line in read]
    return (statistics.mean(scores) if scores else 0.0), len(read)


ORDER = ("命中", "偏晚", "偏早", "漏判", "没对上")


def tally(rows: list[dict], key: str) -> dict:
    counts = {name: 0 for name in ORDER}
    for row in rows:
        if row["result"].get("ok"):
            counts[row[key]["verdict"]] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag")
    parser.add_argument("--detail", action="store_true", help="每份一行")
    parser.add_argument("--show", default="", help="看某一份的详情：标准答案和模型的步骤")
    args = parser.parse_args()

    rows = load(args.tag)
    if not rows:
        print(f"没有标签 {args.tag} 的结果。")
        return 1
    for row in rows:
        result = row["result"]
        if not result.get("ok"):
            continue
        row["image"] = judge(result["image"], row["truth"])
        row["text"] = judge(result["text"], row["truth"])
        row["reading"] = reading_quality(result, row["truth"])

    usable = [row for row in rows if row["result"].get("ok")]
    print(f"标签 {args.tag}：{len(usable)} 份有结果（共 {len(rows)} 份有标准答案）")
    for key, label in (("image", "对着图批"), ("text", "对着读出的文字批")):
        counts = tally(usable, key)
        hit, late = counts["命中"], counts["偏晚"]
        print(
            f"  {label}：命中 {hit}，偏晚 {late}，偏早 {counts['偏早']}，"
            f"漏判 {counts['漏判']}，没对上 {counts['没对上']}"
            f"   → 指对了那行 {hit}/{len(usable)}，至少指到了后面 {hit + late}/{len(usable)}"
        )
        types = sum(row[key]["type"] == row["truth"]["type"] for row in usable)
        alarms = sum(row[key]["false_alarms"] for row in usable)
        print(f"      错因分类对上 {types}/{len(usable)}；把没错的行判成错共 {alarms} 处")
    quality = statistics.mean(row["reading"][0] for row in usable)
    same_lines = sum(row["reading"][1] == len(row["truth"]["lines"]) for row in usable)
    seconds = [row["result"]["seconds"] for row in usable]
    print(
        f"  读图：读出的行和标准行平均相似度 {quality:.2f}；行数一样的 {same_lines}/{len(usable)}；"
        f"一份 {statistics.median(seconds):.0f} 秒（最长 {max(seconds):.0f} 秒）"
    )
    both = sum(row["image"]["verdict"] == row["text"]["verdict"] == "命中" for row in usable)
    print(f"  两种批法都命中 {both}；只有对着图批命中 {sum(row['image']['verdict'] == '命中' and row['text']['verdict'] != '命中' for row in usable)}；只有对着文字批命中 {sum(row['text']['verdict'] == '命中' and row['image']['verdict'] != '命中' for row in usable)}")

    if args.detail:
        print("\n编号  标准第一错行/行数  对着图批        对着文字批      错因(图/标准)  读图相似度")
        for row in usable:
            truth = row["truth"]
            image, text = row["image"], row["text"]
            print(
                f"{row['id']}   第 {truth['first_error_line']}/{len(truth['lines'])} 行"
                f"        {image['verdict']}→{image['aligned'] or '-'}      {text['verdict']}→{text['aligned'] or '-'}"
                f"        {image['type']}/{truth['type']}   {row['reading'][0]:.2f} ({row['reading'][1]} 行)"
            )

    if args.show:
        row = next((item for item in rows if item["id"] == args.show), None)
        if row is None:
            print("没有这份。")
            return 1
        truth, result = row["truth"], row["result"]
        print(f"\n{row['id']}  {truth['question']}")
        print("标准答案（X 是出错的行，第一个 X 是第一错行）：")
        for index, line in enumerate(truth["lines"], start=1):
            print(f"  {index} {'X' if not line['ok'] else ' '} {line['text']}")
        for key, label in (("read", "录入员读出的行"), ("image", "对着图批"), ("text", "对着文字批")):
            part = result.get(key, {})
            print(f"{label}：")
            if key == "read":
                for index, line in enumerate(part.get("lines", []), start=1):
                    print(f"  {index} {line}")
                if part.get("unclear"):
                    print("  看不清：", part["unclear"])
            else:
                print(f"  全对={part.get('final_correct')} 第一错步={part.get('first_error_step')} 错因={part.get('error_type')}")
                for step in part.get("steps", []):
                    print(f"  {step['index']} {'X' if not step['is_correct'] else ' '} {step['student_text']}  |  {step.get('issue', '')}")
                print("  批语：", part.get("comment", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
