# 作者: Niles Yang，商用必究
"""数据库结构升级：已有数据不能丢，升级只做一次。"""

from __future__ import annotations

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.db.migrations import LATEST_VERSION, apply, current_version
from app.db.models import LlmCallLog

_V1_STAMP = "INSERT INTO app_meta (key, value) VALUES ('schema_version', '1')"

_V1_CALL_LOG = """
CREATE TABLE llm_call_logs (
    id INTEGER PRIMARY KEY,
    ts DATETIME,
    purpose VARCHAR,
    role VARCHAR,
    student_id INTEGER,
    provider VARCHAR,
    model VARCHAR,
    input_tokens INTEGER,
    output_tokens INTEGER,
    latency_ms INTEGER,
    success BOOLEAN,
    error VARCHAR,
    detail JSON
)
"""


def _fresh_engine(tmp_path, name: str):
    return create_engine(f"sqlite:///{tmp_path / name}")


def test_a_fresh_database_is_built_at_the_latest_version(tmp_path):
    engine = _fresh_engine(tmp_path, "new.db")
    assert apply(engine) == LATEST_VERSION == 19
    columns = {column["name"] for column in inspect(engine).get_columns("llm_call_logs")}
    assert "reasoning_tokens" in columns
    assert current_version(engine) == LATEST_VERSION == 19
    assert "key_idea" in {c["name"] for c in inspect(engine).get_columns("questions")}
    assert "key_idea" in {c["name"] for c in inspect(engine).get_columns("session_items")}


