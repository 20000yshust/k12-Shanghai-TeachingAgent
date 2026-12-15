# 作者: Niles Yang，商用必究
"""读真题库：应用自带的卷子，加上家长后来放进数据目录 exams 文件夹里的。

自带的在 app/exams/data/<中考|高考>/ 下面；家长放的在 <数据目录>/exams/ 下面，升级应用不会冲掉。
同一年、同一科、同一份（春考、秋考算两份），家长放的顶替自带的。
文件改了下次读就是新的（按文件的修改时间认）；读不出来的文件跳过，不影响别的，在 problems 里说出来。
"""

from __future__ import annotations

import logging
from pathlib import Path

import yaml
from pydantic import ValidationError

from app.exams.schema import Paper
from app.files import files_in

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / "data"
# 家长放的卷子在哪。应用启动的时候按数据目录设置（Container）。
_user_dir: Path | None = None
_cache: dict[str, tuple[tuple[int, int], Paper | str]] = {}


def configure(data_dir: Path | None) -> None:
    global _user_dir
    _user_dir = Path(data_dir) / "exams" if data_dir is not None else None
    _cache.clear()


def user_dir() -> Path | None:
    return _user_dir


def dump_dir() -> Path:
    """新收的卷子往哪放：家长的那一栏。"""
    return _user_dir if _user_dir is not None else DATA_DIR


def _why(error: Exception) -> str:
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        return "、".join(str(one) for one in first["loc"]) + "：" + first["msg"]
    return str(error)[:120]


def _load(path: Path) -> Paper | str:
    try:
        stat = path.stat()
    except OSError as error:
        return _why(error)
    stamp = (stat.st_mtime_ns, stat.st_size)
    hit = _cache.get(str(path))
    if hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        paper: Paper | str = Paper.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as error:
        paper = f"{path.name} 读不出来（{_why(error)}）"
        log.warning("真题库里的文件读不出来：%s", paper)
    _cache[str(path)] = (stamp, paper)
    return paper


def files() -> list[tuple[Path, bool]]:
    """所有卷子的文件路径，和它是不是家长放的。"""
    found = [
        (path, False) for path in files_in(DATA_DIR, "*/*.yaml") if path.parent.name != "notes"
    ]
    if _user_dir is not None:
        found += [(path, True) for path in sorted(_user_dir.glob("*.yaml"))]
    return found


def papers(subject: str = "", stage: str = "") -> list[Paper]:
    """题库里的卷子，新的在前。"""
    mine: dict[str, Paper] = {}
    for path, _ in files():
        paper = _load(path)
        if isinstance(paper, str) or paper.subject != subject or paper.stage != stage:
            continue
        mine[paper.key] = paper  # 同一年的同一份，后读到的（家长放的）顶替前面的
    return sorted(mine.values(), key=lambda paper: paper.key, reverse=True)


def problems() -> list[str]:
    return [paper for path, _ in files() if isinstance(paper := _load(path), str)]


def latest(subject: str, stage: str, *, complete: bool = True) -> Paper | None:
    """这一科这个学段题库里最新的卷子。只要全的（卷面结构照它排的时候）。"""
    return next((paper for paper in papers(subject, stage) if paper.complete or not complete), None)


def catalogue() -> list[dict]:
    """题库里有哪些科、哪些年：页面照这个列。"""
    rows: dict[tuple[str, str], list[Paper]] = {}
    for path, _ in files():
        paper = _load(path)
        if isinstance(paper, str):
            continue
        rows.setdefault((paper.stage, paper.subject), []).append(paper)
    return [
        {
            "stage": stage,
            "subject": subject,
            "papers": [
                {
                    "year": paper.year,
                    "season": paper.season,
                    "title": paper.title,
                    "kind": paper.kind,
                    "complete": paper.complete,
                    "count": len(paper.questions),
                    "total": paper.total,
                    "minutes": paper.minutes,
                    "quality": paper.quality,
                }
                for paper in sorted(found, key=lambda paper: paper.key, reverse=True)
            ],
        }
        for (stage, subject), found in sorted(rows.items())
    ]


def find(subject: str, stage: str, year: int, season: str = "") -> Paper | None:
    return next(
        (
            paper
            for paper in papers(subject, stage)
            if paper.year == year and paper.season == season
        ),
        None,
    )
