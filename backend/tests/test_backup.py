# 作者: Niles Yang，商用必究
"""数据库自动备份：每天一次，升级前一次，能恢复。"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import backup
from app.db.base import Database
from app.db.migrations import LATEST_VERSION
from app.db.models import Student


def _database(tmp_path: Path, name: str = "data") -> Database:
    database = Database.sqlite(tmp_path / name / "tutor.db")
    return database


def _files(database: Database) -> list[str]:
    return sorted(item.name for item in backup.folder(Path(database.engine.url.database)).iterdir())


def test_initialising_makes_one_daily_backup_per_day(tmp_path):
    database = _database(tmp_path)
    assert database.initialise() == LATEST_VERSION
    files = _files(database)
    assert len(files) == 1 and files[0].endswith("-daily.db")
    assert backup.latest(Path(database.engine.url.database)) == files[0][len("tutor-") :][:8]
    # 同一天再初始化（比如关了应用又打开），不重复备份。
    assert database.initialise() == LATEST_VERSION
    assert _files(database) == files


def test_an_older_database_is_backed_up_before_it_is_upgraded(tmp_path):
    database = _database(tmp_path)
    with database.engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '3')"))
    assert database.initialise() == LATEST_VERSION
    names = _files(database)
    assert sum(name.endswith("-upgrade.db") for name in names) == 1
    assert sum(name.endswith("-daily.db") for name in names) == 1


def test_a_database_that_is_already_current_is_not_backed_up_as_an_upgrade(tmp_path):
    database = _database(tmp_path)
    database.initialise()
    database.engine.dispose()
    assert _database(tmp_path).initialise() == LATEST_VERSION
    assert not any(name.endswith("-upgrade.db") for name in _files(database))


def test_restore_brings_back_what_the_backup_had_and_keeps_the_current_copy(tmp_path):
    database = _database(tmp_path)
    database.initialise()
    with Session(database.engine) as session:
        session.add(Student(name="老大", grade=8))
        session.commit()
    path = Path(database.engine.url.database)
    snapshot = backup.backup(path, reason="upgrade")
    database.engine.dispose()  # 恢复要在应用关着的时候做

    with database.engine.begin() as connection:
        connection.execute(text("DROP TABLE mistakes"))
        connection.execute(text("DELETE FROM students"))
    database.engine.dispose()

    saved = backup.restore(snapshot, path)
    assert saved.is_file() and saved.name.endswith("-before-restore.db")
    fresh = _database(tmp_path)
    with fresh.engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM sqlite_master WHERE name='mistakes'")
            ).scalar()
            == 1
        )
        assert connection.execute(text("SELECT count(*) FROM students")).scalar() == 1


def test_old_backups_are_pruned_but_the_recent_ones_stay(tmp_path):
    database = tmp_path / "data" / "tutor.db"
    folder = backup.folder(database)
    folder.mkdir(parents=True)
    for day in range(1, 21):
        (folder / f"tutor-202601{day:02d}-090000-daily.db").write_bytes(b"x")
    (folder / "tutor-20260105-090000-upgrade.db").write_bytes(b"x")

    # 每日备份 20 份留 14 份，删 6 份；升级前的那份留着。
    assert backup.prune(database) == 6

    daily = [item.name for item in folder.iterdir() if item.name.endswith("-daily.db")]
    assert len(daily) == backup.KEEP["daily"]
    assert min(daily).startswith("tutor-20260107-")  # 7 到 20 号留着
    assert (folder / "tutor-20260105-090000-upgrade.db").is_file()