def test_a_version_1_database_is_upgraded_and_keeps_its_rows(tmp_path):
    engine = _fresh_engine(tmp_path, "old.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text(_V1_CALL_LOG))
        connection.execute(text(_V1_STAMP))
        connection.execute(
            text(
                "INSERT INTO llm_call_logs "
                "(ts, purpose, provider, model, input_tokens, output_tokens)"
                " VALUES ('2026-01-01 00:00:00', 'grading', 'mock', 'm', 10, 5)"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    columns = {column["name"] for column in inspect(engine).get_columns("llm_call_logs")}
    assert "reasoning_tokens" in columns
    with Session(engine) as session:
        row = session.get(LlmCallLog, 1)
        assert row is not None
        assert (row.purpose, row.input_tokens, row.reasoning_tokens) == ("grading", 10, 0)
        # 升级时顺带把当时缺的表补上。
        assert "students" in inspect(engine).get_table_names()


def test_running_the_upgrade_again_changes_nothing(tmp_path):
    engine = _fresh_engine(tmp_path, "old.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text(_V1_CALL_LOG))
        connection.execute(text(_V1_STAMP))
    assert apply(engine) == LATEST_VERSION == 19
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不能重复 ALTER
    columns = [column["name"] for column in inspect(engine).get_columns("llm_call_logs")]
    assert columns.count("reasoning_tokens") == 1


def test_a_version_2_database_that_already_has_the_tables_gets_the_new_column(tmp_path):
    """v2 的时候题目表可能已经被建出来过，只是没有"关键思路"这一列。"""
    engine = _fresh_engine(tmp_path, "v2.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '2')"))
        connection.execute(text("CREATE TABLE questions (id INTEGER PRIMARY KEY, stem VARCHAR)"))
        connection.execute(text("INSERT INTO questions (stem) VALUES ('解方程')"))
        connection.execute(
            text("CREATE TABLE session_items (id INTEGER PRIMARY KEY, stem VARCHAR)")
        )

    assert apply(engine) == LATEST_VERSION == 19
    columns = {column["name"] for column in inspect(engine).get_columns("questions")}
    assert "key_idea" in columns
    with Session(engine) as session:
        row = session.execute(text("SELECT stem, key_idea FROM questions")).one()
    assert tuple(row) == ("解方程", "")
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    names = [column["name"] for column in inspect(engine).get_columns("session_items")]
    assert names.count("key_idea") == 1


def test_a_version_3_database_gets_the_new_columns_and_keeps_its_rows(tmp_path):
    """v4、v5 给已有的表加了列（试卷、复习、计划、探索用的）。旧库升级后行还在，新列有默认值。"""
    engine = _fresh_engine(tmp_path, "v3.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '3')"))
        connection.execute(
            text("CREATE TABLE students (id INTEGER PRIMARY KEY, name VARCHAR, grade INTEGER)")
        )
        connection.execute(text("INSERT INTO students (name, grade) VALUES ('老大', 8)"))
        connection.execute(text("CREATE TABLE questions (id INTEGER PRIMARY KEY, stem VARCHAR)"))
        connection.execute(text("INSERT INTO questions (stem) VALUES ('解方程')"))
        for table in ("sessions", "session_items", "confirmations", "pipeline_runs"):
            connection.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    added = {
        "students": {"share_questions"},
        "questions": {"origin", "tags"},
        "sessions": {"paper_id", "plan_id", "title"},
        "session_items": {"paper_item_id", "review_id", "mistake_id"},
        "confirmations": {"paper_id"},
        "pipeline_runs": {"paper_id"},
    }
    for table, columns in added.items():
        assert columns <= {column["name"] for column in inspector.get_columns(table)}, table
    # 这一轮新加的表也建出来了
    assert {"papers", "paper_items", "mistakes", "reviews", "daily_plans"} <= set(
        inspector.get_table_names()
    )
    with Session(engine) as session:
        assert session.execute(text("SELECT share_questions FROM students")).scalar() == 1
        assert session.execute(text("SELECT stem, origin, tags FROM questions")).one() == (
            "解方程",
            "",
            "[]",
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    names = [column["name"] for column in inspect(engine).get_columns("sessions")]
    assert names.count("paper_id") == 1


def test_a_version_4_database_gets_the_chapter_states_column_and_keeps_its_row(tmp_path):
    """v5 给“讲到哪了”加了逐章的状态。v4 的库里这张表已经建过。"""
    engine = _fresh_engine(tmp_path, "v4.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '4')"))
        connection.execute(
            text(
                "CREATE TABLE study_progress (id INTEGER PRIMARY KEY, student_id INTEGER, "
                "subject VARCHAR, grade INTEGER, upto_kp_id VARCHAR, note VARCHAR)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO study_progress (student_id, subject, grade, upto_kp_id, note) "
                "VALUES (1, 'math', 11, 'M11-0203', '')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    names = [column["name"] for column in inspect(engine).get_columns("study_progress")]
    assert names.count("chapter_states") == 1
    with Session(engine) as session:
        assert session.execute(
            text("SELECT student_id, upto_kp_id, chapter_states FROM study_progress")
        ).one() == (1, "M11-0203", "{}")
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("study_progress")].count(
        "chapter_states"
    ) == 1


def test_a_version_5_database_gets_the_turn_item_column_and_keeps_its_rows(tmp_path):
    """v6 给对话记录加了“说的是哪道题”。v5 的库里这张表已经建过，升级后旧对话还在。"""
    engine = _fresh_engine(tmp_path, "v5.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '5')"))
        connection.execute(
            text("CREATE TABLE session_turns (id INTEGER PRIMARY KEY, seq INTEGER, text VARCHAR)")
        )
        connection.execute(text("INSERT INTO session_turns (seq, text) VALUES (1, '你好')"))

    assert apply(engine) == LATEST_VERSION == 19

    names = [column["name"] for column in inspect(engine).get_columns("session_turns")]
    assert names.count("item_id") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT seq, text, item_id FROM session_turns")).one() == (
            1,
            "你好",
            None,
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("session_turns")].count("item_id") == 1


def test_a_version_6_database_gets_the_question_owner_column_and_keeps_its_rows(tmp_path):
    """v7 给题库加了“是为哪个孩子录的、出的”。v6 的库里已有的题算公共的，升级后还在。"""
    engine = _fresh_engine(tmp_path, "v6.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '6')"))
        connection.execute(
            text("CREATE TABLE questions (id INTEGER PRIMARY KEY, stem VARCHAR, status VARCHAR)")
        )
        connection.execute(text("INSERT INTO questions (stem, status) VALUES ('1+1=', 'active')"))

    assert apply(engine) == LATEST_VERSION == 19

    names = [column["name"] for column in inspect(engine).get_columns("questions")]
    assert names.count("owner_id") == 1
    with Session(engine) as session:
        # 以前就有的题没有主人，也就是公共的。
        assert session.execute(text("SELECT stem, owner_id FROM questions")).one() == (
            "1+1=",
            None,
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("questions")].count("owner_id") == 1


