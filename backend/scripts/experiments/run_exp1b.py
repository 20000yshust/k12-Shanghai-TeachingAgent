"""实验一（下）：整页手写解答的错步定位。

    uv run python -I scripts/experiments/run_exp1b.py [--only 01,02] [--force] [--tag 名字]

样本是 ScratchMath 里 30 张整页手写作答（初中数学，每份都含错），其中 22 份有人工核对过的标准答案。
每个样本照应用里的做法走三步：录入员读图 → 批改员对着图批 → 批改员对着读出的文字批。
用的就是应用自己的岗位说明和输出格式，测出来的是应用本身的水平。
这里只调用模型和落盘，评分看 score_exp1b.py。只打印结果，不打印密钥。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    SAMPLES_DIR,
    Store,
    image_part,
    make_provider,
    report_usage,
    run_all,
    tile_bytes,
    view_bytes,
)

from app.agents.roles import (  # noqa: E402
    grading_request,
    text_grading_request,
    thinking_for,
    work_reading_request,
)
from app.packs import load_subject_pack  # noqa: E402


def parts_for(path: Path, *, tiles: bool) -> list:
    """整页缩到最长边 1600（应用现在的做法），或者竖着很长的图切成几段。"""
    pieces = tile_bytes(path) if tiles else [view_bytes(path)]
    return [image_part(piece) for piece in pieces]


async def answer(provider, request) -> dict:
    """照 call_role 的做法发一次请求：按角色的温度和思考强度，按角色的格式校验。"""
    result = await provider.chat_structured(
        request.spec.schema,
        request.messages,
        temperature=request.spec.temperature,
        thinking=thinking_for(request.spec.name),
    )
    return result.model_dump()


def build_jobs(provider, items: list[dict], *, tiles: bool = False) -> list:
    pack = load_subject_pack("math")
    jobs = []
    for item in items:
        sample_id = Path(item["file"]).stem
        parts = parts_for(SAMPLES_DIR / "scratchmath" / item["file"], tiles=tiles)
        question, solution = item["question"], item["solution"]

        async def call(parts=parts, question=question, solution=solution) -> dict:
            reading = await answer(provider, work_reading_request(pack, images=parts))
            payload = {"read": reading, "pieces": len(parts)}
            payload["image"] = await answer(
                provider,
                grading_request(
                    pack, question=question, reference_solution=solution, images=parts
                ),
            )
            # 应用里确认过转写之后是按文字重批的：一行一条，不加序号。
            payload["text"] = await answer(
                provider,
                text_grading_request(
                    pack, question=question, reference_solution=solution,
                    steps_text="\n".join(reading["lines"]),
                ),
            )
            return payload

        jobs.append((sample_id, call))
    return jobs


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--only", default="", help="只跑这几份，逗号分隔，例如 01,02")
    parser.add_argument("--tag", default="v1", help="结果文件夹名后缀，区分不同跑法")
    parser.add_argument("--force", action="store_true", help="已有结果的也重跑")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--tiles", action="store_true", help="竖着很长的图切成几段再送")
    args = parser.parse_args()

    manifest = json.loads((SAMPLES_DIR / "scratchmath" / "manifest.json").read_text(encoding="utf-8"))
    items = manifest["items"]
    only = {name.strip() for name in args.only.split(",") if name.strip()}
    provider, recorder, key = make_provider()
    print(f"错步定位实验：{len(items)} 份，标签 {args.tag}，长图切段 {args.tiles}")
    store = Store(SAMPLES_DIR / "_results" / f"exp1b_{args.tag}")
    await run_all(
        build_jobs(provider, items, tiles=args.tiles),
        store,
        key=key,
        force=args.force,
        concurrency=args.concurrency,
        only=only or None,
    )
    report_usage(recorder)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
