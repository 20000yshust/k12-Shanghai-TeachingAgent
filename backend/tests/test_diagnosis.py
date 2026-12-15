# 作者: Niles Yang，商用必究
"""补漏诊断：学过、可还没练过的知识点，每个做一道题。交一次就定，不给提示；报告由代码写。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app import dates
from app.agents.schemas import GradingResult
from app.db.models import (
    Diagnosis,
    ItemStatus,
    Mistake,
    PracticeSession,
    Report,
    SessionItem,
    Student,
    StudentKpState,
    WeeklyPlan,
    WeeklyPlanStatus,
)
from app.harness import pipelines, planning, progress, reports
from app.harness.sessions import EngineError
from app.harness.store import add_item, items_of
from app.packs import load_subject_pack
from tests import test_planning as base
from tests.test_api_practice import SUMMARY
from tests.test_engine import CORRECT, DRAFT, Rig, js, text_of
from tests.test_planning import A1, A2, B1, EARLIER, EARLIER2, ended, practice

# 夹具从 test_planning 借来：那一套知识点和一个七年级的孩子。
house, app = base.house, base.app

GAPS = [B1, A2, A1, EARLIER2, EARLIER]  # 这一轮要测的五个知识点，按代码排的次序
VERIFY = js({"verdict": "pass", "final_answer": "x=2"})


def graded(score: float, correct: bool, steps: list[bool]) -> SimpleNamespace:
    return SimpleNamespace(
        status=ItemStatus.GRADED,
        kp_ids=["M1"],
        tier=3,
        grading={
            "score": score,
            "result": {
                "final_correct": correct,
                # 写出来的步骤都对时没有出错的那一步；有错的就是第 1 步。
                "first_error_step": None if all(steps) else 1,
                "error_type": "other",
                "steps": [
                    {"index": number, "student_text": f"第{number}步", "is_correct": step}
                    for number, step in enumerate(steps, 1)
                ],
            },
        },
    )


def test_each_question_is_judged_by_what_the_child_did_alone():
    skipped = SimpleNamespace(status=ItemStatus.SKIPPED, kp_ids=["M1"], tier=3, grading=None)
    void = SimpleNamespace(status=ItemStatus.VOID, kp_ids=["M1"], tier=3, grading=None)
    items = [
        graded(1.0, True, [True]),  # 独立做对
        graded(0.0, False, [True, False]),  # 有一步是对的
        graded(0.0, False, [False]),  # 一步都没对
        skipped,  # 没交
        void,  # 出坏了的不算
    ]
    assert [row["status"] for row in reports.judged(items)] == [
        "mastered",
        "shaky",
        "missing",
        "missing",
    ]


async def test_each_topic_gets_one_question_and_the_engine_moves_on_after_one_answer(
    container, house
):
    # 诊断里教练不出声：第一题出题、验题；交了以后批改；后面四题各出题、验题；最后收尾写小结。
    rig = Rig(container, [DRAFT, VERIFY, CORRECT] + [DRAFT, VERIFY] * 4 + [SUMMARY])
    session_id = await rig.engine.start(student_id=house, diagnose=True)
    view = rig.engine.view(session_id)
    assert (view["session"]["mode"], view["session"]["title"]) == ("diagnose", "补漏诊断")
    assert view["session"]["diagnosis"] == {"index": 1, "left": 4}
    assert (view["item"]["kp_ids"], view["item"]["tier"]) == ([B1], 3)
    assert any("下面 5 个知识点各做一道题" in turn["text"] for turn in view["turns"])
    # 诊断里不给提示、不给看解答，跟教练说话也不回：测的才是孩子自己会不会。
    for ask in (
        lambda: rig.engine.hint(session_id, 1),
        lambda: rig.engine.view_solution(session_id),
        lambda: rig.engine.say(session_id, "第一步该怎么做"),
    ):
        with pytest.raises(EngineError, match="诊断的时候不给提示"):
            await ask()

    await rig.engine.submit(session_id, text="我的解答")
    view = rig.engine.view(session_id)
    # 交过一次就换下一个知识点，教练一次都没开口。
    assert "教练" not in rig.roles()
    assert view["session"]["diagnosis"] == {"index": 2, "left": 3}
    assert view["item"]["kp_ids"] == [A2]
    # 换知识点时系统说一声，对话记录里看得出上一道到此为止。
    assert any("下一个知识点：一元一次方程的应用" in turn["text"] for turn in view["turns"])
    with container.db.session() as db:
        first = db.get(SessionItem, view["item"]["id"] - 1)
        assert (first.status, first.attempts, first.solved) == (ItemStatus.GRADED, 1, True)

    for _ in range(4):
        await rig.engine.next_question(session_id)
    view = rig.engine.view(session_id)
    assert (view["session"]["status"], view["session"]["end_reason"]) == ("ended", "diagnosis_done")
    assert view["session"]["summary"]["stats"]["diagnosis"] == {
        "mastered": 1,
        "shaky": 0,
        "missing": 4,
    }
    with container.db.session() as db:
        report = db.scalar(select(Report).where(Report.kind == "gap"))
        assert report is not None and view["session"]["summary"]["report"] == report.id
        assert report.numbers == {"items": 5, "mastered": 1, "shaky": 0, "missing": 4}
        assert report.narrative == (
            "这次补漏诊断测了 5 个学过、可还没练过的知识点，每个做一道题（第 3 档）："
            "稳 1 个，不稳 0 个，不会 4 个。先补：一元一次方程的应用、一元一次方程、分数的意义。"
        )
        assert [(row["kp_id"], row["status"], row["focus"]) for row in report.conclusions] == [
            (B1, "mastered", False),
            (A2, "missing", True),
            (A1, "missing", True),
            (EARLIER2, "missing", True),
            (EARLIER, "missing", False),
        ]
        assert report.conclusions[1]["evidence"][0]["label"] == "补漏诊断第 2 题"
        found = db.scalar(select(Diagnosis).where(Diagnosis.session_id == session_id))
        assert (found.kind, found.focus) == ("gap", [A2, A1, EARLIER2])
        # 记忆管理员写小结时被告知：空着交是诊断的规矩，不是态度问题。
        assert "不会就空着交是这里的规矩" in text_of(rig.seen[-1][-1])
        # 做过的那一题记进了学生模型；诊断的题不进错题本；这次记在了今天的计划上。
        states = db.scalars(select(StudentKpState).where(StudentKpState.student_id == house)).all()
        assert [(row.kp_id, row.attempts) for row in states] == [(B1, 1)]
        assert db.scalar(select(func.count()).select_from(Mistake)) == 0
        assert db.get(PracticeSession, session_id).plan_id is not None


async def test_handing_in_blank_means_i_cannot_do_it(container, house):
    # 第一题空着交：不批改、不问模型，记一笔就换下一个知识点。剩下的照旧跳过，最后收尾。
    rig = Rig(container, [DRAFT, VERIFY] * 5 + [SUMMARY])
    session_id = await rig.engine.start(student_id=house, diagnose=True)
    calls = len(rig.seen)
    await rig.engine.submit(session_id, text="   ")
    # 空交这一次没有读图、批改：多出来的两次调用是下一题的出题、验题。
    assert len(rig.seen) == calls + 2
    view = rig.engine.view(session_id)
    assert any(turn["text"] == "（这题空着交了）" for turn in view["turns"])
    assert view["session"]["diagnosis"] == {"index": 2, "left": 3}
    assert view["item"]["kp_ids"] == [A2]

    for _ in range(4):
        await rig.engine.next_question(session_id)
    with container.db.session() as db:
        first = items_of(db, db.get(PracticeSession, session_id))[0]
        assert (first.status, first.attempts) == (ItemStatus.SKIPPED, 0)
        report = db.scalar(select(Report).where(Report.kind == "gap"))
        assert report.numbers == {"items": 5, "mastered": 0, "shaky": 0, "missing": 5}


def test_an_answer_that_stops_halfway_is_not_recorded_as_a_wrong_step(container, house):
    with container.db.session() as db:
        session = ended(db, house, mode="diagnose")
        item = add_item(db, session, source="coach", kp_ids=[B1], tier=3)
        item.status = ItemStatus.GRADED
        item.grading = graded(0.0, False, [True, True]).grading  # 写了两步，都对，没有做完
        db.commit()
        pack = load_subject_pack("math")
        transcript = pipelines._transcript(db, session, pack)
        line = pipelines.result_line(GradingResult(**item.grading["result"]), pack)
    # 给孩子看的话和给记忆管理员的记录都不说“第几步出错”，也不记错因。
    assert line == "写出来的步骤都对，还没有做完。接着往下做。"
    assert "没有做完" in transcript["text"] and "步出错" not in transcript["text"]
    assert transcript["errors"] == []


async def test_the_next_topic_is_prepared_while_the_child_works_on_this_one(container, house):
    # 后台备题开着：孩子做第一个知识点的时候，第二个的题已经在出了，换过去是现成的。
    # 不备的话，每个知识点都是头一回见，换一个就要干等上一分钟。
    rig = Rig(container, [DRAFT, VERIFY, DRAFT, VERIFY, CORRECT, DRAFT, VERIFY], stock=True)
    session_id = await rig.engine.start(student_id=house, diagnose=True)
    await rig.engine.stock_wait(session_id)
    assert rig.roles() == ["出题员", "验题员", "出题员", "验题员"]

    await rig.engine.submit(session_id, text="我的解答")
    await rig.engine.stock_wait(session_id)
    # 交完只多了一次批改：第二个知识点的题是备好的，后台已经在备第三个了。
    assert rig.roles() == [
        "出题员",
        "验题员",
        "出题员",
        "验题员",
        "批改员",
        "出题员",
        "验题员",
    ]
    view = rig.engine.view(session_id)
    assert (view["item"]["kp_ids"], view["item"]["status"]) == ([A2], "ready")


def test_a_diagnosis_planned_for_today_ticks_that_item_off(container, house):
    today = dates.today()
    with container.db.session() as db:
        db.add(
            WeeklyPlan(
                student_id=house,
                week_start=dates.week_start(today).isoformat(),
                draft={
                    "sessions": [
                        {
                            "day": today.isoformat(),
                            "kind": "diagnose",
                            "kp_id": "",
                            "kp_ids": GAPS,
                            "minutes": 12,
                        }
                    ]
                },
                status=WeeklyPlanStatus.CONFIRMED,
            )
        )
        db.commit()
        student = db.get(Student, house)
        plan = planning.ensure_day(db, student)
        settled = planning.settle_session(db, ended(db, house, mode="diagnose"))
    assert settled.id == plan.id
    ticked = settled.entries[0]
    assert (ticked["kind"], ticked["title"], ticked["done"]) == ("diagnose", "补漏诊断", True)


async def test_without_any_gap_no_diagnosis_can_start(container, house):
    rig = Rig(container, [])
    with container.db.session() as db:
        for kp_id in GAPS:
            practice(db, house, kp_id, [1.0])
    with pytest.raises(EngineError, match="没有要补漏诊断"):
        await rig.engine.start(student_id=house, diagnose=True)
    with container.db.session() as db:
        assert db.scalars(select(PracticeSession)).all() == []
    assert rig.seen == []


def test_a_diagnosis_is_started_over_http_and_hints_are_refused(app):
    child = app.child("陈舟", grade=6)
    with app.container.db.session_factory() as db:
        student = db.get(Student, child["id"])
        first = progress.chapters(db, student)[0]["key"]
        progress.set_progress(db, student, states={first: "taught"})
    app.script(DRAFT, VERIFY)
    response = app.client.post("/api/sessions", json={"student_id": child["id"], "diagnose": True})
    assert response.status_code == 202, response.text
    session_id = response.json()["session"]["id"]
    assert response.json()["session"]["diagnosis"]["left"] == 4
    refused = app.client.post(
        f"/api/sessions/{session_id}/actions", json={"action": "hint", "level": 1}
    )
    assert refused.status_code == 409 and "诊断的时候不给提示" in refused.json()["detail"]
    # 没说过学校讲到哪了：不知道哪些是漏的，开不了。
    fresh = app.child("陈溪")
    refused = app.client.post("/api/sessions", json={"student_id": fresh["id"], "diagnose": True})
    assert refused.status_code == 409 and "没有要补漏诊断" in refused.json()["detail"]
