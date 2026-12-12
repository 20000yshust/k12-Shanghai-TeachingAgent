from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import AppMeta

SCHEMA_VERSION_KEY = "schema_version"


def _v2_add_reasoning_tokens(engine: Engine) -> None:
    """v2：调用记录多了一列"思考 token"。"""
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE llm_call_logs ADD COLUMN reasoning_tokens INTEGER NOT NULL DEFAULT 0")
        )


def _v3_add_key_idea(engine: Engine) -> None:
    """v3：题目多了一列"关键思路"，教练出提示、学生看解答时用。

    这两张表在 v2 的时候可能已经被建出来过（先有表、后有这一列），所以缺了才补。
    """
    inspector = inspect(engine)
    for table in ("questions", "session_items"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        if "key_idea" in columns:
            continue
        with engine.begin() as connection:
            connection.execute(
                text(f"ALTER TABLE {table} ADD COLUMN key_idea VARCHAR NOT NULL DEFAULT ''")
            )


# v4：试卷、复习、计划、探索这一轮，给已有的表加的列。新表由 create_all 建，不用写在这里。
_V4_COLUMNS = (
    ("students", "share_questions", "BOOLEAN NOT NULL DEFAULT 1"),
    ("questions", "origin", "VARCHAR NOT NULL DEFAULT ''"),
    ("questions", "tags", "JSON NOT NULL DEFAULT '[]'"),
    ("sessions", "paper_id", "INTEGER REFERENCES papers(id)"),
    ("sessions", "plan_id", "INTEGER REFERENCES daily_plans(id)"),
    ("sessions", "title", "VARCHAR NOT NULL DEFAULT ''"),
    ("session_items", "paper_item_id", "INTEGER REFERENCES paper_items(id)"),
    ("session_items", "review_id", "INTEGER REFERENCES reviews(id)"),
    ("session_items", "mistake_id", "INTEGER REFERENCES mistakes(id)"),
    ("confirmations", "paper_id", "INTEGER REFERENCES papers(id)"),
    ("pipeline_runs", "paper_id", "INTEGER REFERENCES papers(id)"),
)


def _v4_add_flow_columns(engine: Engine) -> None:
    """v4：已有的表加列。缺了才补，重复跑不会加两遍。"""
    inspector = inspect(engine)
    for table, column, definition in _V4_COLUMNS:
        if column in {item["name"] for item in inspector.get_columns(table)}:
            continue
        with engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def _v5_add_chapter_states(engine: Engine) -> None:
    """v5：“讲到哪了”改成逐章标学没学过。v4 的库里这张表已经有了，缺了这一列才补。"""
    inspector = inspect(engine)
    columns = {item["name"] for item in inspector.get_columns("study_progress")}
    if "chapter_states" in columns:
        return
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE study_progress ADD COLUMN chapter_states JSON NOT NULL DEFAULT '{}'")
        )


def _v6_add_turn_item(engine: Engine) -> None:
    """v6：对话记录多了一列“说的是哪道题”。讲评试卷时，讲评页按题把对话分开。"""
    inspector = inspect(engine)
    if "item_id" in {item["name"] for item in inspector.get_columns("session_turns")}:
        return
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE session_turns ADD COLUMN item_id INTEGER REFERENCES session_items(id)"
            )
        )


def _v7_add_question_owner(engine: Engine) -> None:
    """v7：题库里的题多了一列“是为哪个孩子录的、出的”。以前已有的题算公共的，谁都能用。"""
    inspector = inspect(engine)
    if "owner_id" in {item["name"] for item in inspector.get_columns("questions")}:
        return
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE questions ADD COLUMN owner_id INTEGER REFERENCES students(id)")
        )


