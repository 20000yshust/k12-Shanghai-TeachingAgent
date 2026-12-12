"""实验二评分。

    uv run python -I scripts/experiments/score_exp2.py pages raw [--overlay]
    uv run python -I scripts/experiments/score_exp2.py marked v1

pages：模型的题目框和数据集标注的框比。按题号配对，算重合度（IoU）。
标注是 AI 标的、交叉复核过，没有逐个人工核对，所以对不上的要人看：--overlay 会把两种框画在页面上，
存到 samples/_review/exp2/ 里。
marked：没有标准答案，把模型读出的题号、作答、记号、得分排出来，对着原图人工看。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import SAMPLES_DIR  # noqa: E402


def iou(a: list[int], b: list[int]) -> float:
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[2], b[2])
    bottom = min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.0
    inside = (right - left) * (bottom - top)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inside
    return inside / union if union > 0 else 0.0


def digits(text: str) -> str:
    return "".join(character for character in text if character.isdigit())


def relative(box: list[int], width: int, height: int) -> list[int]:
    x0, y0, x1, y1 = box
    return [
        round(x0 * 1000 / width),
        round(y0 * 1000 / height),
        round(x1 * 1000 / width),
        round(y1 * 1000 / height),
    ]


def valid(box: object) -> bool:
    return (
        isinstance(box, list)
        and len(box) == 4
        and all(isinstance(number, int) for number in box)
        and 0 <= box[0] < box[2] <= 1000
        and 0 <= box[1] < box[3] <= 1000
    )


def score_pages(tag: str, *, overlay: bool) -> None:
    manifest = json.loads((SAMPLES_DIR / "exam_papers" / "manifest.json").read_text(encoding="utf-8"))
    folder = SAMPLES_DIR / "_results" / f"exp2_pages_{tag}"
    total = {"gt": 0, "pred": 0, "hit50": 0, "hit30": 0, "extra": 0, "bad": 0, "ious": []}
    print(f"切题（{tag}）：页  标注框  模型框  重合≥0.5  ≥0.3  多出的  框写坏了的  平均重合度")
    for item in manifest["items"]:
        name = Path(item["file"]).stem
        path = folder / f"{name}.json"
        if not path.exists():
            print(f"  {name}: 没有结果")
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        if not result.get("ok"):
            print(f"  {name}: 失败 {result.get('error', '')[:80]}")
            continue
        width, height = item["width"], item["height"]
        truth = [(digits(box["question_id"]), relative(box["xyxy"], width, height)) for box in item["boxes"]]
        predictions = result.get("questions", [])
        good = [question for question in predictions if valid(question.get("box"))]
        bad = len(predictions) - len(good)
        covered = [0.0] * len(truth)
        matched_ious = []
        extra = 0
        for question in good:
            number = digits(str(question.get("number", "")))
            box = question["box"]
            overlaps = [(iou(box, other), index) for index, (other_number, other) in enumerate(truth) if other_number == number]
            best = max(overlaps, default=(0.0, -1))
            if best[0] >= 0.3:
                covered[best[1]] = max(covered[best[1]], best[0])
                matched_ious.append(best[0])
            else:
                extra += 1
        hit50 = sum(value >= 0.5 for value in covered)
        hit30 = sum(value >= 0.3 for value in covered)
        mean_iou = statistics.mean(matched_ious) if matched_ious else 0.0
        print(
            f"  {name[-22:]:<24} {len(truth):>4} {len(predictions):>7} {hit50:>9} {hit30:>5} {extra:>7} {bad:>10}"
            f"   {mean_iou:.2f}"
        )
        total["gt"] += len(truth)
        total["pred"] += len(predictions)
        total["hit50"] += hit50
        total["hit30"] += hit30
        total["extra"] += extra
        total["bad"] += bad
        total["ious"] += matched_ious
        if overlay:
            draw_overlay(SAMPLES_DIR / "exam_papers" / item["file"], truth, good, name, tag, width, height)
    print(
        f"合计：标注 {total['gt']} 个框，模型给了 {total['pred']} 个；重合≥0.5 的 {total['hit50']}，"
        f"≥0.3 的 {total['hit30']}；多出 {total['extra']} 个，写坏了 {total['bad']} 个；"
        f"配上的平均重合度 {statistics.mean(total['ious']) if total['ious'] else 0:.2f}"
    )


def draw_overlay(source: Path, truth: list, predictions: list, name: str, tag: str, width: int, height: int) -> None:
    from PIL import Image, ImageDraw

    target = SAMPLES_DIR / "_review" / "exp2"
    target.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        image = image.convert("RGB")
        draw = ImageDraw.Draw(image)
        scale_x, scale_y = width / 1000, height / 1000

        def box_of(box: list[int]) -> tuple[int, int, int, int]:
            return (round(box[0] * scale_x), round(box[1] * scale_y), round(box[2] * scale_x), round(box[3] * scale_y))

        for number, box in truth:
            draw.rectangle(box_of(box), outline=(0, 160, 60), width=5)
        for question in predictions:
            draw.rectangle(box_of(question["box"]), outline=(220, 30, 30), width=3)
            x, y = box_of(question["box"])[:2]
            draw.text((x + 6, y + 6), str(question.get("number", "")), fill=(220, 30, 30))
        image.thumbnail((1400, 1400))
        image.save(target / f"{tag}-{name}.jpg", quality=85)


def score_marked(tag: str) -> None:
    folder = SAMPLES_DIR / "_results" / f"exp2_marked_{tag}"
    for path in sorted(folder.glob("*.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        print(f"\n{path.stem}：{'失败 ' + result.get('error', '')[:100] if not result.get('ok') else str(len(result.get('questions', []))) + ' 道题'}")
        if not result.get("ok"):
            continue
        print(f"  总分 {result.get('total_score')}；看不清 {result.get('unclear')}")
        for question in result.get("questions", []):
            answer = question.get("student_answer", "").replace("\n", " ")
            print(
                f"  第 {question.get('number')} 题 [{question.get('mark')}] 得 {question.get('score_awarded')}"
                f" 扣 {question.get('score_deducted')}  框 {question.get('box')}\n"
                f"      作答：{answer[:110]}\n"
                f"      题目：{question.get('stem', '')[:90]}"
                + (f"\n      评语：{question.get('comment')}" if question.get("comment") else "")
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part", choices=["pages", "marked"])
    parser.add_argument("tag")
    parser.add_argument("--overlay", action="store_true")
    args = parser.parse_args()
    if args.part == "pages":
        score_pages(args.tag, overlay=args.overlay)
    else:
        score_marked(args.tag)
    return 0


if __name__ == "__main__":
    sys.exit(main())
