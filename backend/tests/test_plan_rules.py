# 作者: Niles Yang，商用必究
"""主攻学科多排、盲测进周计划、寒暑假一天两项、学生自己定周计划。
排法全由代码按记录定。模型按剧本来。"""

from __future__ import annotations

from datetime import date

import pytest

from app import dates
from app.db.models import (
    KnowledgePoint,
    Student,
    StudentKpState,
    WeeklyPlanStatus,
)
from app.harness import planning, weekly
from app.llm.usage import utcnow
from tests.test_api_practice import App
from tests.test_engine import DRAFT, HELLO, SUMMARY, VERIFY, Rig
from tests.test_planning import diagnosed
from tests.test_planning import house as _house
from tests.test_reviews import A1, B1

# 七年级的孩子，学校讲到第 2 章：借 test_planning 的夹具（名字换一个，免得和用例的参数重名）。
home = _house

P1, P2 = "P7-0101", "P7-0102"  # 物理的两个知识点
PHYSICS_CHAPTER = "第 1 章 声"


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


def add_physics(container, student_id: int) -> None:
    with container.db.session() as db:
        student = db.get(Student, student_id)
        student.selected_subjects = ["math", "physics"]
        db.add_all(
            [
                KnowledgePoint(
                    id=P1,
                    grade=7,
                    name="声音的产生",
                    chapter=PHYSICS_CHAPTER,
                    position=1,
                    subject="physics",
                ),
                KnowledgePoint(
                    id=P2,
                    grade=7,
                    name="声音的传播",
                    chapter=PHYSICS_CHAPTER,
                    position=2,
                    subject="physics",
                ),
            ]
        )
        db.commit()
        from app.harness import progress

        progress.set_progress(db, student, subject="physics", states={PHYSICS_CHAPTER: "current"})


def practised(db, student_id: int, kp_id: str, *, correct: int, attempts: int) -> None:
    row = StudentKpState(
        student_id=student_id,
        kp_id=kp_id,
        rating=3.0 if correct == attempts else 2.0,
        tier=3,
        attempts=attempts,
        correct=correct,
        streak=attempts if correct == attempts else 0,
        last_practised_at=utcnow(),
    )
    db.add(row)
    db.commit()


# ---------- 主攻学科 ----------


def test_interleave_gives_a_focus_subject_more_turns():
    math, physics = ["m1", "m2", "m3"], ["p1", "p2"]
    # 各科平等：一轮一个。
    assert planning.interleave([math, physics]) == ["m1", "p1", "m2", "p2", "m3"]
    # 数学是主攻（两份）：一轮取两个。别的科照样不会被挤到最后。
    assert planning.interleave([math, physics], [2, 1]) == ["m1", "m2", "p1", "m3", "p2"]
    assert planning.interleave([math, physics], [1, 3]) == ["m1", "p1", "p2", "m2", "m3"]
    assert planning.interleave([], []) == []


def test_a_focus_subject_comes_up_more_often_in_what_to_practise(container, home):
    add_physics(container, home)
    with container.db.session() as db:
        student = db.get(Student, home)
        subjects = ["math", "physics"]
        even = [kp_id for kp_id, _ in planning.candidates(db, student, subjects=subjects)]
        assert [kp_id.startswith("M") for kp_id in even[:4]] == [True, False, True, False]
        student.subject_weights = {"math": 2, "physics": 1}
        db.commit()
        leaned = [kp_id for kp_id, _ in planning.candidates(db, student, subjects=subjects)]
        assert [kp_id.startswith("M") for kp_id in leaned[:6]] == [
            True,
            True,
            False,
            True,
            True,
            False,
        ]
        # 离谱的份数当 1。
        student.subject_weights = {"math": 9, "physics": 0}
        db.commit()
        assert (
            planning.weight_of(student, "math") == 1 and planning.weight_of(student, "physics") == 1
        )


