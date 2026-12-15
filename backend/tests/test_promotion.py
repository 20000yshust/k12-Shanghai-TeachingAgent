# 作者: Niles Yang，商用必究
"""学年升级：归档上一学年、写衔接报告、换成新年级、重排计划。数字由代码算，不问模型。

只有归档记忆那一步问记忆管理员，按剧本来。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
import sqlalchemy
from sqlalchemy import select

from app import dates
from app.db.models import (
    GradeMove,
    KnowledgePoint,
    KpPrerequisite,
    Report,
    ReportKind,
    Student,
    StudentKpState,
    StudyProgress,
    WeeklyPlanStatus,
)
from app.harness import parent, planning, progress, promotion, reports
from app.harness import subjects as subject_book
from app.llm.usage import utcnow
from app.packs import stage_for_grade
from tests import test_planning as base
from tests.test_api_practice import App
from tests.test_engine import Rig, js, text_of
from tests.test_planning import (
    A1,
    A2,
    B1,
    C1,
    CH1,
    CH2,
    EARLIER,
    diagnosed,
    ended,
)
from tests.test_weekly import graded, note, remembered

# 夹具从 test_planning 借来：那一套知识点和一个七年级的孩子。
house, app = base.house, base.app

# 八年级的三章：第一、三章分别要用到七年级还不稳、不会的那两个知识点。
D1, D2, D3 = "M8-0101", "M8-0102", "M8-0201"


@pytest.fixture
def year(saturday, container, house):
    """七年级读完了：方程的应用练过三次只对过一次（不稳），分数运算连着对（稳），
    比和比例两次都没做出来（不会）。这一天排过计划，这一周出过草案。"""
    monday = dates.week_start(dates.today())
    diagnosed(container, house)
    with container.db.session() as db:
        db.add_all(
            [
                KnowledgePoint(id=D1, grade=8, name="二次根式", chapter="第 1 章 二次根式"),
                KnowledgePoint(id=D2, grade=8, name="一元二次方程", chapter="第 2 章 一元二次方程"),
                KnowledgePoint(id=D3, grade=8, name="正比例函数", chapter="第 3 章 正比例函数"),
                KpPrerequisite(kp_id=D1, prerequisite_id=A2),
                KpPrerequisite(kp_id=D2, prerequisite_id=B1),
                KpPrerequisite(kp_id=D3, prerequisite_id=C1),
            ]
        )
        session = ended(db, house, kp_id=A2, minutes=10)
        graded(db, session, A2, 3, 0.0)
        graded(db, session, B1, 3, 1.0)
        graded(db, session, C1, 3, 0.0)
        db.add_all(
            [
                StudentKpState(student_id=house, kp_id=A2, attempts=3, correct=1, streak=0),
                StudentKpState(student_id=house, kp_id=B1, attempts=3, correct=3, streak=3),
                StudentKpState(student_id=house, kp_id=C1, attempts=2, correct=0, streak=0),
            ]
        )
        student = db.get(Student, house)
        progress.set_progress(db, student, states={CH1: "taught", CH2: "current"})
        with container.db.session() as again:
            child = again.get(Student, house)
            planning.ensure_week(again, child, monday)
            planning.ensure_day(again, child)
    return house


def test_the_preview_says_what_changes_what_stays_and_what_to_catch_up_on(container, year):
    with container.db.session() as db:
        student = db.get(Student, year)
        view = promotion.preview(db, student)
    assert (view["can"], view["from_grade"], view["to_grade"]) == (True, 7, 8)
    assert (view["from_label"], view["to_label"]) == ("七年级（初一）", "八年级（初二）")
    # 八年级新开物理、化学、生命科学；这个孩子练哪几科是写死的名单，新课要家长勾了才加。
    assert view["opening"] == ["physics", "chemistry", "biology"] and view["pinned"] is True
    assert (view["stage"]["from"]["name"], view["stage"]["to"]["name"]) == ("初中基础", "初中分化")
    assert view["stage"]["to"]["daily_limit"] == stage_for_grade(8).daily_limit_minutes
    today = dates.today().isoformat()
    assert view["year"] == {
        "since": today,
        "sessions": 1,
        "minutes": 10,
        "items": 3,
        "solved": 1,
    }
    [math] = view["subjects"]
    assert (math["name"], math["topics"], math["mastered"], math["shaky"], math["missing"]) == (
        "数学",
        3,
        1,
        1,
        1,
    )
    # 不会的排在不稳的前面；分数运算虽然要接着用，可它已经稳了，不用补。
    assert [(row["name"], row["status_word"]) for row in math["bridge"]] == [
        ("比和比例", "不会"),
        ("一元一次方程的应用", "不稳"),
    ]
    assert view["keeps"] == {"mistakes": 0, "memory": 0, "reports": 1}  # 做过一次补漏诊断
    assert view["moves"] == []


def test_promoting_archives_bridges_activates_and_replans(container, year):
    monday = dates.week_start(dates.today())
    with container.db.session() as db:
        student = db.get(Student, year)
        old_week = planning.weekly_of(db, year, monday)
        old_day = planning.ensure_day(db, student)
        assert [entry["kp_id"] for entry in old_day.entries if entry["kind"] == "practice"] == [
            B1,
            A2,
        ]

        move, report = promotion.promote(db, student, subjects=["physics"], note="暑假里升的")

        # 激活：年级换了，勾了的新课加进名单，掌握度留着。
        assert (student.grade, student.selected_subjects) == (8, ["math", "physics"])
        kept = db.get(
            StudentKpState,
            db.scalar(
                select(StudentKpState.id).where(
                    StudentKpState.student_id == year, StudentKpState.kp_id == B1
                )
            ),
        )
        assert (kept.attempts, kept.streak) == (3, 3)
        assert (move.from_grade, move.to_grade, move.note) == (7, 8, "暑假里升的")
        # 归档：这一周照旧年级排的草案撤了，重新出了一份，开门先补的排在最前头。
        assert sqlalchemy.inspect(old_week).was_deleted
        fresh = planning.weekly_of(db, year, monday)
        assert fresh is not None and fresh is not old_week
        assert fresh.status == WeeklyPlanStatus.DRAFT
        assert fresh.draft["focus"] == [C1, A2]
        assert fresh.draft["sessions"][0]["reason"] == "学年衔接说这里还不会"
        assert len(db.scalars(select(GradeMove).where(GradeMove.student_id == year)).all()) == 1
        # 衔接：一份各科合在一起的报告，点名的重点是八年级要用、可还不稳、不会的那两个。
        assert (report.kind, report.subject, report.title) == (
            "bridge",
            "all",
            "学年衔接：七年级升八年级",
        )
        assert [row["kp_id"] for row in report.conclusions if row["focus"]] == [C1, A2]
        shown = reports.view(db, report)
        assert shown["kind_word"] == "学年衔接"
        first = shown["conclusions"][0]
        assert first["kp_name"] == "比和比例" and first["status_word"] == "不会"
        assert first["evidence"][0]["path"] == f"/practice/{first['evidence'][0]['id']}"
        assert "开学先补：比和比例、一元一次方程的应用" in report.narrative
        assert "八年级新开了物理、化学" in report.narrative
        # 新学年：学校讲到哪了要重新标；以前标过的那一行还在。
        assert progress.load(db, student, subject="math") is None
        old = db.scalar(select(StudyProgress).where(StudyProgress.student_id == year))
        assert old.grade == 7 and old.chapter_states == {CH1: "taught", CH2: "current"}
        # 新学年计划：今天的计划重排，衔接报告点名的排在最前面。
        again = planning.ensure_day(db, student)
        assert again.id == old_day.id
        entries = [
            (entry["kp_id"], entry["reason"])
            for entry in planning.day_view(db, student, again)["entries"]
            if entry["kind"] == "practice"
        ]
        # 八年级一次最多练 30 分钟：三个知识点，第三个照以前练过的排。
        assert len(entries) == 3
        assert entries[:2] == [
            (C1, "学年衔接说这里还不会"),
            (A2, "学年衔接说这里还不稳"),
        ]
        assert "学年衔接" not in entries[2][1]
        assert planning.focus_of_report(db, student, subject="math") == entries[:2]
        after = promotion.preview(db, student)
        assert [(row["from_grade"], row["to_grade"]) for row in after["moves"]] == [(7, 8)]
        assert (after["from_grade"], after["to_grade"]) == (8, 9)


def test_without_a_fixed_list_the_new_subjects_come_by_themselves(container, year):
    with container.db.session() as db:
        student = db.get(Student, year)
        student.selected_subjects = []
        db.commit()
        promotion.promote(db, student)
        assert student.selected_subjects == []
        assert subject_book.of_student(db, student) == [
            "math",
            "chinese",
            "english",
            "physics",
            "chemistry",
            "biology",
            "geography",
            "history",
            "politics",
        ]


def test_the_parent_can_leave_a_new_subject_out(container, year):
    with container.db.session() as db:
        student = db.get(Student, year)
        promotion.promote(db, student, subjects=[])  # 一个都没勾
        assert student.selected_subjects == ["math"]


def test_you_can_only_go_up_and_not_past_the_last_grade(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        with pytest.raises(promotion.PromotionError, match="只能往上升"):
            promotion.promote(db, student, to_grade=7)
        student.grade = 12
        db.commit()
        assert promotion.preview(db, student)["can"] is False
        assert promotion.preview(db, student)["to_grade"] is None
        with pytest.raises(promotion.PromotionError, match="高三"):
            promotion.promote(db, student)


@pytest.mark.parametrize(
    ("day", "due"),
    [
        (date(2027, 6, 30), False),
        (date(2027, 7, 1), True),
        (date(2027, 10, 31), True),
        (date(2027, 11, 1), False),
    ],
)
def test_parents_are_reminded_from_after_the_exams_until_well_into_the_new_term(
    container, house, day, due
):
    with container.db.session() as db:
        student = db.get(Student, house)
        assert promotion.reminding(student, today=day) is due
        student.grade = 12
        db.commit()
        assert promotion.reminding(db.get(Student, house), today=date(2027, 8, 1)) is False


def test_the_bridge_report_names_what_to_catch_up_on_for_longer_than_a_month(container, year):
    with container.db.session() as db:
        student = db.get(Student, year)
        old = utcnow() - timedelta(days=60)
        db.add_all(
            [
                Report(
                    student_id=year,
                    subject="all",
                    kind="bridge",
                    title="学年衔接",
                    created_at=old,
                    conclusions=[{"kp_id": A1, "status": "shaky", "focus": True}],
                ),
                Report(
                    student_id=year,
                    subject="math",
                    kind="gap",
                    title="补漏诊断",
                    created_at=old,
                    conclusions=[{"kp_id": EARLIER, "status": "shaky", "focus": True}],
                ),
            ]
        )
        db.commit()
        # 六十天前的补漏诊断早就不算了；学年衔接管四个月。
        assert planning.focus_of_report(db, student, subject="math") == [
            (A1, "学年衔接说这里还不稳")
        ]


def test_the_parent_overview_reminds_and_the_profile_says_whether_it_is_time(container, year):
    with container.db.session() as db:
        summer = next(
            row
            for row in parent.overview(db, day=date(2027, 7, 20))["children"]
            if row["id"] == year
        )
        assert summer["promotion"] == {"to_grade": 8, "due": True}
        assert [row["text"] for row in summer["todo"] if row["kind"] == "promotion"] == [
            "新学年到了，可以升到八年级了"
        ]
        winter = next(
            row
            for row in parent.overview(db, day=date(2027, 1, 20))["children"]
            if row["id"] == year
        )
        assert winter["promotion"] == {"to_grade": 8, "due": False}
        assert [row for row in winter["todo"] if row["kind"] == "promotion"] == []


def test_promoting_over_http(app: App):
    child = app.child(grade=7, selected_subjects=["math"])
    student_id = child["id"]
    assert child["promotion"] == {"to_grade": 8, "due": False}
    preview = app.client.get(f"/api/students/{student_id}/promotion")
    assert preview.status_code == 200, preview.text
    assert preview.json()["to_grade"] == 8
    done = app.client.post(
        f"/api/students/{student_id}/promote",
        json={"subjects": ["physics", "chemistry", "编的"], "note": "九月升八年级"},
    )
    assert done.status_code == 200, done.text
    result = done.json()
    assert (result["move"]["from_grade"], result["move"]["to_grade"]) == (7, 8)
    assert result["student"]["grade"] == 8
    assert result["student"]["selected_subjects"] == ["math", "physics", "chemistry"]
    assert result["student"]["promotion"] == {"to_grade": 9, "due": False}
    report = app.client.get(
        f"/api/reports/{result['report_id']}", params={"student_id": student_id}
    )
    assert report.status_code == 200, report.text
    assert report.json()["kind_word"] == "学年衔接"
    # 再升回七年级不行。
    again = app.client.post(f"/api/students/{student_id}/promote", json={"to_grade": 7})
    assert again.status_code == 422 and "只能往上升" in again.text


async def test_archiving_the_year_merges_what_is_left_of_the_observations(container, house):
    with container.db.session() as db:
        first = note(db, house, "observation", "做方程题时移项忘了变号", A1)
    rig = Rig(
        container,
        [
            js(
                {
                    "conclusions": [
                        {
                            "text": "移项时容易忘变号，遇到方程先提醒他看符号",
                            "kp_id": A1,
                            "sources": [first.id],
                        }
                    ],
                    "settled": [],
                    "note": "这一年看清楚了：符号是他最容易漏的地方。",
                }
            )
        ],
    )
    result = await promotion.archive_memory(rig.engine.runtime, house, facts="这一学年练了 10 次。")
    assert result == {"merged": 1, "summary": "这一年看清楚了：符号是他最容易漏的地方。"}
    with container.db.session() as db:
        assert remembered(db, house, "conclusion") == ["移项时容易忘变号，遇到方程先提醒他看符号"]
        assert remembered(db, house, "observation") == []
    # 记忆管理员看到的是这一学年的情况。
    assert "这一学年练了 10 次。" in text_of(rig.seen[0][-1])
    # 已经归档过了：不再叫模型。
    quiet = Rig(container, [])
    assert await promotion.archive_memory(quiet.engine.runtime, house, facts="") == {
        "merged": 0,
        "skipped": "没有要归档的观察",
    }
    assert quiet.seen == []


def test_a_promotion_can_be_taken_back_until_something_new_happens(container, year):
    with container.db.session() as db:
        student = db.get(Student, year)
        promotion.promote(db, student, subjects=["physics", "chemistry"])
        assert promotion.undoable(db, student)["ok"] is True
        state = promotion.undoable(db, student)
        assert (state["from_grade"], state["to_grade"]) == (7, 8)

        promotion.undo(db, student)

        # 年级换回去，那一次加进名单的新课去掉，衔接报告和升级的记录没了，计划重排。
        assert (student.grade, student.selected_subjects) == (7, ["math"])
        assert db.scalars(select(GradeMove).where(GradeMove.student_id == year)).first() is None
        assert (
            db.scalars(
                select(Report).where(Report.student_id == year, Report.kind == ReportKind.BRIDGE)
            ).first()
            is None
        )
        # 以前标的进度还在：换回旧年级，接着用。
        assert progress.load(db, student, subject="math") is not None
        fresh = planning.weekly_of(db, year, dates.week_start(dates.today()))
        assert fresh is not None and fresh.status == WeeklyPlanStatus.DRAFT
        assert promotion.undoable(db, student)["created_at"] == ""
        with pytest.raises(promotion.PromotionError, match="没有升过年级"):
            promotion.undo(db, student)


def test_once_the_child_has_practised_in_the_new_grade_it_cannot_be_taken_back(container, year):
    monday = dates.week_start(dates.today())
    with container.db.session() as db:
        student = db.get(Student, year)
        planning.ensure_week(db, student, monday)
        promotion.promote(db, student)
        assert promotion.undoable(db, student)["ok"] is True
        # 家长给八年级标了进度。
        progress.set_progress(db, student, states={"第 1 章 二次根式": "taught"})
        state = promotion.undoable(db, student)
        assert (state["ok"], "标过" in state["why"]) == (False, True)
        with pytest.raises(promotion.PromotionError, match="撤不回去了"):
            promotion.undo(db, student)
        assert student.grade == 8


def test_taking_a_promotion_back_over_http(app: App):
    child = app.child(grade=7, selected_subjects=["math"])
    student_id = child["id"]
    app.client.post(f"/api/students/{student_id}/promote", json={"subjects": ["physics"]})
    preview = app.client.get(f"/api/students/{student_id}/promotion").json()
    assert preview["undo"]["ok"] is True
    taken_back = app.client.post(f"/api/students/{student_id}/promotion/undo")
    assert taken_back.status_code == 200, taken_back.text
    assert (taken_back.json()["grade"], taken_back.json()["selected_subjects"]) == (7, ["math"])
    again = app.client.post(f"/api/students/{student_id}/promotion/undo")
    assert again.status_code == 422 and "没有升过年级" in again.text


def test_todays_plan_keeps_what_was_done_and_replaces_what_was_only_planned(container, year):
    with container.db.session() as db:
        student = db.get(Student, year)
        plan = planning.ensure_day(db, student)
        assert [entry["kp_id"] for entry in plan.entries] == [B1, A2]
        # 今天方程的应用已经练过一次。
        session = ended(db, year, kp_id=A2, minutes=10)
        graded(db, session, A2, 3, 0.0)
        planning.settle_session(db, session)
        assert [entry["done"] for entry in planning.ensure_day(db, student).entries] == [
            False,
            True,
        ]

        promotion.promote(db, student)

        entries = planning.day_view(db, student, planning.ensure_day(db, student))["entries"]
        # 做过的那一笔留着；分数运算是照七年级排的、没做，撤了；今天练过的不再排一遍。
        assert [(entry["kp_id"], entry["done"]) for entry in entries] == [
            (A2, True),
            (C1, False),
            (B1, False),
        ]
        assert entries[1]["reason"] == "学年衔接说这里还不会"
        assert entries[2]["reason"].startswith("以前练过")
