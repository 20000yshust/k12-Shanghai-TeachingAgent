# 作者: Niles Yang，商用必究
"""两个孩子共用一个应用，数据隔离是硬要求。这里守住三条：

1. 学生私有表必须继承 StudentScopedMixin，student_id 非空且指向 students。
2. 任何带 student_id 的表，要么是私有表，要么在下面的白名单里并写明原因。
3. 按学生编号查询时，查不到另一个学生的记录。
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.db.base import Base
from app.db.models import (
    LlmCallLog,
    Mistake,
    Paper,
    PracticeSession,
    Student,
    StudentScopedMixin,
    Worksheet,
)
from app.llm.mock import MockProvider
from app.llm.usage import DbCallRecorder, LoggingProvider, call_context

# 可以带 student_id 但不属于学生私有数据的表。新增时要写明原因。
NOT_PRIVATE_WITH_STUDENT_ID = {
    "llm_call_logs": "调用记录属于系统，student_id 只用来统计每个学生的用量",
}


def _models() -> list[type]:
    return [mapper.class_ for mapper in Base.registry.mappers]


def _student_id_column(model: type):
    return model.__table__.columns.get("student_id")


def test_private_models_have_a_required_student_id_pointing_at_students():
    for model in _models():
        if not issubclass(model, StudentScopedMixin):
            continue
        column = _student_id_column(model)
        assert column is not None and not column.nullable, (
            f"{model.__name__} 的 student_id 必须非空"
        )
        assert {fk.target_fullname for fk in column.foreign_keys} == {"students.id"}


def test_tables_with_student_id_are_private_or_explicitly_exempt():
    for model in _models():
        if _student_id_column(model) is None or issubclass(model, StudentScopedMixin):
            continue
        table = model.__tablename__
        assert table in NOT_PRIVATE_WITH_STUDENT_ID, (
            f"{table} 带了 student_id 但没有继承 StudentScopedMixin。"
            "如果是学生私有数据，请继承它；如果不是，请加进白名单并写明原因。"
        )


def test_exempt_table_is_the_only_one_allowed_to_omit_the_student():
    # 系统级的调用没有学生，所以调用记录的 student_id 允许为空。
    assert _student_id_column(LlmCallLog).nullable


def test_queries_scoped_to_one_student_never_return_another(container):
    recorder = DbCallRecorder(container.db.session_factory)
    provider = LoggingProvider(MockProvider(), recorder)
    with container.db.session() as session:
        elder, younger = Student(name="老大", grade=8), Student(name="老二", grade=6)
        session.add_all([elder, younger])
        session.commit()
        elder_id, younger_id = elder.id, younger.id

    async def run() -> None:
        with call_context(purpose="grading", role="批改员", student_id=elder_id):
            await provider.chat([{"role": "user", "content": "老大的题"}])
        with call_context(purpose="grading", role="批改员", student_id=younger_id):
            await provider.chat([{"role": "user", "content": "老二的题"}])

    asyncio.run(run())

    with container.db.session() as session:
        rows = session.scalars(select(LlmCallLog).where(LlmCallLog.student_id == elder_id)).all()
        total = len(session.scalars(select(LlmCallLog)).all())
    assert total == 2
    assert [row.student_id for row in rows] == [elder_id]


def test_a_row_cannot_point_at_a_student_that_does_not_exist(container):
    with container.db.session() as session:
        session.add(LlmCallLog(purpose="grading", student_id=999999, provider="mock", model="m"))
        try:
            session.commit()
        except Exception:
            session.rollback()
        else:
            raise AssertionError("指向不存在的学生也能写进去，外键没有生效")


def test_every_mapped_annotation_is_a_real_column():
    """`x: Mapped[str] = "默认值"` 不会生成列，值只留在内存里，读回来就丢了。

    这里守住：凡是声明成数据字段的，都必须真的在表里。
    """
    missing = []
    for model in _models():
        columns = model.__table__.columns
        for klass in model.__mro__:
            for name, annotation in getattr(klass, "__annotations__", {}).items():
                if str(annotation).startswith("Mapped[") and name not in columns:
                    missing.append(f"{model.__name__}.{name}")
    assert not missing, f"这些字段声明成了数据字段，却没有对应的列：{missing}"


def _sample_rows(student_id: int, session_id: int) -> dict[str, dict]:
    """每张学生私有表的一行样例。新增私有表时必须在这里补一行。"""
    return {
        "sessions": dict(student_id=student_id),
        "session_items": dict(student_id=student_id, session_id=session_id, stem="解方程"),
        "session_turns": dict(student_id=student_id, session_id=session_id, text="你好"),
        "artifacts": dict(student_id=student_id, session_id=session_id, kind="work_photo"),
        "memory_items": dict(student_id=student_id, text="喜欢足球"),
        "student_kp_states": dict(student_id=student_id, kp_id="M6-01"),
        "decision_logs": dict(student_id=student_id, purpose="grading", role="批改员"),
        "confirmations": dict(student_id=student_id, session_id=session_id, kind="work_read"),
        "pipeline_runs": dict(student_id=student_id, kind="grade"),
        "papers": dict(student_id=student_id, title="期中考试"),
        "paper_items": dict(student_id=student_id, stem="解方程", student_answer="x=1"),
        "mistakes": dict(student_id=student_id, stem="解方程"),
        "reviews": dict(student_id=student_id, due_day="2026-12-13"),
        "daily_plans": dict(student_id=student_id, day="2026-12-12"),
        "weekly_plans": dict(student_id=student_id, week_start="2026-12-07"),
        "reports": dict(student_id=student_id, kind="weekly"),
        "diagnoses": dict(student_id=student_id),
        "tier_changes": dict(student_id=student_id, kp_id="M6-0101", from_tier=3, to_tier=4),
        "consolidations": dict(student_id=student_id, week_start="2026-12-07"),
        "study_progress": dict(student_id=student_id, subject="math", grade=8),
        "grade_moves": dict(student_id=student_id, from_grade=7, to_grade=8),
        "explore_topics": dict(student_id=student_id, question="为什么零不能当除数"),
        "recommendations": dict(student_id=student_id, week_start="2026-12-07"),
        "worksheets": dict(student_id=student_id),
        "worksheet_items": dict(student_id=student_id, worksheet_id=0, kp_id="M6-0101"),
        "mock_exams": dict(student_id=student_id, worksheet_id=0),
    }


def test_every_private_table_keeps_the_two_students_rows_apart(container):
    with container.db.session() as db:
        elder, younger = Student(name="老大", grade=8), Student(name="老二", grade=6)
        db.add_all([elder, younger])
        db.commit()
        sessions: dict[int, PracticeSession] = {}
        for child in (elder, younger):
            sessions[child.id] = PracticeSession(student_id=child.id)
            db.add(sessions[child.id])
        db.commit()

        # 卷面上的题要挂在卷子上，复习要挂在错题上，练习卷上的题挂在练习卷上：这两个孩子各先建一份。
        papers: dict[int, Paper] = {}
        mistakes: dict[int, Mistake] = {}
        sheets: dict[int, Worksheet] = {}
        for child in (elder, younger):
            papers[child.id] = Paper(student_id=child.id)
            mistakes[child.id] = Mistake(student_id=child.id, stem="解方程")
            sheets[child.id] = Worksheet(student_id=child.id, title="薄弱点练习卷")
            db.add_all([papers[child.id], mistakes[child.id], sheets[child.id]])
        db.commit()

        private = [model for model in _models() if issubclass(model, StudentScopedMixin)]
        for model in private:
            table = model.__tablename__
            assert table in _sample_rows(0, 0), (
                f"{table} 是学生私有表，请在 _sample_rows 里补一行样例"
            )
            for child in (elder, younger):
                if table in ("sessions", "papers", "mistakes", "worksheets"):
                    continue  # 这三样上面已经各建了一个
                fields = _sample_rows(child.id, sessions[child.id].id)[table]
                if table == "paper_items":
                    fields["paper_id"] = papers[child.id].id
                if table == "worksheet_items":
                    fields["worksheet_id"] = sheets[child.id].id
                if table == "mock_exams":
                    fields["worksheet_id"] = sheets[child.id].id
                if table == "reviews":
                    fields["mistake_id"] = mistakes[child.id].id
                db.add(model(**fields))
        db.commit()

        for model in private:
            for child in (elder, younger):
                rows = db.scalars(select(model).where(model.student_id == child.id)).all()
                assert [row.student_id for row in rows] == [child.id], model.__name__
        assert len(private) == 26
