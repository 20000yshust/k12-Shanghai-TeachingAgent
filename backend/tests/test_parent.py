"""家长总览：两个孩子各自练了多久、有什么在等着家长。都从记录里数出来，不调模型。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app import dates
from app.db.models import (
    Confirmation,
    Paper,
    PaperStatus,
    Report,
    Student,
)
from app.harness import parent, planning, store, weekly
from app.llm.usage import utcnow
from tests import test_api_practice as api_tests
from tests import test_paper_review as review_tests
from tests import test_planning as planning_tests
from tests.test_engine import DRAFT, HELLO, VERIFY
from tests.test_reviews import B1

house = planning_tests.house
ended = planning_tests.ended
app = api_tests.app


def test_each_child_gets_their_own_column(container, house):
    planning_tests.diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        planning.ensure_day(db, student)
        planning.settle_session(db, ended(db, house, kp_id=B1, minutes=12))
        db.add_all(
            [
                Student(name="陈溪", grade=6, selected_subjects=["math"]),
                Student(name="毕业了的", grade=12, archived_at=utcnow()),
                Report(
                    student_id=house,
                    kind="weekly",
                    title="上周周报",
                    period_start="2026-11-30",
                    period_end="2026-12-06",
                ),
            ]
        )
        db.commit()
        younger_id = db.scalars(select(Student).where(Student.name == "陈溪")).one().id
        younger_limit = planning.daily_limit(db.get(Student, younger_id))
    planning_tests.due(container, house, 1, recorded=dates.today() - timedelta(days=2))

    with container.db.session() as db:
        view = parent.overview(db)

    assert view["day"] == dates.today().isoformat()
    assert [child["name"] for child in view["children"]] == ["陈舟", "陈溪"]  # 收起的不列
    elder, younger = view["children"]
    assert (elder["grade_label"], elder["avatar"], elder["coach_name"]) == (
        "七年级（初一）",
        "🦊",
        "教练",
    )
    assert elder["today"] == {
        "planned": True,
        "done": 1,
        "total": 2,
        "status_word": "还没做完",
        "used": 12 * 60,
        "left": 18 * 60,
        "limit": 30 * 60,
    }
    assert elder["week"] == {
        "minutes": 12,
        "sessions": 1,
        "days": 1,
        "planned": 2,
        "done": 1,
    }
    assert elder["week_plan"] is None  # 这一周还没排过周计划
    assert elder["week_report"] == {
        "id": elder["week_report"]["id"],
        "title": "上周周报",
        "period_start": "2026-11-30",
        "period_end": "2026-12-06",
    }
    assert (elder["mistakes"]["open"], elder["mistakes"]["due"]) == (1, 1)
    assert elder["setup"] == {"done": 2, "next": "录一份做过的卷子", "next_subject": "math"}
    assert elder["todo"] == [] and elder["to_review"] == []
    assert elder["session"] is None and elder["last_practised"] is not None
    assert elder["share_questions"] is True

    # 什么都没做过的那个：今天没排计划，也没用过；一天的额度是按学段的默认值。
    assert younger["today"] == {
        "planned": False,
        "done": 0,
        "total": 0,
        "status_word": "",
        "used": 0,
        "left": younger_limit,
        "limit": younger_limit,
    }
    assert younger["week"] is None and younger["week_plan"] is None
    assert younger["week_report"] is None and younger["last_practised"] is None
    assert younger["todo"] == [] and younger["session"] is None
    assert younger["setup"] == {
        "done": 1,
        "next": "学校讲到哪了",
        "next_subject": "math",
    }
    assert (elder["subjects"], younger["subjects"]) == (["数学"], ["数学"])
    assert younger["questions"] == {"shared": 0, "private": 0}


def test_what_is_waiting_for_the_parent_is_listed_with_where_to_go(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        paper = Paper(student_id=house, title="期中卷", status=PaperStatus.CONFIRMING)
        # 入库了、但卷面上的题都讲完的卷子，不再提。
        db.add_all([paper, Paper(student_id=house, title="月考卷", status=PaperStatus.READY)])
        db.flush()
        unit = review_tests.stored_paper(db, house, [("1", "wrong", [B1], 5)], title="单元卷")
        running = store.create_session(db, student_id=house, mode="coach", focus_kp_id=B1)
        db.add_all(
            [
                # 卷子自己的确认卡：和“等你核对”是同一件事，不列两遍。
                Confirmation(
                    student_id=house, paper_id=paper.id, kind="paper_read", status="pending"
                ),
                Confirmation(
                    student_id=house,
                    session_id=running.id,
                    kind="grading",
                    status="pending",
                ),
                Confirmation(student_id=house, kind="grading", status="accepted"),  # 处理过的不再提
            ]
        )
        db.commit()
        week = planning.ensure_week(db, student, dates.week_start(dates.today()))

        todo = parent.overview(db)["children"][0]["todo"]
        assert [(item["kind"], item["to"]) for item in todo] == [
            ("paper", f"/papers/{paper.id}"),
            ("confirmation", f"/practice/{running.id}"),
            ("week", "/week"),
        ]
        # 卷子带着是哪一科的。
        assert (todo[0]["text"], todo[0]["subject_name"]) == (
            "《期中卷》读好了，等你对着卷面核对",
            "数学",
        )
        assert todo[1]["text"] == "有一道题要人判断对错"
        assert parent.overview(db)["children"][0]["to_review"] == [
            {"paper_id": unit, "title": "单元卷", "subject_name": "数学", "left": 1}
        ]

        weekly.confirm(db, week)
    with container.db.session() as db:
        child = parent.overview(db)["children"][0]
    assert [item["kind"] for item in child["todo"]] == ["paper", "confirmation"]
    assert child["week_plan"]["status_word"] == "家长定了"
    assert child["session"]["kind_word"] == "练习"


def test_the_parent_page_gets_it_from_the_api(app):
    elder = app.child("陈舟")
    younger = app.child("陈溪")
    app.script(DRAFT, VERIFY, HELLO)
    session_id = app.start(elder["id"])["session"]["id"]

    page = app.client.get("/api/parent").json()
    assert page["day"] == dates.today().isoformat()
    assert [(child["id"], child["name"]) for child in page["children"]] == [
        (elder["id"], "陈舟"),
        (younger["id"], "陈溪"),
    ]
    assert page["children"][0]["session"] == {
        "id": session_id,
        "mode": "coach",
        "kind_word": "练习",
    }
    assert page["children"][0]["questions"] == {"shared": 1, "private": 0}
    assert page["children"][0]["todo"] == [] and page["children"][0]["setup"] is not None
    assert page["children"][1]["session"] is None
    assert app.client.get("/api/parent", params={"day": "2026-01-01"}).json()["day"] == "2026-01-01"
    assert app.client.get("/api/parent", params={"day": "元旦"}).status_code == 422