def test_weights_are_cleaned_when_the_profile_is_saved(app: App):
    child = app.child()
    saved = app.client.patch(
        f"/api/students/{child['id']}",
        json={"subject_weights": {"math": 3, "alchemy": 2, "physics": 0}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["subject_weights"] == {"math": 3}


# ---------- 盲测进周计划 ----------


async def test_a_blind_test_is_scheduled_once_a_week_and_settled_on_the_day_plan(
    container, home, saturday
):
    diagnosed(container, home)
    with container.db.session() as db:
        practised(db, home, A1, correct=3, attempts=3)
        practised(db, home, B1, correct=3, attempts=3)
    with container.db.session() as db:
        student = db.get(Student, home)
        draft = planning.draft_week(db, student, dates.week_start(dates.today()))
    mixes = [item for item in draft["sessions"] if item["kind"] == "mix"]
    assert len(mixes) == 1
    mix = mixes[0]
    assert (mix["kp_ids"], mix["minutes"], mix["scope"], mix["subject"]) == (
        [A1, B1],
        12,
        "cross",
        "math",
    )
    assert mix["title"] == "混合盲测：2 个练稳的知识点"
    assert "不同章里练稳的" in mix["reason"]
    assert "混合盲测 1 次" in draft["goal"]
    # 排在哪一天，那天的计划上就有它；做完盲测，那一条打勾。
    with container.db.session() as db:
        student = db.get(Student, home)
        row = planning.ensure_week(db, student, dates.week_start(dates.today()))
        weekly.confirm(db, row)
        plan = planning.ensure_day(db, student, day=dates.parse(mix["day"]))
    entry = next(item for item in plan.entries if item["kind"] == "mix")
    assert entry["kp_ids"] == [A1, B1] and entry["done"] is False
    rig = Rig(container, [DRAFT, VERIFY, HELLO, SUMMARY])
    practice_id = await rig.engine.start(student_id=home, mix=True, subject="math")
    assert rig.engine.view(practice_id)["session"]["mode"] == "mix"
    await rig.engine.end(practice_id)
    with container.db.session() as db:
        saved = db.get(type(plan), plan.id)
    done = next(item for item in saved.entries if item["kind"] == "mix")
    assert done["done"] is True and done["session_ids"] == [practice_id]


# ---------- 寒暑假 ----------


def test_vacation_days_take_two_study_items_and_a_larger_load(container, home):
    diagnosed(container, home)
    with container.db.session() as db:
        student = db.get(Student, home)
        tuesday = date(2027, 7, 6)
        assert (
            planning.vacation(tuesday) == "summer"
            and planning.vacation(date(2027, 2, 1)) == "winter"
        )
        assert planning.vacation(date(2027, 3, 1)) == ""
        assert planning.daily_limit(student, tuesday) == 60 * 60  # 假期量
        assert planning.daily_limit(student, date(2027, 3, 1)) == 30 * 60  # 平时
        student.daily_limit_minutes = 25
        db.commit()
        assert planning.daily_limit(student, tuesday) == 25 * 60  # 家长设了就按家长的
        student.daily_limit_minutes = None
        # 假期里要练的多：再给两章学过的知识点，9 个要练的、6 个日子，才有日子排到两项。
        for at in range(4):
            db.add(
                KnowledgePoint(
                    id=f"M7-09{at:02d}",
                    grade=7,
                    name=f"假期练习 {at}",
                    chapter="第 4 章 假期",
                    position=at,
                )
            )
        db.commit()
        from app.harness import progress as progress_book

        progress_book.set_progress(
            db,
            student,
            states={
                "第 1 章 一元一次方程": "taught",
                "第 4 章 假期": "taught",
                "第 2 章 分数运算": "current",
            },
        )
        draft = planning.draft_week(db, student, dates.week_start(tuesday), today=tuesday)
    per_day: dict[str, int] = {}
    for item in draft["sessions"]:
        if item["kind"] in planning.STUDY:
            per_day[item["day"]] = per_day.get(item["day"], 0) + 1
    assert max(per_day.values()) == 2 and "寒暑假" in draft["note"]
    rule = planning.plan_rule(db, student, dates.week_start(tuesday), today=tuesday)
    assert rule.per_day == 2 and rule.limit == 60
    # 周三已经排了两项：第三项排不下。
    sessions = [
        {"day": "2027-07-07", "kind": "practice", "kp_id": A1, "kp_ids": [A1], "minutes": 20},
        {"day": "2027-07-07", "kind": "practice", "kp_id": B1, "kp_ids": [B1], "minutes": 20},
    ]
    assert planning._crowded(sessions, date(2027, 7, 7), rule) == "周三已经排了2项练习"


# ---------- 学生自己定周计划 ----------


def test_from_junior_high_a_student_can_confirm_the_week_himself(container, home, saturday):
    with container.db.session() as db:
        student = db.get(Student, home)
        row = planning.ensure_week(db, student, dates.week_start(dates.today()))
        view = planning.week_view(db, student, row)
        assert view["can_confirm_self"] is False
        with pytest.raises(weekly.WeekError, match="请家长定"):
            weekly.confirm(db, row, by="student")
        assert row.status == WeeklyPlanStatus.DRAFT
        student.grade = 8
        db.commit()
        assert planning.week_view(db, student, row)["can_confirm_self"] is True
        weekly.confirm(db, row, by="student")
        assert (row.status, row.confirmed_by) == (WeeklyPlanStatus.CONFIRMED, "student")
        assert planning.week_view(db, student, row)["status_word"] == "学生自己定了"
        weekly.reopen(db, row)
        assert row.confirmed_by == ""
        weekly.confirm(db, row)
        assert row.confirmed_by == "parent"


def test_a_student_confirming_over_http_is_refused_in_primary_years(app: App):
    child = app.child()
    week = app.client.get("/api/weeks", params={"student_id": child["id"]}).json()
    refused = app.client.post(
        f"/api/weeks/{week['id']}/confirm",
        params={"student_id": child["id"]},
        json={"by": "student"},
    )
    assert refused.status_code == 409 and "请家长定" in refused.json()["detail"]
    by_parent = app.client.post(
        f"/api/weeks/{week['id']}/confirm", params={"student_id": child["id"]}, json={}
    )
    assert by_parent.status_code == 200 and by_parent.json()["confirmed_by"] == "parent"