def test_a_version_7_database_gets_the_extension_text_and_topic_picks(tmp_path):
    """v8：拓展库里的材料多了正文和备注，探索过的话题多了推荐的材料。以前的行都还在。"""
    engine = _fresh_engine(tmp_path, "v7.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '7')"))
        connection.execute(
            text("CREATE TABLE extension_items (id INTEGER PRIMARY KEY, title VARCHAR)")
        )
        connection.execute(
            text("CREATE TABLE explore_topics (id INTEGER PRIMARY KEY, question VARCHAR)")
        )
        connection.execute(text("INSERT INTO extension_items (title) VALUES ('圆周率的历史')"))
        connection.execute(
            text("INSERT INTO explore_topics (question) VALUES ('为什么圆周率是无限不循环的')")
        )

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    assert [c["name"] for c in inspector.get_columns("extension_items")].count("text") == 1
    assert [c["name"] for c in inspector.get_columns("explore_topics")].count("picks") == 1
    with Session(engine) as session:
        # 以前就有的那一行还在，新列是空的。
        assert session.execute(text("SELECT title, text, note FROM extension_items")).one() == (
            "圆周率的历史",
            "",
            "",
        )
        assert session.execute(text("SELECT question, picks FROM explore_topics")).one() == (
            "为什么圆周率是无限不循环的",
            "[]",
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("explore_topics")].count("picks") == 1


def test_a_version_8_database_gets_the_subject_of_each_extension_item(tmp_path):
    """v9：拓展库里的一条多了“是哪一科的”。以前的行都还在，算数学的。"""
    engine = _fresh_engine(tmp_path, "v8.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '8')"))
        connection.execute(
            text(
                "CREATE TABLE extension_items ("
                "id INTEGER PRIMARY KEY, title VARCHAR, text VARCHAR, note VARCHAR)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO extension_items (title, text, note) "
                "VALUES ('圆周率的历史', '正文', '')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    assert [c["name"] for c in inspector.get_columns("extension_items")].count("subject") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT title, subject FROM extension_items")).one() == (
            "圆周率的历史",
            "math",
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("extension_items")].count("subject") == 1


def test_a_version_9_database_gets_the_session_kp_ids_column_and_keeps_its_rows(tmp_path):
    """v10：一次练习可以围着几个知识点转（组合题）。v9 的库里以前的练习都还在，这一列是空的。"""
    engine = _fresh_engine(tmp_path, "v9.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '9')"))
        connection.execute(
            text("CREATE TABLE sessions (id INTEGER PRIMARY KEY, focus_kp_id VARCHAR)")
        )
        connection.execute(text("INSERT INTO sessions (focus_kp_id) VALUES ('M8-0102')"))

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    assert [c["name"] for c in inspector.get_columns("sessions")].count("kp_ids") == 1
    with Session(engine) as session:
        # 以前那次练习还是围着单独一个知识点，新列是空的。
        assert session.execute(text("SELECT focus_kp_id, kp_ids FROM sessions")).one() == (
            "M8-0102",
            "[]",
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspector.get_columns("sessions")].count("kp_ids") == 1


