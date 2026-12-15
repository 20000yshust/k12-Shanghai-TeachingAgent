# 作者: Niles Yang，商用必究
"""周期引擎：今天练什么（每日计划）、一天练了多久、这一周怎么排（周计划的草案）。全由代码按记录排。"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import dates
from app.db.models import (
    DailyPlan,
    KnowledgePoint,
    KpPrerequisite,
    Paper,
    PaperItem,
    PracticeSession,
    Report,
    SessionStatus,
    Student,
    StudentKpState,
    StudyProgress,
    WeeklyPlan,
    WeeklyPlanStatus,
)
from app.harness import mistakes, planning, progress
from app.harness.store import create_session
from app.kb import loader
from tests.test_api_practice import App
from tests.test_engine import CORRECT, DRAFT, HELLO, NEXT, SUMMARY, VERIFY, Rig
from tests.test_reviews import (
    A1,
    A2,
    B1,
    C1,
    CH1,
    CH2,
    CH3,
    EARLIER,
    VARIANT,
    practice,
    record,
    verify,
)

EARLIER2 = "M6-0102"


@pytest.fixture
def house(container):
    """七年级的孩子，学校讲到第 2 章。六年级有两个学过的知识点。

    档案里写明只学数学：这套夹具里只有数学的知识点，别的学科的知识库没载入。
    """
    with container.db.session() as db:
        student = Student(name="陈舟", grade=7, selected_subjects=["math"])
        db.add_all(
            [
                student,
                KnowledgePoint(id=EARLIER, grade=6, name="整数和整除", chapter="第 6 章 数"),
                KnowledgePoint(id=EARLIER2, grade=6, name="分数的意义", chapter="第 6 章 数"),
                KnowledgePoint(id=A1, grade=7, name="一元一次方程", chapter=CH1, position=1),
                KnowledgePoint(id=A2, grade=7, name="一元一次方程的应用", chapter=CH1, position=2),
                KnowledgePoint(id=B1, grade=7, name="分数运算", chapter=CH2, position=1),
                KnowledgePoint(id=C1, grade=7, name="比和比例", chapter=CH3, position=1),
            ]
        )
        db.commit()
        progress.set_progress(db, student, states={CH1: "taught", CH2: "current"})
        return student.id


def ended(
    db, student_id: int, *, kp_id: str = "", mode: str = "coach", minutes: int = 10, ended_at=None
):
    """一次已经结束的练习。ended_at 不给就是现在。"""
    session = create_session(db, student_id=student_id, mode=mode, focus_kp_id=kp_id)
    session.status = SessionStatus.ENDED
    session.ended_at = ended_at or dates.now_utc()
    session.elapsed_seconds = minutes * 60
    db.commit()
    return session


def due(container, student_id: int, number: int, *, kp_id: str = A2, recorded) -> int:
    """一道错题：recorded 那天记下的，第一次复习是它的第二天。"""
    with container.db.session() as db:
        mistake = mistakes.add(
            db,
            student_id=student_id,
            source="paper_item",
            source_id=number,
            origin=f"卷子《期中卷》第 {number} 题",
            stem="解方程",
            kp_ids=[kp_id],
            today=recorded,
        )
        db.commit()
        return mistake.id


def diagnosed(container, student_id: int) -> None:
    """几天前做过一次补漏诊断：今天的计划上不用再排它。"""
    with container.db.session() as db:
        db.add(Report(student_id=student_id, kind="gap", title="补漏诊断"))
        db.commit()


def shape(plan) -> list[tuple]:
    return [(entry["kind"], entry.get("kp_id", "")) for entry in plan.entries]


# ---------- 每日计划 ----------


def test_a_day_plan_is_kept_and_marks_what_was_done(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        plan = planning.ensure_day(db, student)
        # 七年级一次练习的上限是 20 分钟：排两件练习，正在学的那章在前。
        assert shape(plan) == [("practice", B1), ("practice", A2)]
        assert (plan.minutes, plan.status) == (20, "active")
        assert plan.entries[0]["done"] is False and plan.entries[0]["session_ids"] == []
        session = ended(db, house, kp_id=B1, minutes=12)
        settled = planning.settle_session(db, session)
        assert (settled.id, session.plan_id) == (plan.id, plan.id)
    with container.db.session() as db:
        student = db.get(Student, house)
        again = planning.ensure_day(db, student)
        view = planning.day_view(db, student, again)
    assert again.id == plan.id
    assert (view["done"], view["total"], view["status"]) == (1, 2, "active")
    assert view["entries"][0]["done"] is True
    assert view["entries"][0]["session_ids"] == [session.id]
    assert view["entries"][0]["kp_name"] == "分数运算"
    assert (view["day"], view["used_today"], view["limit_today"]) == (
        dates.today().isoformat(),
        12 * 60,
        30 * 60,
    )


def test_a_plan_stored_before_subjects_were_written_still_says_which_is_which(container, house):
    """学科这一栏是后来加的：以前存的计划上没写。给界面看的时候照知识点、照做过的练习补上。"""
    with container.db.session() as db:
        db.add(
            KnowledgePoint(
                id="P8-0101", subject="physics", grade=8, name="长度单位", chapter="第 1 章"
            )
        )
        explore = create_session(
            db, student_id=house, mode="explore", title="为什么天空是蓝的？", subject="physics"
        )
        paper = Paper(student_id=house, title="物理单元卷", status="ready", subject="physics")
        db.add(paper)
        db.commit()
        plan = DailyPlan(student_id=house, day=dates.today().isoformat())
        plan.entries = [
            {
                "kind": "practice",
                "kp_id": B1,
                "title": "练分数运算",
                "reason": "",
                "minutes": 10,
                "done": True,
                "session_ids": [],
            },
            {
                "kind": "explore",
                "kp_id": "",
                "title": "探索：为什么天空是蓝的？",
                "reason": "计划外做的",
                "minutes": 3,
                "done": True,
                "session_ids": [explore.id],
                "unplanned": True,
            },
            {
                "kind": "paper",
                "paper_id": paper.id,
                "kp_id": "",
                "title": "讲评《物理单元卷》",
                "reason": "",
                "minutes": 8,
                "done": False,
                "session_ids": [],
            },
        ]
        db.add(plan)
        db.commit()
        view = planning.day_view(db, db.get(Student, house), plan)
    assert [(entry["subject"], entry["subject_name"]) for entry in view["entries"]] == [
        ("math", "数学"),
        ("physics", "物理"),
        ("physics", "物理"),
    ]
    # 存在库里的那一份没动。
    with container.db.session() as db:
        assert [entry.get("subject") for entry in db.get(DailyPlan, plan.id).entries] == [
            None,
            None,
            None,
        ]


def test_practising_something_else_is_recorded_on_the_plan_as_off_plan(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        planning.ensure_day(db, student)
        own = ended(db, house, kp_id=C1)
        planning.settle_session(db, own)
        help_session = ended(db, house, mode="photo", minutes=6)
        settled = planning.settle_session(db, help_session)
    assert shape(settled) == [("practice", B1), ("practice", A2), ("practice", C1), ("help", "")]
    extra = settled.entries[2:]
    assert [(entry["done"], entry["reason"], entry["minutes"]) for entry in extra] == [
        (True, "自己挑的", 10),
        (True, "计划外做的", 6),
    ]
    assert (extra[0]["title"], extra[1]["title"]) == ("练比和比例", "解题辅导")
    assert (help_session.plan_id, settled.status) == (settled.id, "active")


def test_practising_before_the_day_was_planned_still_lands_on_the_plan(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        session = ended(db, house, kp_id=B1)
        settled = planning.settle_session(db, session)
    assert settled is not None and settled.day == dates.today().isoformat()
    assert settled.entries[0]["kp_id"] == B1 and settled.entries[0]["done"] is True
    assert session.plan_id == settled.id


def test_an_untouched_plan_follows_what_happens_later_in_the_day(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        plan = planning.ensure_day(db, student)
    due(container, house, 1, recorded=dates.add_days(dates.today(), -1))
    with container.db.session() as db:
        student = db.get(Student, house)
        relaid = planning.ensure_day(db, student)
        assert relaid.id == plan.id and relaid.entries[0]["kind"] == "review"
        session = ended(db, house, kp_id=A2)
        settled = planning.settle_session(db, session)
        before = [dict(entry) for entry in settled.entries]
    due(container, house, 2, recorded=dates.add_days(dates.today(), -1))
    with container.db.session() as db:
        kept = planning.ensure_day(db, db.get(Student, house))
    # 记过一次练习之后就不再重排：做过的要留在上面。
    assert kept.id == plan.id and kept.entries == before


def test_the_review_entry_is_done_only_when_nothing_is_left_due(container, house):
    first = due(container, house, 1, recorded=dates.add_days(dates.today(), -1))
    second = due(container, house, 2, recorded=dates.add_days(dates.today(), -1))
    with container.db.session() as db:
        planning.ensure_day(db, db.get(Student, house))
        settled = planning.settle_session(db, ended(db, house, mode="review"))
        assert shape(settled)[:1] == [("review", "")]
        assert (settled.entries[0]["done"], settled.entries[0]["left"]) == (False, 2)
        for mistake_id in (first, second):
            mistakes.retire(db, db.get(mistakes.Mistake, mistake_id), note="读错了")
        again = planning.settle_session(db, ended(db, house, mode="review"))
        # 复习这件事算做完了；后面那件练习没做，这一天还没完。
        assert (again.entries[0]["done"], again.status) == (True, "active")
        assert len(again.entries[0]["session_ids"]) == 2


def test_a_plan_left_undone_is_marked_expired_when_its_day_is_over(container, house):
    yesterday = dates.add_days(dates.today(), -1)
    with container.db.session() as db:
        student = db.get(Student, house)
        old = planning.ensure_day(db, student, day=yesterday)
        today = planning.ensure_day(db, student)
        assert planning.expire_stale(db) == [old.id]
        db.refresh(old)
        db.refresh(today)
        assert (old.status, today.status) == ("expired", "active")
        assert planning.day_view(db, student, old)["status"] == "expired"


def test_the_last_one_done_closes_the_day(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        plan = planning.ensure_day(db, student)
        for kp_id in (B1, A2):
            planning.settle_session(db, ended(db, house, kp_id=kp_id))
        db.refresh(plan)
        assert plan.status == "done"
        assert planning.day_view(db, student, plan)["done"] == 2


def test_before_the_parent_says_how_far_school_has_got_the_plan_says_so(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        db.delete(db.scalars(select(StudyProgress)).one())
        db.commit()
        plan = planning.ensure_day(db, student)
        view = planning.day_view(db, student, plan)
    # 没说过讲到哪了：不推荐没练过的，页面上要说去哪补。
    assert view["entries"] == [] and view["needs_progress"] is True
    assert "学校讲到哪了" in view["note"]


# ---------- 一天练了多久 ----------


def test_time_is_counted_by_local_day_and_only_ended_sessions(container, house):
    start, end = dates.bounds_utc(dates.today())
    with container.db.session() as db:
        ended(db, house, kp_id=B1, minutes=20, ended_at=start + timedelta(minutes=30))  # 今天 0:30
        ended(db, house, kp_id=B1, minutes=5, ended_at=end - timedelta(minutes=30))  # 今天 23:30
        ended(db, house, kp_id=B1, minutes=40, ended_at=start - timedelta(minutes=30))  # 昨晚
        create_session(db, student_id=house, mode="coach")  # 没结束的不算
    with container.db.session() as db:
        student = db.get(Student, house)
        assert planning.daily_limit(student) == 30 * 60
        assert planning.used_on(db, student, dates.today()) == 25 * 60
        student.daily_limit_minutes = 25
        assert planning.daily_limit(student) == 25 * 60  # 档案上设了就按它


def test_a_confirmed_week_decides_what_the_day_plan_says(saturday, container, house):
    today = dates.today()
    tomorrow = dates.add_days(today, 1)
    with container.db.session() as db:
        student = db.get(Student, house)
        db.add(
            WeeklyPlan(
                student_id=house,
                week_start=dates.week_start(today).isoformat(),
                draft={
                    "goal": "练方程的应用",
                    "focus": [A2],
                    "sessions": [
                        {
                            "day": today.isoformat(),
                            "kind": "practice",
                            "kp_id": A2,
                            "kp_ids": [A2],
                            "minutes": 20,
                            "title": "练一元一次方程的应用",
                            "reason": "家长定的",
                        },
                        {
                            "day": tomorrow.isoformat(),
                            "kind": "diagnose",
                            "kp_id": "",
                            "kp_ids": [A1],
                            "minutes": 12,
                            "title": "补漏诊断",
                            "reason": "学过没测过",
                        },
                        {
                            "day": (dates.add_days(today, -1)).isoformat(),
                            "kind": "practice",
                            "kp_id": C1,
                            "kp_ids": [C1],
                            "minutes": 20,
                        },
                    ],
                },
                status=WeeklyPlanStatus.CONFIRMED,
            )
        )
        db.commit()
        assert [session["kp_id"] for session in planning.scheduled(db, student, today)] == [A2]
        plan = planning.ensure_day(db, student)
        # 家长今天定了练 A2：这一天就练它，20 分钟已经排满，不再往里加。
        assert shape(plan) == [("practice", A2)]
        assert plan.entries[0]["reason"] == "家长定的"
        tomorrow_plan = planning.ensure_day(db, student, day=tomorrow)
        assert shape(tomorrow_plan)[:1] == [("diagnose", "")]
        assert tomorrow_plan.entries[0]["kp_ids"] == [A1]


def test_a_due_diagnosis_is_put_on_the_day_without_waiting_for_the_weekly_plan(container, house):
    due(container, house, 1, recorded=dates.add_days(dates.today(), -1))
    with container.db.session() as db:
        student = db.get(Student, house)
        plan = planning.ensure_day(db, student)
        # 学过没测过的够多：今天先排补漏诊断，不用等家长去定周计划。七年级一次的上限是 20 分钟，
        # 一道复习加上诊断，练习就排不下了。
        assert shape(plan) == [("review", ""), ("diagnose", "")]
        assert plan.entries[1]["kp_ids"] == [B1, A2, A1, EARLIER2, EARLIER]
        assert plan.entries[1]["reason"] == planning.GAP_REASON
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        relaid = planning.ensure_day(db, student)
        # 做过诊断了，还没动过的计划照眼下的记录重排：练习回到今天。
        assert (relaid.id, shape(relaid)) == (plan.id, [("review", ""), ("practice", B1)])


def test_a_diagnosis_the_confirmed_week_schedules_for_another_day_is_not_repeated_today(
    saturday,
    container,
    house,
):
    today = dates.today()
    tomorrow = dates.add_days(today, 1)
    with container.db.session() as db:
        student = db.get(Student, house)
        db.add(
            WeeklyPlan(
                student_id=house,
                week_start=dates.week_start(today).isoformat(),
                draft={
                    "goal": "",
                    "focus": [A1],
                    "sessions": [
                        {
                            "day": today.isoformat(),
                            "kind": "practice",
                            "kp_id": A1,
                            "kp_ids": [A1],
                            "minutes": 10,
                            "title": "练一元一次方程",
                            "reason": "家长定的",
                        },
                        {
                            "day": tomorrow.isoformat(),
                            "kind": "diagnose",
                            "kp_id": "",
                            "kp_ids": [A2],
                            "minutes": 12,
                            "title": "补漏诊断",
                            "reason": "学过没测过",
                        },
                    ],
                },
                status=WeeklyPlanStatus.CONFIRMED,
            )
        )
        db.commit()
        # 家长把诊断排在明天：今天不重复排，定下的那一项之外照常补练习。
        assert shape(planning.ensure_day(db, student)) == [("practice", A1), ("practice", B1)]
        later = planning.ensure_day(db, student, day=tomorrow)
        assert shape(later) == [("diagnose", "")]
        assert later.entries[0]["kp_ids"] == [A2]


# ---------- 补漏诊断挑哪些知识点 ----------


def test_gaps_are_taught_topics_never_seen_in_practice_or_on_a_paper(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        # 学过 A1、A2、B1 和六年级的两个。A1 练过，B1 卷子上考过：剩下 A2 和六年级的两个。
        practice(db, house, A1, [1.0])
        paper = Paper(student_id=house, title="单元卷", status="ready")
        db.add(paper)
        db.commit()
        db.add(PaperItem(student_id=house, paper_id=paper.id, number="1", kp_ids=[B1]))
        db.commit()
        assert planning.gap_targets(db, student) == [A2, EARLIER2, EARLIER]
        assert planning.needs_gap(db, student) is True
        # 正在学的分数运算要先会“分数的意义”：它排到最前。
        db.add(KpPrerequisite(kp_id=B1, prerequisite_id=EARLIER2))
        db.commit()
        assert planning.gap_targets(db, student) == [EARLIER2, A2, EARLIER]


def test_a_gap_diagnosis_needs_enough_gaps_and_is_not_repeated_within_a_month(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        practice(db, house, A1, [1.0])
        assert planning.needs_gap(db, student) is True  # A2、B1 和六年级的两个
        db.add(
            Report(
                student_id=house,
                kind="gap",
                title="补漏诊断",
                created_at=dates.now_utc() - timedelta(days=40),
            )
        )
        db.commit()
        assert planning.needs_gap(db, student) is True  # 那一次太久以前了
        db.add(
            Report(
                student_id=house,
                kind="gap",
                title="补漏诊断",
                created_at=dates.now_utc() - timedelta(days=10),
            )
        )
        db.commit()
        assert planning.needs_gap(db, student) is False  # 十天前刚做过
    with container.db.session() as db:
        practice(db, house, A2, [1.0])
        assert planning.needs_gap(db, db.get(Student, house)) is False  # 只剩三个，也不够


def test_without_progress_nothing_counts_as_a_gap(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        db.delete(db.scalars(select(StudyProgress)).one())
        db.commit()
        assert planning.gap_targets(db, student) == []
        assert planning.needs_gap(db, student) is False


# ---------- 周计划的草案 ----------


def test_a_week_puts_reviews_on_their_due_days_and_spreads_the_rest(container, house):
    monday = dates.week_start(dates.today())
    wednesday = dates.add_days(monday, 2)
    saturday = dates.add_days(monday, 5)
    due(container, house, 1, recorded=dates.add_days(monday, -1))  # 周一到期，已经过了
    due(container, house, 2, recorded=dates.add_days(monday, 0))  # 周二到期，已经过了
    due(container, house, 3, recorded=dates.add_days(monday, -10))  # 九天前就该复习了
    due(container, house, 4, recorded=dates.add_days(monday, 4))  # 周六
    due(container, house, 5, recorded=dates.add_days(monday, 6))  # 下周一，不在这一周
    with container.db.session() as db:
        student = db.get(Student, house)
        draft = planning.draft_week(db, student, monday, today=wednesday)
    by_day: dict[str, list[tuple]] = {}
    for session in draft["sessions"]:
        by_day.setdefault(session["day"], []).append((session["kind"], session["kp_id"]))
    # 过了日子没做的复习算在今天；周六的照旧。学过没测过的够多，今天再排一次补漏诊断。
    assert by_day[wednesday.isoformat()] == [("review", ""), ("diagnose", "")]
    assert by_day[saturday.isoformat()] == [("review", ""), ("practice", A1)]
    assert set(by_day) == {
        wednesday.isoformat(),
        dates.add_days(monday, 3).isoformat(),
        dates.add_days(monday, 4).isoformat(),
        saturday.isoformat(),
        dates.add_days(monday, 6).isoformat(),
    }
    # 四天放得下，五个知识点只排得下前四个，一天一个。
    assert by_day[dates.add_days(monday, 3).isoformat()] == [("practice", B1)]
    assert by_day[dates.add_days(monday, 4).isoformat()] == [("practice", A2)]
    # 六年级的两个是同一章的：排在后面的先诊断（讲得越近越靠前）。
    assert by_day[dates.add_days(monday, 6).isoformat()] == [("practice", EARLIER2)]
    assert draft["focus"] == [B1, A2, A1, EARLIER2]  # 排不上的那个不算这一周的重点
    assert draft["goal"] == (
        "复习 4 道到期的错题；5 个知识点补漏诊断；"
        "分数运算、一元一次方程的应用、一元一次方程、分数的意义"
    )
    assert draft["minutes"] == 12 + 12 + 4 + 20 + 20 + 20 + 20


def test_a_week_with_few_gaps_gets_no_diagnosis_and_past_days_stay_empty(container, house):
    monday = dates.week_start(dates.today())
    friday = dates.add_days(monday, 4)
    with container.db.session() as db:
        student = db.get(Student, house)
        for kp_id in (A1, EARLIER, EARLIER2):
            practice(db, house, kp_id, [1.0])
        draft = planning.draft_week(db, student, monday, today=friday)
    assert [session["kind"] for session in draft["sessions"]].count("diagnose") == 0
    # 周一到周四都过去了：只排周五到周日。
    assert {session["day"] for session in draft["sessions"]} == {
        dates.add_days(monday, offset).isoformat() for offset in (4, 5, 6)
    }
    assert draft["minutes"] == 20 * 3


def test_the_week_is_drafted_once_and_then_left_alone(container, house):
    monday = dates.week_start(dates.today())
    with container.db.session() as db:
        student = db.get(Student, house)
        row = planning.ensure_week(db, student, monday)
        before = row.draft
    due(container, house, 1, recorded=dates.add_days(dates.today(), -1))
    with container.db.session() as db:
        student = db.get(Student, house)
        again = planning.ensure_week(db, student, monday)
        assert (again.id, again.draft) == (row.id, before)
        assert again.status == WeeklyPlanStatus.DRAFT
        view = planning.week_view(db, student, again)
    assert (view["status"], view["status_word"], view["can_talk"]) == (
        "draft",
        "草案，等家长定",
        True,
    )
    assert (view["week_start"], view["week_end"]) == (
        monday.isoformat(),
        dates.add_days(monday, 6).isoformat(),
    )
    assert [day["label"] for day in view["days"]] == [
        "周一",
        "周二",
        "周三",
        "周四",
        "周五",
        "周六",
        "周日",
    ]
    assert sum(len(day["sessions"]) for day in view["days"]) == len(before["sessions"])
    assert view["days"][0]["limit"] == 30
    # 给家长加一项时挑的那几个：名字是知识点，理由另带一句。
    assert view["topics"][:2] == [
        {
            "kp_id": B1,
            "kp_name": "分数运算",
            "reason": "正在学这一章，还没练过：先做一题，看看从第几档合适",
            "subject": "math",
            "subject_name": "数学",
        },
        {
            "kp_id": A2,
            "kp_name": "一元一次方程的应用",
            "reason": "学过了，还没练过：先做一题，看看从第几档合适",
            "subject": "math",
            "subject_name": "数学",
        },
    ]


def test_a_closed_week_can_no_longer_be_discussed_or_confirmed(container, house):
    last_monday = dates.add_days(dates.week_start(dates.today()), -7)
    with container.db.session() as db:
        student = db.get(Student, house)
        row = planning.ensure_week(db, student, last_monday)
        view = planning.week_view(db, student, row)
    assert (view["can_talk"], view["can_confirm"]) == (False, False)


# ---------- 接进引擎和接口 ----------


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


async def test_a_finished_practice_is_marked_on_the_day_plan(container, house):
    diagnosed(container, house)
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, NEXT, DRAFT, VERIFY, SUMMARY])
    session_id = await rig.engine.start(student_id=house, kp_id=B1)
    await rig.engine.submit(session_id, text="我的解答")
    await rig.engine.end(session_id)
    with container.db.session() as db:
        session = db.get(PracticeSession, session_id)
        plan = db.get(DailyPlan, session.plan_id)
    assert plan.day == dates.today().isoformat()
    assert [
        (entry["kp_id"], entry["done"]) for entry in plan.entries if entry["kind"] == "practice"
    ] == [(B1, True), (A2, False)]


def test_the_day_plan_comes_over_http_and_remembers_what_was_done(app: App):
    child = app.child()
    record(app, child["id"])
    day = app.client.get(f"/api/students/{child['id']}/today").json()
    assert (day["entries"][0]["kind"], day["done"], day["total"]) == ("review", 0, 1)
    assert (day["status"], day["used_today"], day["limit_today"]) == ("active", 0, 30 * 60)
    assert day["entries"][0]["session_ids"] == []

    app.script(VARIANT, verify(), HELLO)
    started = app.client.post("/api/sessions", json={"student_id": child["id"], "review": True})
    assert started.status_code == 202, started.text
    session_id = started.json()["session"]["id"]
    # 开了复习，一道没做就结束了：这道错题还到期，这件事没完，但记着有过这一次。
    assert app.client.post(f"/api/sessions/{session_id}/end").status_code == 202
    again = app.client.get(f"/api/students/{child['id']}/today").json()
    review = again["entries"][0]
    assert (review["done"], review["left"], review["session_ids"]) == (False, 1, [session_id])


# ---------- 周计划能怎么改 ----------

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


def week(container, house) -> tuple[date, planning.PlanRule]:
    """这一周的规则，“今天”当成周三。"""
    monday = dates.week_start(dates.today())
    with container.db.session() as db:
        return monday, planning.plan_rule(
            db, db.get(Student, house), monday, today=dates.add_days(monday, WED)
        )


def item(day: date, kind: str, kp_id: str = "", minutes: int = 20, count: int = 0) -> dict:
    return {
        "day": day.isoformat(),
        "kind": kind,
        "kp_id": kp_id,
        "kp_ids": [kp_id] if kp_id else [],
        "minutes": minutes,
        "count": count,
    }


def laid_out(monday: date) -> list[dict]:
    """一份排好的周计划：周三复习，周四、周五、周日各练一项，周六再复习一次。"""
    return [
        item(dates.add_days(monday, WED), "review", minutes=12, count=3),
        item(dates.add_days(monday, THU), "practice", B1),
        item(dates.add_days(monday, FRI), "practice", A2),
        item(dates.add_days(monday, SAT), "review", minutes=4, count=1),
        item(dates.add_days(monday, SUN), "practice", A1),
    ]


def days_of(sessions: list[dict]) -> list[tuple[int, str, str]]:
    return [
        (dates.parse(entry["day"]).weekday(), entry["kind"], entry.get("kp_id", ""))
        for entry in sessions
    ]


def test_which_day_a_word_means(container, house):
    monday, rule = week(container, house)
    wednesday = dates.add_days(monday, WED)
    for word in (wednesday.isoformat(), "周三", "星期三", "礼拜三", "今天", "12月X日 周三"):
        assert planning.day_of(word, rule) == wednesday
    assert planning.day_of("明天", rule) == dates.add_days(monday, THU)
    assert planning.day_of("后天", rule) == dates.add_days(monday, FRI)
    # 认不出的、过了的、不在这一周的。
    assert planning.day_of("", rule) is None
    assert planning.day_of("下周一", rule) is None
    assert planning.day_of("周一", rule) is None
    assert planning.day_of(dates.add_days(monday, 8).isoformat(), rule) is None


def test_a_practice_can_be_moved_to_a_free_day_and_added_on_a_free_day(container, house):
    monday, rule = week(container, house)
    saturday = dates.add_days(monday, SAT)
    before = laid_out(monday)
    result = planning.apply_changes(
        before,
        [
            {
                "op": "move",
                "day": "周四",
                "kind": "practice",
                "kp_id": B1,
                "to": saturday.isoformat(),
            },
            {"op": "add", "day": "今天", "kp_id": A1},
        ],
        rule,
    )
    assert result.notes == ["周四的练分数运算挪到了周六", "周三加了一项：练一元一次方程"]
    assert result.refused == []
    assert days_of(result.sessions) == [
        (WED, "review", ""),
        (WED, "practice", A1),
        (FRI, "practice", A2),
        (SAT, "review", ""),
        (SAT, "practice", B1),
        (SUN, "practice", A1),
    ]
    assert (rule.limit, rule.shortest, rule.longest) == (30, 15, 20)
    moved, added = result.sessions[4], result.sessions[1]
    # 周三已经有 12 分钟的复习：练习只排得下 18 分钟。
    assert (moved["minutes"], added["minutes"], added["reason"]) == (20, 18, "商量后加的")
    # 原来的那份没被改动。
    assert days_of(before)[:2] == [(WED, "review", ""), (THU, "practice", B1)]


def test_what_cannot_be_changed_is_refused_one_by_one(container, house):
    monday, rule = week(container, house)
    before = laid_out(monday)
    result = planning.apply_changes(
        before,
        [
            {"op": "move", "day": "周四", "kind": "practice", "kp_id": B1, "to": "周一"},  # 过去了
            {
                "op": "move",
                "day": "周四",
                "kind": "practice",
                "kp_id": B1,
                "to": "周五",
            },  # 周五有练习
            {"op": "move", "day": "周三", "kind": "review", "to": "周六"},  # 周六已经有复习
            {"op": "skip", "day": "周三", "kind": "review"},  # 复习不能去
            {"op": "add", "day": "周五", "kp_id": A1},  # 周五有练习
            {"op": "add", "day": "周六", "kp_id": C1},  # 第 3 章没讲
            {"op": "add", "day": "周六", "kp_id": ""},  # 没说练什么
            {"op": "skip", "day": "周三", "kind": "practice"},  # 没这一项
            {"op": "skip", "day": "下周", "kind": "practice"},
            {"op": "dance", "day": "周六", "kind": "practice"},
            "不是一处改动",
        ],
        rule,
    )
    assert result.notes == []
    assert result.refused == [
        "没说挪到哪一天，或者那天不在这一周里",
        "周五已经排了一项练习",
        "周六已经有错题复习了",
        "错题复习不能去掉，只能挪一天",
        "周五已经排了一项练习",
        "这个知识点还不能排：学校没讲过，或者这一周不合适",
        "这个知识点还不能排：学校没讲过，或者这一周不合适",
        "要改的那一项不在这一周的安排里",
        "“下周”不在这一周里，或者已经过去了",
        "没有这种改法",
    ]
    assert result.sessions == before


def test_a_day_full_of_reviews_has_no_room_and_a_practice_can_be_dropped(container, house):
    monday, rule = week(container, house)
    thursday, friday = dates.add_days(monday, THU), dates.add_days(monday, FRI)
    sessions = [
        item(friday, "review", minutes=20, count=5),
        item(thursday, "practice", B1),
        item(thursday, "diagnose", minutes=12, count=3),
    ]
    result = planning.apply_changes(
        sessions,
        [
            {"op": "move", "day": "周四", "kp_id": B1, "to": "周五"},  # 周五复习占了 20 分钟
            {"op": "add", "day": "周五", "kp_id": A1},
            {"op": "skip", "day": "周四", "kp_id": B1},
            {"op": "skip", "day": "周四", "kind": "diagnose"},  # 诊断可以让开
        ],
        rule,
    )
    assert result.notes == ["去掉了周四的练分数运算", "去掉了周四的补漏诊断"]
    assert result.refused == ["周五排不下：一天只排 30 分钟"] * 2
    assert days_of(result.sessions) == [(FRI, "review", "")]


def test_without_progress_nothing_can_be_added(container, house):
    monday, rule = week(container, house)
    with container.db.session() as db:
        db.delete(db.scalars(select(StudyProgress)).one())
        db.commit()
        rule = planning.plan_rule(
            db, db.get(Student, house), monday, today=dates.add_days(monday, WED)
        )
    result = planning.apply_changes([], [{"op": "add", "day": "周四", "kp_id": A1}], rule)
    assert result.refused == ["还不知道学校讲到哪了，先请家长标一下，才能加练习"]


def test_the_goal_is_recounted_after_a_change(container, house):
    monday, _ = week(container, house)
    with container.db.session() as db:
        fresh = planning.summarise(db, laid_out(monday))
        changed = planning.summarise(
            db,
            [
                entry
                for entry in laid_out(monday)
                if not (entry["kind"] == "practice" and entry["kp_id"] == A2)
            ]
            + [item(dates.add_days(monday, THU), "diagnose", minutes=12, count=3)],
        )
    assert fresh["goal"] == "复习 4 道到期的错题；分数运算、一元一次方程的应用、一元一次方程"
    assert changed["goal"] == "复习 4 道到期的错题；3 个知识点补漏诊断；分数运算、一元一次方程"
    assert (fresh["minutes"], changed["minutes"], changed["focus"]) == (76, 68, [B1, A1])


# ---------- 报告点名的重点 ----------


def test_every_recent_report_names_what_to_practise_first_and_the_newest_speaks_for_it(
    container,
    house,
):
    with container.db.session() as db:
        db.add_all(
            [
                Report(
                    student_id=house,
                    kind="baseline",
                    title="起点报告",
                    conclusions=[
                        {"kp_id": A1, "status": "shaky", "focus": True, "evidence": []},
                        {"kp_id": A2, "status": "missing", "focus": True, "evidence": []},
                    ],
                ),
                Report(
                    student_id=house,
                    kind="weekly",
                    title="周报",
                    conclusions=[
                        {"kp_id": A2, "status": "shaky", "focus": True, "evidence": []},
                        {"kp_id": B1, "status": "mastered", "focus": False, "evidence": []},
                    ],
                ),
            ]
        )
        db.commit()
        focus = planning.focus_of_report(db, db.get(Student, house), subject="math")
        # 周报更新：它说的在前；起点报告点过、周报没再点的 A1 还在；稳了的不点名。
        assert focus == [
            (A2, "上一份周报说这里还不稳"),
            (A1, "上一份报告说这里还不稳"),
        ]
        # A1 后来连着做对两回：两份报告都不再点它。
        practice(db, house, A1, [1.0, 1.0])
        assert planning.focus_of_report(db, db.get(Student, house), subject="math") == focus[:1]


# ---------- 成长路线图 ----------


def test_the_roadmap_marks_how_far_each_topic_has_got(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        progress.set_progress(db, student, states={CH1: "current", CH2: "taught"})
        practice(db, house, B1, [1.0, 1.0])  # 连着做对两回：稳
        practice(db, house, A2, [1.0, 0.0])  # 上次没做出来
        practice(db, house, A1, [0.0, 1.0])  # 在练
        mistakes.add(
            db,
            student_id=house,
            source="paper_item",
            source_id=1,
            origin="卷子《期中卷》第 5 题",
            stem="解方程",
            kp_ids=[A2],
        )
        db.commit()
        view = progress.roadmap(db, student)
    assert (view["grade"], view["progress_set"]) == (7, True)
    assert view["counts"] == {"working": 1, "weak": 1, "solid": 1, "untaught": 1}
    chapters = {chapter["name"]: chapter for chapter in view["chapters"]}
    assert (chapters["一元一次方程"]["state_word"], chapters["比和比例"]["state_word"]) == (
        "正在学",
        "还没讲",
    )
    points = {point["id"]: point for chapter in view["chapters"] for point in chapter["points"]}
    assert points[A1] == {
        "id": A1,
        "name": "一元一次方程",
        "level": "",
        "tier_cap": None,
        "status": "working",
        "status_word": "在练",
        "tier": 3,
        "attempts": 2,
        "correct": 1,
        "mistakes": 0,
    }
    assert (points[B1]["status_word"], points[B1]["tier"]) == ("稳", 4)
    assert (points[A2]["status_word"], points[A2]["mistakes"]) == ("上次没做出来", 1)
    assert (points[C1]["status_word"], points[C1]["tier"], points[C1]["attempts"]) == (
        "还没学到",
        None,
        0,
    )
    # 本年级之外的知识点（六年级的两个）只给几个数。
    assert view["earlier_grades"] == [
        {"grade": 6, "grade_label": "六年级（预备班）", "kps": 2, "practised": 0, "solid": 0}
    ]
    # 没说过讲到哪了：练过的照记录说，没练过的只能说“没说过”。
    with container.db.session() as db:
        db.delete(db.scalars(select(StudyProgress)).one())
        db.commit()
        unsure = progress.roadmap(db, db.get(Student, house))
    points = {point["id"]: point for chapter in unsure["chapters"] for point in chapter["points"]}
    assert (unsure["progress_set"], points[B1]["status_word"], points[C1]["status_word"]) == (
        False,
        "稳",
        "没说过讲到哪",
    )
    assert unsure["counts"] == {"working": 1, "weak": 1, "solid": 1, "unknown": 1}


# ---------- 从这个知识点往下走 ----------


def tried(db, student_id: int, kp_id: str, *, times: int, right: int) -> None:
    db.add(
        StudentKpState(student_id=student_id, kp_id=kp_id, attempts=times, correct=right, streak=0)
    )


def test_from_a_point_the_child_fills_in_then_practises_then_moves_on(container, house):
    """解题辅导问完一道题（或者练完一个知识点）：先补不稳的先修，把它练熟，再往后学。"""
    with container.db.session() as db:
        student = db.get(Student, house)
        # 一元一次方程的应用要先会“整数和整除”，他练过，上次没能自己做出来。
        db.add(KpPrerequisite(kp_id=A2, prerequisite_id=EARLIER))
        tried(db, house, EARLIER, times=3, right=1)
        # 比和比例要用到它。那一章学校还没讲到。
        db.add(KpPrerequisite(kp_id=C1, prerequisite_id=A2))
        db.commit()
        steps = planning.after(db, student, [A2])
    assert [(step["kind"], step["kp_id"], step["to"]) for step in steps] == [
        ("first", EARLIER, "practice"),
        ("practise", A2, "practice"),
        ("later", C1, "map"),
    ]
    assert steps[0]["name"] == "整数和整除"
    assert steps[0]["why"] == "做这类题要先会它；练过 3 次，上次没能自己做出来"
    assert steps[1]["why"] == "这道题考的就是它。还没练过，做几道就熟了"
    assert steps[2]["why"] == "往后学它，要用到现在这个知识点，学校还没讲到"


def test_without_a_prerequisite_link_the_next_point_in_the_textbook_is_offered(container, house):
    """一个知识点后面没有要用到它的（或者是这一章的最后一个）：接着学的，就是同一章里课本上紧接着的那一个。"""
    with container.db.session() as db:
        student = db.get(Student, house)
        steps = planning.after(db, student, [A1])
        last = planning.after(db, student, [A2])
    assert [(step["kind"], step["kp_id"]) for step in steps] == [("practise", A1), ("later", A2)]
    assert steps[1]["why"] == "课本上紧接着它"  # 第 1 章学过了，不用提醒
    # 这一章最后一个知识点：后面没有了，只说练熟它。
    assert [(step["kind"], step["kp_id"]) for step in last] == [("practise", A2)]


def test_after_a_practice_a_steady_point_is_not_offered_again_and_later_grades_are_not_pushed(
    container, house
):
    with container.db.session() as db:
        student = db.get(Student, house)
        tried(db, house, A1, times=4, right=4)
        db.scalars(select(StudentKpState).where(StudentKpState.kp_id == A1)).one().tier = 4
        # 八年级才学、要用到它的知识点：这个孩子才七年级，不往前推。
        db.add(
            KnowledgePoint(id="M8-0101", grade=8, name="二元一次方程组", chapter="八年级 第 1 章")
        )
        db.add(KpPrerequisite(kp_id="M8-0101", prerequisite_id=A1))
        db.commit()
        after_practice = planning.after(db, student, [A1], again=False)
        after_help = planning.after(db, student, [A1])
        nothing = planning.after(db, student, ["M9-9999"])
    # 练完一次：练稳了的不再提，只剩课本上紧接着的那一个。
    assert [(step["kind"], step["kp_id"]) for step in after_practice] == [("later", A2)]
    # 解题辅导里一定提：他带着它的问题来的。练得怎么样照实说。
    assert [(step["kind"], step["kp_id"]) for step in after_help] == [
        ("practise", A1),
        ("later", A2),
    ]
    assert (
        after_help[0]["why"]
        == "这道题考的就是它。练过 4 次，做对 4 次，现在从第 4 档练起，做几道就熟了"
    )
    assert all("M8-0101" != step["kp_id"] for step in after_practice + after_help)
    assert nothing == []


def test_from_a_physics_question_the_steps_use_its_own_knowledge_base(container):
    """物理的知识库也录了先后关系：问完一道欧姆定律的题，先补不稳的串并联电路，接着学电阻的测量。"""
    with container.db.session() as db:
        loader.sync(db, loader.read_subject("physics"))
        student = Student(name="陈舟", grade=9, selected_subjects=["physics"])
        db.add(student)
        db.flush()
        tried(db, student.id, "P9-0205", times=3, right=1)
        db.commit()
        steps = planning.after(db, student, ["P9-0302"])
        # 语文的字词积累后面谁也不用它：接着学的，就是同一单元里课本上紧接着的那一个。
        loader.sync(db, loader.read_subject("chinese"))
        words = planning.after(db, student, ["Y9-0101"])
    assert [(step["kind"], step["kp_id"], step["to"]) for step in steps] == [
        ("first", "P9-0205", "practice"),
        ("practise", "P9-0302", "practice"),
        ("later", "P9-0303", "map"),
    ]
    assert steps[0]["name"] == "串联电路和并联电路中电流、电压的特点"
    assert steps[0]["why"] == "做这类题要先会它；练过 3 次，上次没能自己做出来"
    assert steps[2]["name"] == "电阻的测量"
    assert steps[2]["why"].startswith("往后学它，要用到现在这个知识点")
    assert [(step["kind"], step["kp_id"]) for step in words] == [
        ("practise", "Y9-0101"),
        ("later", "Y9-0102"),
    ]
    assert words[1]["why"] == "课本上紧接着它"
