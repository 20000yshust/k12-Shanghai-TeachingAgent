"""下载阶段 0 两个验证实验要用的公开样本。

    uv run python -I scripts/experiments/fetch_samples.py drawedu --samples ../../samples
    uv run --with pyarrow python -I scripts/experiments/fetch_samples.py hme100k --samples ../../samples
    uv run --with pyarrow python -I scripts/experiments/fetch_samples.py exam --samples ../../samples
    uv run --with pyarrow python -I scripts/experiments/fetch_samples.py scratchmath --samples ../../samples
    uv run python -I scripts/experiments/fetch_samples.py marked --samples ../../samples

样本都是别人公开发布的数据，只放在 samples/ 目录（不进版本库）。
挑选规则写死在这里，换一台机器重跑得到同一批样本。
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import html
import io
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from PIL import Image

csv.field_size_limit(10_000_000)

DRAWEDU_CSV = (
    "https://hf-mirror.com/datasets/allenai/DrawEduMath/resolve/main/Data/DrawEduMath_QA.csv"
)
# 多步计算类的题：有过程可看，错误能定位到某一步。
DRAWEDU_PROBLEMS = (
    "1222625", "1222537", "1501133", "1507612", "1524472", "1532572", "1532573",
    "1557730", "1557743", "1557745", "1557742", "1558469", "1558470", "1558471",
    "1558505", "1572866", "1425504", "1425516", "1066820", "1762263", "1582775",
    "1427209", "1287672", "1557986", "1295686",
)  # fmt: skip

HME100K_SHARD = "https://hf-mirror.com/datasets/SoyVitou/Latex-Math-HME100K/resolve/main/data-00000-of-00006.arrow"
HME100K_HEAD_BYTES = 40_000_000
HME100K_SEED = 20261211
HME100K_PER_STRATUM = 12

EXAM_PARQUET = (
    "https://hf-mirror.com/datasets/ccace/chinese-exam-question-regions/resolve/main/"
    "test-00000-of-00001.parquet"
)

# 中国初中生的手写草稿，带参考答案、标准解法和错因。错因说明有一部分是机器起草的，用之前要人工核。
SCRATCHMATH_PARQUET = "https://hf-mirror.com/datasets/songdj/ScratchMath/resolve/main/middle/data-00000-of-00001.parquet"
SCRATCHMATH_SEED = 20261211
SCRATCHMATH_QUOTA = {
    "计算错误": 9,
    "知识点错误": 5,
    "手写誊抄错误": 4,
    "注意力与细节错误": 4,
    "题目理解错误": 4,
    "答题技巧错误": 4,
}

# 图片搜索里找到的真实批改件，都在境内对象存储上。
MARKED_IMAGES = {
    "trig_practice.jpg": (
        "https://image-search-mcp-cn-beijing.oss-cn-beijing.aliyuncs.com/image-search-mcp/"
        "images-ppt/1feeddeabaf2.jpg"
    ),
    "primary_word_problems.jpg": (
        "https://image-search-mcp-cn-beijing.oss-cn-beijing.aliyuncs.com/image-search-mcp/"
        "images-ppt/10c0e1b7651d.jpg"
    ),
    "engineering_economics.jpg": (
        "https://image-search-mcp-cn-beijing.oss-cn-beijing.aliyuncs.com/image-search-mcp/"
        "images-ppt/6ee6463ec203.jpg"
    ),
}


def fetch(url: str, *, start: int = 0, end: int | None = None, attempts: int = 4) -> bytes:
    """带重试的下载。start/end 是字节区间，用来只取大文件的开头。"""
    headers = {"User-Agent": "tutor-agent-sample-fetch/0.1"}
    if end is not None:
        headers["Range"] = f"bytes={start}-{end}"
    for attempt in range(attempts):
        try:
            with urlopen(Request(url, headers=headers), timeout=120) as response:
                return response.read()
        except OSError as error:
            if attempt == attempts - 1:
                raise
            print(f"  重试 {attempt + 1}：{type(error).__name__} {error}"[:160])
            time.sleep(2 * (attempt + 1))
    raise AssertionError("unreachable")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_manifest(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def load_qa(cell: str) -> object | None:
    """老师问答列里是 JSON（有时外面还套了一层 Python 字符串）。"""
    cell = (cell or "").strip()
    try:
        value = json.loads(cell)
        if isinstance(value, str):
            value = json.loads(value) if value.startswith("[") else None
        return value
    except ValueError:
        return None


async def download_many(
    jobs: list[tuple[str, Path, str | None]], workers: int = 6
) -> dict[str, str]:
    """并发下载 (地址, 目标, 期望的 sha256)。返回 目标名 → 状态。"""
    import httpx

    status: dict[str, str] = {}
    sem = asyncio.Semaphore(workers)

    async with httpx.AsyncClient(follow_redirects=True, timeout=120) as client:

        async def one(url: str, target: Path, expected: str | None) -> None:
            name = target.name
            async with sem:
                if target.exists() and target.stat().st_size > 0:
                    data = target.read_bytes()
                else:
                    for attempt in range(4):
                        try:
                            response = await client.get(url)
                            response.raise_for_status()
                            data = response.content
                            break
                        except httpx.HTTPError as error:
                            if attempt == 3:
                                status[name] = f"下载失败：{type(error).__name__}"
                                return
                            await asyncio.sleep(2 * (attempt + 1))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
            if expected and sha256_of(data) != expected.lower():
                target.unlink()
                status[name] = "校验不符"
            else:
                status[name] = "ok"

        await asyncio.gather(*(one(*job) for job in jobs))
    return status


def cmd_drawedu(samples: Path) -> None:
    folder = samples / "drawedu"
    folder.mkdir(parents=True, exist_ok=True)
    csv_path = folder / "DrawEduMath_QA.csv"
    if not csv_path.exists():
        csv_path.write_bytes(fetch(DRAWEDU_CSV))
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = [row for row in csv.DictReader(handle) if row["Problem ID"] in DRAWEDU_PROBLEMS]

    jobs = []
    for row in rows:
        jobs.append(
            (
                row["Image URL"],
                folder / "images" / row["Problem ID"] / row["Image Name"],
                row["Image SHA256"],
            )
        )
    print(f"DrawEduMath：{len(set(r['Problem ID'] for r in rows))} 道题，{len(rows)} 张图")
    status = asyncio.run(download_many(jobs))

    kept = []
    for row in rows:
        if status.get(row["Image Name"]) == "ok":
            kept.append(
                {
                    "problem_id": row["Problem ID"],
                    "file": f"images/{row['Problem ID']}/{row['Image Name']}",
                    "caption": row["Image Caption"],
                    "qa_teacher": load_qa(row["QA Teacher"]),
                }
            )
    write_manifest(
        folder / "manifest.json", {"source": DRAWEDU_CSV, "license": "CC-BY-NC-4.0", "items": kept}
    )
    print("  状态：", dict(Counter(status.values())))
    print(f"  可用 {len(kept)} 张，清单 {folder / 'manifest.json'}")


def hme_stratum(text: str) -> str:
    geometry = (
        "\\angle", "\\triangle", "\\parallel", "\\perp", "\\sim", "\\odot", "\\circ",
        "\\because", "\\therefore", "\\cong", "\\square", "\\textcircled",
    )  # fmt: skip
    if any(token in text for token in geometry):
        return "几何符号"
    if "\\frac" in text or "\\sqrt" in text:
        return "分式根号"
    return "基础式子"


def cmd_hme100k(samples: Path) -> None:
    import pyarrow as pa

    folder = samples / "hme100k"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "head_shard0.arrow.part"
    if not part.exists():
        part.write_bytes(fetch(HME100K_SHARD, start=0, end=HME100K_HEAD_BYTES - 1))

    rows = []
    with pa.memory_map(str(part)) as source:
        reader = pa.ipc.open_stream(source)
        while True:
            try:
                batch = reader.read_next_batch()
            except OSError:  # 文件只下了一段，最后一个批次不完整，丢掉即可。
                break
            if batch is None:
                break
            rows.extend(batch.to_pylist())
    print(f"HME100K：读出 {len(rows)} 条，按类型各取 {HME100K_PER_STRATUM} 条候选")

    by_stratum: dict[str, list[dict]] = {}
    for row in rows:
        by_stratum.setdefault(hme_stratum(row["text"]), []).append(row)
    rng = random.Random(HME100K_SEED)
    picked = []
    for name in sorted(by_stratum):
        pool = by_stratum[name]
        for row in rng.sample(pool, min(HME100K_PER_STRATUM, len(pool))):
            picked.append((name, row))

    items = []
    for number, (stratum, row) in enumerate(picked, start=1):
        data = row["image"]["bytes"]
        name = f"{number:02d}.png"
        (folder / "images").mkdir(exist_ok=True)
        (folder / "images" / name).write_bytes(data)
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
        items.append(
            {
                "file": f"images/{name}",
                "dataset_id": row["id"],
                "stratum": stratum,
                "text": row["text"],
                "width": width,
                "height": height,
                "bytes": len(data),
            }
        )
    write_manifest(
        folder / "manifest.json",
        {
            "source": HME100K_SHARD,
            "seed": HME100K_SEED,
            "license": "Apache-2.0（镜像站标注）",
            "items": items,
        },
    )
    print("  各类候选：", dict(Counter(item["stratum"] for item in items)))
    print(f"  清单 {folder / 'manifest.json'}")


def cmd_scratchmath(samples: Path) -> None:
    import pyarrow.parquet as pq

    folder = samples / "scratchmath"
    parquet = folder / "middle.parquet"
    if not parquet.exists():
        parquet.write_bytes(fetch(SCRATCHMATH_PARQUET))
    rows = pq.read_table(parquet).to_pylist()
    categories = [
        "计算错误",
        "题目理解错误",
        "知识点错误",
        "答题技巧错误",
        "手写誊抄错误",
        "逻辑推理错误",
        "注意力与细节错误",
    ]
    by_category: dict[str, list[dict]] = {}
    for row in rows:
        by_category.setdefault(categories[row["error_category"]], []).append(row)

    rng = random.Random(SCRATCHMATH_SEED)
    picked = []
    for category, wanted in SCRATCHMATH_QUOTA.items():
        picked.extend((category, row) for row in rng.sample(by_category[category], wanted))
    print(f"ScratchMath：{len(rows)} 份里按错因分层抽 {len(picked)} 份")

    items = []
    for number, (category, row) in enumerate(picked, start=1):
        name = f"{number:02d}.png"
        data = row["student_scratchwork"]["bytes"]
        (folder / "images").mkdir(exist_ok=True)
        (folder / "images" / name).write_bytes(data)
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
        items.append(
            {
                "file": f"images/{name}",
                "question_id": row["question_id"],
                "question": html.unescape(row["question"]),
                "answer": html.unescape(row["answer"]),
                "solution": html.unescape(row["solution"]),
                "student_answer": html.unescape(row["student_answer"]),
                "error_category": category,
                "error_explanation": html.unescape(row["error_explanation"]),
                "width": width,
                "height": height,
            }
        )
    write_manifest(
        folder / "manifest.json",
        {
            "source": SCRATCHMATH_PARQUET,
            "seed": SCRATCHMATH_SEED,
            "license": "CC-BY-NC-SA-4.0",
            "items": items,
        },
    )
    print(f"  清单 {folder / 'manifest.json'}")


def cmd_exam(samples: Path) -> None:
    """导出测试集里全部数学卷页面，连同每道题的位置框。"""
    import pyarrow.parquet as pq

    folder = samples / "exam_papers"
    folder.mkdir(parents=True, exist_ok=True)
    parquet = folder / "test-00000-of-00001.parquet"
    if not parquet.exists():
        parquet.write_bytes(fetch(EXAM_PARQUET))
    rows = [
        row
        for row in pq.read_table(parquet).to_pylist()
        if row["subject"] == "math"  # fmt: skip
    ]
    rows.sort(key=lambda row: (row["source_id"], row["page_number"]))

    items = []
    (folder / "images").mkdir(exist_ok=True)
    for row in rows:
        name = f"{row['page_id']}{Path(row['image']['path']).suffix}"
        (folder / "images" / name).write_bytes(row["image"]["bytes"])
        items.append(
            {
                "file": f"images/{name}",
                "page_id": row["page_id"],
                "source_id": row["source_id"],
                "page_number": row["page_number"],
                "width": row["width"],
                "height": row["height"],
                "boxes": [
                    {
                        "xyxy": [round(v) for v in box],
                        "question_id": question_id,
                        "kind": kind,
                    }
                    for box, question_id, kind in zip(
                        row["bboxes"], row["question_ids"], row["kinds"], strict=True
                    )
                ],
            }
        )
        print(
            f"  {row['page_id']} 第{row['page_number']}页 {row['width']}x{row['height']} "
            f"{len(row['bboxes'])} 个框：{row['question_ids']}"
        )
    write_manifest(
        folder / "manifest.json",
        {
            "source": EXAM_PARQUET,
            "license": "CC-BY-4.0（仅标注）",
            "note": "题目框是 AI 标注加交叉复核，没有逐个人工核对",
            "items": items,
        },
    )
    print(f"共 {len(items)} 页数学卷，清单 {folder / 'manifest.json'}")


def cmd_marked(samples: Path) -> None:
    folder = samples / "graded_papers" / "web"
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in MARKED_IMAGES.items():
        target = folder / name
        if not target.exists():
            target.write_bytes(fetch(url))
        with Image.open(target) as picture:
            print(
                f"  {name}: {picture.format} {picture.size} {target.stat().st_size} 字节  {urlparse(url).netloc}"
            )
    write_manifest(
        samples / "graded_papers" / "web_manifest.json",
        {
            "note": "图片搜索找到的真实批改件，仅用于一次性验证，许可不明，不进版本库",
            "items": MARKED_IMAGES,
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=["drawedu", "hme100k", "scratchmath", "exam", "marked"])
    parser.add_argument("--samples", type=Path, required=True, help="样本目录，比如 ../../samples")
    args = parser.parse_args()
    commands = {
        "drawedu": cmd_drawedu,
        "hme100k": cmd_hme100k,
        "scratchmath": cmd_scratchmath,
        "exam": cmd_exam,
        "marked": cmd_marked,
    }
    commands[args.command](args.samples.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
