# 作者: Niles Yang，商用必究
"""存取流程数据：挂在会话下的记录跟着会话的主人走，流水线的产出能留住。"""

from __future__ import annotations

import json

from app.agents.roles import summary_request
from app.db.models import Student
from app.harness.invoke import REWRITTEN, Change, DecisionEntry, invoke
from app.harness.store import (
    DbDecisionLog,
    add_item,
    add_turn,
    create_session,
    current_item,
    finish_step,
    get_session,
    items_of,
    list_decisions,
    list_turns,
    open_confirmation,
    pending_confirmation,
    resolve_confirmation,
    start_run,
    step_outputs,
)
from app.llm.scripted import ScriptedProvider
from app.packs import load_subject_pack

PACK = load_subject_pack("math")


def two_sessions(db) -> tuple:
    elder, younger = Student(name="老大", grade=8), Student(name="老二", grade=6)
    db.add_all([elder, younger])
    db.commit()
    return (
        create_session(db, student_id=elder.id, mode="coach"),
        create_session(db, student_id=younger.id, mode="coach"),
    )


def test_turns_are_numbered_in_order_and_follow_their_sessions_owner(container):
    with container.db.session() as db:
        elder, younger = two_sessions(db)
        add_turn(db, elder, speaker="student", kind="message", text="这题我不会")
        add_turn(db, younger, speaker="student", kind="message", text="老二的话")
        second = add_turn(db, elder, speaker="coach", kind="message", text="先看看已知条件")

        turns = list_turns(db, elder)
        assert [turn.seq for turn in turns] == [1, 2]
        assert [turn.text for turn in turns] == ["这题我不会", "先看看已知条件"]
        assert {turn.student_id for turn in turns} == {elder.student_id}
        assert second.session_id == elder.id


def test_items_are_appended_in_order_and_the_newest_is_the_current_one(container):
    with container.db.session() as db:
        elder, _ = two_sessions(db)
        first = add_item(db, elder, stem="第一题")
        second = add_item(db, elder, stem="第二题")
        assert (first.position, second.position) == (1, 2)
        assert second.student_id == elder.student_id
        assert current_item(db, elder).id == second.id
        assert [item.stem for item in items_of(db, elder)] == ["第一题", "第二题"]


def test_another_students_session_does_not_exist_for_you(container):
    with container.db.session() as db:
        elder, younger = two_sessions(db)
        assert get_session(db, younger.id, student_id=elder.student_id) is None
        assert get_session(db, younger.id) is not None


def test_a_confirmation_waits_until_somebody_resolves_it(container):
    with container.db.session() as db:
        elder, younger = two_sessions(db)
        card = open_confirmation(
            db, practice=elder, kind="work_read", payload={"lines": ["3×4=12"]}
        )
        assert card.student_id == elder.student_id and card.status == "pending"
        assert pending_confirmation(db, elder).id == card.id
        assert pending_confirmation(db, younger) is None

        resolve_confirmation(db, card, status="edited", resolution={"lines": ["3×4=14"]})
        assert pending_confirmation(db, elder) is None
        assert card.status == "edited" and card.resolved_at is not None


def test_finished_steps_keep_their_output_for_the_next_run(container):
    with container.db.session() as db:
        elder, _ = two_sessions(db)
        run = start_run(db, practice=elder, kind="grade", steps=["read", "grade", "apply"])
        assert step_outputs(db, run) == {}
        finish_step(db, run, "read", {"lines": ["x=1"]})
        assert step_outputs(db, run) == {"read": {"lines": ["x=1"]}}
        assert run.student_id == elder.student_id and run.status == "running"


async def test_the_db_decision_log_records_first_and_fills_in_after_the_guards(container):
    log = DbDecisionLog(container.db.session_factory)
    with container.db.session() as db:
        elder, younger = two_sessions(db)

    outcome = await invoke(
        ScriptedProvider(["{}"]),
        summary_request(PACK, transcript="做了两题"),
        student_id=younger.student_id,
        session_id=younger.id,
        log=log,
    )
    outcome.finalise(changes=[Change("judgement", "去掉一句评判")])

    with container.db.session() as db:
        row, total = list_decisions(db, student_id=younger.student_id)
        assert total == 1 and row[0].id == outcome.entry.id
        assert (row[0].role, row[0].status) == ("记忆管理员", REWRITTEN)
        assert row[0].changes == [{"rule": "judgement", "note": "去掉一句评判"}]
        # 记的是模型说的话，不是发给它的材料。
        assert "做了两题" not in row[0].proposal and json.loads(row[0].proposal) == {
            "what_practised": [],
            "errors": [],
            "effective_explanations": [],
            "student_mood": "",
            "next_suggestion": "",
            "memory_notes": [],
            "resolved_memory_ids": [],
        }
        assert row[0].final == row[0].proposal
        assert list_decisions(db, student_id=elder.student_id)[1] == 0


def test_a_decision_log_entry_needs_a_real_student(container):
    log = DbDecisionLog(container.db.session_factory)
    entry = DecisionEntry(student_id=999999, purpose="grading", role="批改员")
    try:
        log.record(entry)
    except Exception:
        pass
    else:
        raise AssertionError("指向不存在的学生也能写进决策日志，外键没有生效")
