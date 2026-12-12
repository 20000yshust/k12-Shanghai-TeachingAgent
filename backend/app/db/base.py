from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    @classmethod
    def sqlite(cls, path: Path) -> Database:
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _set_pragmas(dbapi_conn, _record) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

        return cls(engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self.session_factory() as session:
            yield session

    def initialise(self) -> int:
        """建表或升级结构，返回当前的数据库结构版本。

        已有的数据库要升级时先备份一份；建完或升完，再做当天的备份（一天只做一次）。
        """
        from app.db import backup
        from app.db.migrations import LATEST_VERSION, apply, current_version

        database = self.engine.url.database
        if database and inspect(self.engine).has_table("app_meta"):
            if current_version(self.engine) != LATEST_VERSION:
                backup.backup(database, reason="upgrade")
        version = apply(self.engine)
        if database:
            backup.backup(database, reason="daily")
        return version