def _v8_extension_and_picks(engine: Engine) -> None:
    """v8：拓展库里的一条多了正文和备注；探索过的话题多了推荐员挑的材料。缺了才补。"""
    inspector = inspect(engine)
    for table, column, definition in (
        ("extension_items", "text", "TEXT NOT NULL DEFAULT ''"),
        ("extension_items", "note", "VARCHAR NOT NULL DEFAULT ''"),
        ("explore_topics", "picks", "JSON NOT NULL DEFAULT '[]'"),
    ):
        if column in {item["name"] for item in inspector.get_columns(table)}:
            continue
        with engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def _v9_add_extension_subject(engine: Engine) -> None:
    """v9：拓展库里的一条多了“是哪一科的”。写摘要、挂知识点时只看这一科的知识点。缺了才补。"""
    inspector = inspect(engine)
    if "subject" in {item["name"] for item in inspector.get_columns("extension_items")}:
        return
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE extension_items ADD COLUMN subject VARCHAR NOT NULL DEFAULT 'math'")
        )


def _v10_add_session_kps(engine: Engine) -> None:
    """v10：一次练习可以围着几个知识点转（组合题）。以前的练习都围着单个知识点，这里补上空的。缺了才补。"""
    inspector = inspect(engine)
    if "kp_ids" in {item["name"] for item in inspector.get_columns("sessions")}:
        return
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE sessions ADD COLUMN kp_ids JSON NOT NULL DEFAULT '[]'")
        )


def _v11_raise_ceilings(engine: Engine) -> None:
    """v11：每个知识点在每一年都能练到第 6 档。以前预备班到初三大多只开到第 4 档，孩子练不到压轴。

    只动没人改过的：家长在知识地图里亲手调过“最高练到第几档”的，照他调的来。
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE kp_grade_requirements SET tier_cap = 6 "
                "WHERE edited_at IS NULL AND tier_cap < 6"
            )
        )


# 新装的数据库直接建到最新结构；已有的数据库先补上新表，再按版本逐级升级。
# 新增表不用写在这里；改已有的表时加一项，像 v2 这样写 ALTER 语句。
# v12：练习卷记下针对了哪些知识点、勾了哪些题型，每道题记下题型。缺了才补。
_V12_COLUMNS = (
    ("worksheets", "kp_ids", "JSON NOT NULL DEFAULT '[]'"),
    ("worksheets", "qtypes", "JSON NOT NULL DEFAULT '{}'"),
    ("worksheet_items", "qtype", "VARCHAR NOT NULL DEFAULT ''"),
)


def _v12_add_sheet_columns(engine: Engine) -> None:
    """v12：练习卷多记三列。以前开的卷子照旧能看、能接着出，题型算没勾的。"""
    inspector = inspect(engine)
    for table, column, definition in _V12_COLUMNS:
        if column in {item["name"] for item in inspector.get_columns(table)}:
            continue
        with engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


UPGRADES: dict[int, Callable[[Engine], None]] = {
    2: _v2_add_reasoning_tokens,
    3: _v3_add_key_idea,
    4: _v4_add_flow_columns,
    5: _v5_add_chapter_states,
    6: _v6_add_turn_item,
    7: _v7_add_question_owner,
    8: _v8_extension_and_picks,
    9: _v9_add_extension_subject,
    10: _v10_add_session_kps,
    11: _v11_raise_ceilings,
    12: _v12_add_sheet_columns,
}

LATEST_VERSION = 12


def _read_version(engine: Engine) -> int:
    with Session(engine) as session:
        row = session.get(AppMeta, SCHEMA_VERSION_KEY)
        return int(row.value) if row is not None else 0


def current_version(engine: Engine) -> int:
    return _read_version(engine)


def _write_version(engine: Engine, version: int) -> None:
    with Session(engine) as session:
        row = session.get(AppMeta, SCHEMA_VERSION_KEY)
        if row is None:
            session.add(AppMeta(key=SCHEMA_VERSION_KEY, value=str(version)))
        else:
            row.value = str(version)
        session.commit()


def apply(engine: Engine) -> int:
    from app.db import models  # noqa: F401  把所有表注册进来

    AppMeta.__table__.create(engine, checkfirst=True)
    current = _read_version(engine)
    if current == 0:
        Base.metadata.create_all(engine)
        _write_version(engine, LATEST_VERSION)
        return LATEST_VERSION

    Base.metadata.create_all(engine)
    for version in sorted(UPGRADES):
        if version > current:
            UPGRADES[version](engine)
            _write_version(engine, version)
    return LATEST_VERSION
