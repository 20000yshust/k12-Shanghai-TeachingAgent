# 作者: Niles Yang，商用必究
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


# 同时最多开这么多条连接（常驻的加临时借的）。出一张卷子几十道一起出，
# 每一道在等模型回话的时候都占着一条（见 harness/worksheets.py 的 PARALLEL）：
# 要给它们留够，再给页面的请求留一截。
# SQLAlchemy 默认是 5 加 10：多出来的那一道在事件循环上干等连接（默认等 30 秒），整个应用跟着卡住，
# 实测 25 道的模拟卷每 30 秒才动一下。tests/test_mocks.py 盯着这两个数和 PARALLEL 的关系。
POOL_SIZE = 40
POOL_OVERFLOW = 20


class Database:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    @classmethod
    def sqlite(cls, path: Path) -> Database:
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False},
            pool_size=POOL_SIZE,
            max_overflow=POOL_OVERFLOW,
        )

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