def test_a_version_10_database_gets_every_ceiling_raised_except_the_ones_a_parent_set(tmp_path):
    """v11：上限不卡人，没改过的知识点都开到第 6 档；家长亲手调过的照旧。"""
    engine = _fresh_engine(tmp_path, "v10.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '10')"))
        connection.execute(
            text(
                "CREATE TABLE kp_grade_requirements (kp_id VARCHAR, grade INTEGER, "
                "tier_cap INTEGER, "
                "edited_at DATETIME, PRIMARY KEY (kp_id, grade))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO kp_grade_requirements (kp_id, grade, tier_cap, edited_at) VALUES "
                "('M6-0101', 6, 4, NULL), ('M6-0201', 6, 6, NULL), ('编的-1', 6, 3, '2026-01-01')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    with Session(engine) as session:
        rows = session.execute(
            text("SELECT kp_id, tier_cap FROM kp_grade_requirements ORDER BY kp_id")
        ).all()
    assert rows == [("M6-0101", 6), ("M6-0201", 6), ("编的-1", 3)]
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会出错


def test_a_version_12_database_gets_the_subject_of_each_memory_and_keeps_its_rows(tmp_path):
    """v13：教练的记忆多了“是哪一科的”。以前记下的都还在，算不分科。"""
    engine = _fresh_engine(tmp_path, "v12.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '12')"))
        connection.execute(
            text(
                "CREATE TABLE memory_items ("
                "id INTEGER PRIMARY KEY, student_id INTEGER, kind VARCHAR, text VARCHAR,"
                " kp_ids JSON, error_type VARCHAR, source_session_id INTEGER, hidden_at DATETIME,"
                " created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO memory_items (student_id, kind, text, kp_ids, error_type) "
                "VALUES (1, 'observation', '喜欢足球', '[]', '')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    assert [c["name"] for c in inspector.get_columns("memory_items")].count("subject") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT text, subject FROM memory_items")).one() == (
            "喜欢足球",
            "",
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("memory_items")].count("subject") == 1


def test_a_version_15_database_gets_the_active_time_columns_and_keeps_its_sessions(tmp_path):
    """v16：练习多了两栏有效作答时长。以前的练习照旧在，“练了多久”那一栏不变。"""
    engine = _fresh_engine(tmp_path, "v15.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '15')"))
        connection.execute(
            text(
                "CREATE TABLE sessions (id INTEGER PRIMARY KEY, subject VARCHAR, status VARCHAR,"
                " elapsed_seconds INTEGER, created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO sessions (id, subject, status, elapsed_seconds, created_at)"
                " VALUES (1, 'math', 'ended', 1800, '2026-12-01 10:00:00')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    names = [c["name"] for c in inspector.get_columns("sessions")]
    assert names.count("active_seconds") == 1 and names.count("active_since") == 1
    with Session(engine) as session:
        found = session.execute(
            text("SELECT elapsed_seconds, active_seconds, active_since FROM sessions")
        ).one()
    assert found == (1800, 0, None)
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列


def test_a_version_16_database_gets_the_memory_life_columns_and_keeps_its_notes(tmp_path):
    """v17：记忆多了四栏（见过几回、有效期、被哪一条取代、收起来的原因）。以前的记忆照旧在，
    都算长期有效、见过一回。"""
    engine = _fresh_engine(tmp_path, "v16.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '16')"))
        connection.execute(
            text(
                "CREATE TABLE memory_items (id INTEGER PRIMARY KEY, student_id INTEGER,"
                " kind VARCHAR, text VARCHAR, kp_ids JSON, subject VARCHAR,"
                " source_session_id INTEGER,"
                " hidden_at DATETIME, created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO memory_items (id, student_id, kind, text, kp_ids, subject, created_at)"
                " VALUES (1, 1, 'observation', '移项时容易忘变号', '[]', 'math',"
                " '2026-12-01 10:00:00')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    names = [c["name"] for c in inspect(engine).get_columns("memory_items")]
    for column in ("evidence_count", "expires_at", "superseded_by", "hidden_why"):
        assert names.count(column) == 1
    with Session(engine) as session:
        found = session.execute(
            text(
                "SELECT text, evidence_count, expires_at, superseded_by, hidden_why"
                " FROM memory_items"
            )
        ).one()
    assert found == ("移项时容易忘变号", 1, None, None, "")
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列


def test_a_version_14_database_gets_the_predict_columns_and_keeps_its_exams(tmp_path):
    """v15：模拟考试多了“是不是押题卷”“每一道的押题依据”两栏。以前的考试都照旧在。"""
    engine = _fresh_engine(tmp_path, "v14.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '14')"))
        connection.execute(
            text(
                "CREATE TABLE mock_exams (id INTEGER PRIMARY KEY, worksheet_id INTEGER,"
                " student_id INTEGER, subject VARCHAR, style VARCHAR, minutes INTEGER,"
                " total_score FLOAT, stretch BOOLEAN, plan JSON,"
                " created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO mock_exams (worksheet_id, student_id, subject, style, plan)"
                " VALUES (1, 1, 'math', '中考', :plan)"
            ).bindparams(plan='[["choice", 4, 1, ""]]')
        )

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    names = [c["name"] for c in inspector.get_columns("mock_exams")]
    assert names.count("predict") == 1 and names.count("reasons") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT predict, reasons FROM mock_exams")).one() == (0, None)
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列


def test_a_version_13_database_gets_the_figures_column_and_keeps_its_questions(tmp_path):
    """v14：题目多了“配图”一栏。以前的题都还在，没有配图。"""
    engine = _fresh_engine(tmp_path, "v13.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '13')"))
        connection.execute(
            text(
                "CREATE TABLE questions (id INTEGER PRIMARY KEY, subject VARCHAR,"
                " source VARCHAR,"
                " origin VARCHAR, tags JSON, owner_id INTEGER, kp_ids JSON, grade INTEGER,"
                " difficulty_tier INTEGER, question_type VARCHAR, stem VARCHAR,"
                " solution_steps JSON,"
                " final_answer VARCHAR, key_idea VARCHAR, verification JSON, status VARCHAR,"
                " retired_reason VARCHAR, times_used INTEGER, last_used_at DATETIME,"
                " created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO questions (subject, stem, final_answer, status) "
                "VALUES ('math', '解方程 $x+1=2$', '$x=1$', 'active')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    assert [c["name"] for c in inspector.get_columns("questions")].count("figures") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT stem, figures FROM questions")).one() == (
            "解方程 $x+1=2$",
            None,
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspect(engine).get_columns("questions")].count("figures") == 1


def test_a_version_17_database_gets_the_figures_column_and_keeps_its_items(tmp_path):
    """v18：解题辅导的题也配图，画法存在题目卡上。以前的题目卡照旧在，都没有图。"""
    engine = _fresh_engine(tmp_path, "v17.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '17')"))
        connection.execute(
            text(
                "CREATE TABLE session_items (id INTEGER PRIMARY KEY, session_id INTEGER,"
                " source VARCHAR, stem VARCHAR, status VARCHAR,"
                " created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO session_items (id, session_id, source, stem, status, created_at)"
                " VALUES (1, 1, 'photo', '如图，AB=3', 'ready', '2026-12-14 10:00:00')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    names = [c["name"] for c in inspect(engine).get_columns("session_items")]
    assert names.count("figures") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT stem, figures FROM session_items")).one() == (
            "如图，AB=3",
            None,
        )
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列


def test_a_version_18_database_gets_the_new_columns_and_keeps_its_rows(tmp_path):
    """v19：主攻学科、热身题、思想方法、复习路线、回填卷子的来源和用时、谁定的周计划。"""
    engine = _fresh_engine(tmp_path, "v18.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '18')"))
        connection.execute(text("CREATE TABLE worksheets (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE students (id INTEGER PRIMARY KEY, name VARCHAR)"))
        connection.execute(
            text(
                "CREATE TABLE session_items (id INTEGER PRIMARY KEY, session_id INTEGER,"
                " source VARCHAR, stem VARCHAR, status VARCHAR,"
                " created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE questions (id INTEGER PRIMARY KEY, stem VARCHAR,"
                " status VARCHAR, created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE mistakes (id INTEGER PRIMARY KEY, student_id INTEGER,"
                " stem VARCHAR, created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE papers (id INTEGER PRIMARY KEY, student_id INTEGER, title VARCHAR,"
                " created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE weekly_plans (id INTEGER PRIMARY KEY, student_id INTEGER,"
                " week_start VARCHAR, created_at DATETIME, updated_at DATETIME)"
            )
        )
        connection.execute(text("INSERT INTO students (id, name) VALUES (1, '小舟')"))
        connection.execute(
            text(
                "INSERT INTO mistakes (id, student_id, stem, created_at, updated_at)"
                " VALUES (1, 1, '解方程', '2026-12-14 10:00:00', '2026-12-14 10:00:00')"
            )
        )

    assert apply(engine) == LATEST_VERSION == 19

    def columns(table: str) -> list[str]:
        return [c["name"] for c in inspect(engine).get_columns(table)]

    assert columns("students").count("subject_weights") == 1
    assert columns("session_items").count("role") == 1
    assert columns("questions").count("methods") == 1
    assert columns("mistakes").count("lane") == 1
    assert "worksheet_id" in columns("papers") and "minutes_taken" in columns("papers")
    assert columns("weekly_plans").count("confirmed_by") == 1
    with Session(engine) as session:
        assert session.execute(text("SELECT stem, lane FROM mistakes")).one() == (
            "解方程",
            "",
        )  # 以前的错题照旧在，复习路线是空的
        assert session.execute(text("SELECT subject_weights FROM students")).one() == ("{}",)
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
