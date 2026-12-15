# 作者: Niles Yang，商用必究
"""数据库自动备份。

每天启动时备份一次；升级数据库结构之前也先备份一次，升级出了错还能退回去。
用 SQLite 自己的备份接口拷：数据库开着 WAL、别的连接正在读写，拷出来的也是完整一致的一份。

备份放在数据库旁边的 backups/ 里：tutor-日期-时间-原因.db。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

PREFIX = "tutor-"
FOLDER = "backups"
# 每种原因各留最近几份。
KEEP = {"daily": 14, "upgrade": 6, "before-restore": 3}


def folder(database: Path) -> Path:
    return Path(database).parent / FOLDER


def _grouped(target_dir: Path, reason: str) -> list[Path]:
    """某一类的备份，新的在前。"""
    suffix = f"-{reason}.db"
    return sorted(
        (
            item
            for item in target_dir.iterdir()
            if item.name.startswith(PREFIX) and item.name.endswith(suffix)
        ),
        key=lambda item: item.name,
        reverse=True,
    )


def prune(database: Path) -> int:
    """每一类只留最近的那几份。返回删了几份。"""
    target_dir = folder(database)
    removed = 0
    for reason, keep in KEEP.items():
        for item in _grouped(target_dir, reason)[keep:]:
            item.unlink()
            removed += 1
    return removed


def backup(database: Path, *, reason: str = "daily") -> Path | None:
    """拷一份当前数据库。reason 是 daily 时，同一天只备一次。数据库文件还不存在就没什么可备的。"""
    database = Path(database)
    if not database.is_file():
        return None
    target_dir = folder(database)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if reason == "daily" and any(
        item.name.startswith(f"{PREFIX}{stamp[:8]}-") for item in _grouped(target_dir, "daily")
    ):
        return None
    target = target_dir / f"{PREFIX}{stamp}-{reason}.db"
    copy_into(database, target)
    prune(database)
    return target


def copy_into(source_path: Path, target: Path) -> None:
    """用 SQLite 的备份接口把 source_path 完整拷到 target。"""
    source = sqlite3.connect(source_path)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()


def latest(database: Path) -> str:
    """最近一次每日备份是哪天（YYYYMMDD）。没有备份返回空字符串。"""
    target_dir = folder(database)
    if not target_dir.is_dir():
        return ""
    daily = _grouped(target_dir, "daily")
    return daily[0].name[len(PREFIX) : len(PREFIX) + 8] if daily else ""


def restore(backup_file: Path, database: Path) -> Path:
    """把一份备份恢复成当前数据库。恢复之前，当前的那份先另存，不会丢。

    应用要关着再做：还有连接开着的时候换掉数据库，那些连接会读出错。
    """
    backup_file, database = Path(backup_file), Path(database)
    if database.is_file():
        saved = folder(database) / (
            f"{PREFIX}{datetime.now().strftime('%Y%m%d-%H%M%S')}-before-restore.db"
        )
        saved.parent.mkdir(parents=True, exist_ok=True)
        copy_into(database, saved)
        prune(database)
    else:
        database.parent.mkdir(parents=True, exist_ok=True)
        saved = database
    copy_into(backup_file, database)
    return saved
