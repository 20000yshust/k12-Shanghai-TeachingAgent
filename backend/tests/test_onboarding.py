# 作者: Niles Yang，商用必究
"""初始化：建档 → 学校讲到哪了 → 录一份做过的卷子 → 起点报告。

进度和能力都从记录里算：家长标了哪几章学过，卷子上每道题的对错。模型按剧本来。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import KnowledgePoint, KpGradeRequirement, Report, Student, StudentKpState
from app.harness import onboarding, progress, student_model
from app.harness.student_model import Attempt
from tests.test_api_practice import App
from tests.test_engine import js
from tests.test_papers import (
    BOX1,
    BOX2,
    STEM2,
    WRONG,
    Rig,
    draft_items,
    enter,
    locate,
    page,
    question,
    tag,
    verify,
)

KP, KP2, KP3 = "M7-01", "M7-02", "M7-03"
KP_NAME = "一元一次方程"
CH1, CH2, CH3 = "第 1 章 一元一次方程", "第 2 章 分数运算", "第 3 章 比和比例"
EARLIER = "M6-0101"
DIAGNOSIS = js(
    {
        "findings": [{"kp_id": KP, "status": "shaky", "evidence": "第 1 题对、第 2 题错"}],
        "focus": [KP],
    }
)
# 读一页两道题。第 1 题学生答 x=2（代码直接比对），第 2 题答 x=5（交给批改员）。
TWO_QUESTIONS = [
    page(question("1", BOX1, answer="x=2"), question("2", BOX2, stem=STEM2, answer="x=5")),
    locate(96, 204),
    tag(KP),
    verify(),
    locate(198, 322),
    tag(KP),
    verify(),
    WRONG,
]


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


@pytest.fixture
def family(container):
    """七年级的两个孩子。本年级三章，六年级还有一章学过的。"""
    with container.db.session() as db:
        elder, younger = Student(name="陈舟", grade=7), Student(name="陈溪", grade=7)
        db.add_all(
            [
                elder,
                younger,
                KnowledgePoint(id=EARLIER, grade=6, name="一元一次方程", chapter="第 6 章 方程"),
                KnowledgePoint(id=KP, grade=7, name=KP_NAME, chapter=CH1, position=1),
                KnowledgePoint(id=KP2, grade=7, name="分数运算", chapter=CH2, position=1),
                KnowledgePoint(id=KP3, grade=7, name="比和比例", chapter=CH3, position=1),
                KpGradeRequirement(kp_id=KP, grade=7, requirement="掌握", tier_cap=4),
            ]
        )
        db.commit()
        return elder.id, younger.id


# ---------- 学校讲到哪了 ----------


def test_the_parent_marks_which_chapters_the_school_has_taught(container, family):
    elder, younger = family
    with container.db.session() as db:
        student = db.get(Student, elder)
        view = onboarding.view(db, student)
        # 刚建档：接下来该说学校讲到哪了。本年级的章按课本顺序列出来，都还没标。
        assert [step["done"] for step in view["steps"]] == [True, False, False, False]
        assert view["steps"][1]["current"] is True and view["inference"] is None
        listed = view["progress"]["chapters"]
        assert [chapter["name"] for chapter in listed] == ["一元一次方程", "分数运算", "比和比例"]
        assert [chapter["state"] for chapter in listed] == ["", "", ""]
        assert progress.taught_kps(db, student) is None  # 没说过就是不知道

        progress.set_progress(db, student, states={CH1: "taught", CH2: "current"})
        db.refresh(student)
        view = onboarding.view(db, student)
    where = view["progress"]
    assert [(c["state"], c["state_word"]) for c in where["chapters"]] == [
        ("taught", "学过了"),
        ("current", "正在学"),
        ("", ""),
    ]
    # 本年级 3 个知识点讲到过 2 个；连以前年级的一起算学过 3 个。
    assert (where["grade_kps"], where["grade_taught_kps"], where["taught_kps"]) == (3, 2, 3)
    assert where["upto_kp_id"] == KP2
    assert [step["done"] for step in view["steps"]] == [True, True, False, False]
    assert view["steps"][2]["current"] is True

    with container.db.session() as db:
        student = db.get(Student, elder)
        # 以前各年级的都算学过；本年级只算标过的章。眼下的重点是正在学的那一章。
        assert progress.taught_kps(db, student) == {EARLIER, KP, KP2}
        assert progress.current_kps(db, student) == [KP2]
        # 另一个孩子没说过，不跟着变。
        assert progress.taught_kps(db, db.get(Student, younger)) is None
        # 认不出的章不收；同时只能有一章“正在学”。
        with pytest.raises(progress.ProgressError, match="不是这个年级的章"):
            progress.set_progress(db, student, states={"第 9 章 不存在": "taught"})
        with pytest.raises(progress.ProgressError, match="只能有一章"):
            progress.set_progress(db, student, states={CH1: "current", CH2: "current"})
        # 状态写得不对的章当没标。
        progress.set_progress(
            db, student, states={CH1: "不知道", CH2: "current"}, note=" 老师跳着讲 "
        )
        row = progress.load(db, student)
        assert row.chapter_states == {CH2: "current"} and row.note == "老师跳着讲"
        assert row.upto_kp_id == KP2
        # 全清掉：本年级一章都没讲，只剩以前年级的。
        progress.set_progress(db, student, states={})
        assert progress.load(db, student).upto_kp_id == ""
        assert progress.taught_kps(db, student) == {EARLIER}


def test_progress_is_set_through_the_api(app: App):
    child = app.child()
    elder = app.child("陈溪")
    url = f"/api/students/{child['id']}"
    view = app.client.get(f"{url}/onboarding").json()
    chapters = view["progress"]["chapters"]
    assert len(chapters) >= 3 and view["progress"]["set"] is False
    assert [step["key"] for step in view["steps"]] == ["profile", "progress", "paper", "report"]

    first, second = chapters[0]["key"], chapters[1]["key"]
    response = app.client.put(
        f"{url}/progress", json={"chapters": {first: "taught", second: "current"}}
    )
    assert response.status_code == 200, response.text
    where = response.json()["progress"]
    assert where["set"] is True
    assert [chapter["state"] for chapter in where["chapters"]][:2] == ["taught", "current"]
    assert where["grade_taught_kps"] == chapters[0]["kp_count"] + chapters[1]["kp_count"]

    unknown = app.client.put(f"{url}/progress", json={"chapters": {"第 99 章": "taught"}})
    assert unknown.status_code == 422 and "不是这个年级的章" in unknown.json()["detail"]
    # 另一个孩子的不受影响；没有的档案是 404。
    other = app.client.get(f"/api/students/{elder['id']}/onboarding").json()
    assert other["progress"]["set"] is False
    assert app.client.get("/api/students/9999/onboarding").status_code == 404


# ---------- 起点：从第几档练起 ----------


def test_a_topic_answered_correctly_on_the_paper_starts_one_tier_up(container, family):
    elder, _ = family
    with container.db.session() as db:
        start = student_model.calibrate(
            db,
            student_id=elder,
            attempts=[
                Attempt(kp_ids=(KP,), tier=4, score=1.0),
                Attempt(kp_ids=(KP2,), tier=3, score=0.0),
            ],
            tier_caps={KP: 4},
        )
        # 全对的知识点：从做对过的最高一档再往上一档，不超过这个年级的最高档（4）。
        # 做错的：从起步档练起。掌握度从起步档起算，再按卷面更新。
        assert start == {KP: 4, KP2: 3}
        rows = {row.kp_id: row for row in db.scalars(select(StudentKpState))}
        assert (rows[KP].tier, rows[KP].attempts, rows[KP].correct) == (4, 1, 1)
        assert rows[KP].rating > 3.5 and rows[KP2].rating < 3.0
        # 没有上限的时候可以一路定到第 5 档；起步档以下不去。
        higher = student_model.calibrate(
            db, student_id=elder, attempts=[Attempt(kp_ids=(KP3,), tier=4, score=1.0)]
        )
        assert higher == {KP3: 5}
        low = student_model.calibrate(
            db, student_id=elder, attempts=[Attempt(kp_ids=(EARLIER,), tier=2, score=1.0)]
        )
        assert low == {EARLIER: student_model.START_TIER}


def test_a_topic_the_child_has_practised_keeps_its_practice_record(container, family):
    elder, _ = family
    with container.db.session() as db:
        student_model.apply_session(
            db,
            student_id=elder,
            attempts=[
                Attempt(kp_ids=(KP,), tier=3, score=1.0),
                Attempt(kp_ids=(KP,), tier=4, score=1.0),
                Attempt(kp_ids=(KP,), tier=5, score=1.0),
            ],
        )
        before = student_model.tier_for(db, student_id=elder, kp_id=KP)
        # 卷子上这个知识点又对了一题：它已经有练习记录，起点由练习记录说了算。
        start = student_model.calibrate(
            db, student_id=elder, attempts=[Attempt(kp_ids=(KP,), tier=3, score=1.0)]
        )
        assert start == {} and student_model.tier_for(db, student_id=elder, kp_id=KP) == before


async def test_the_baseline_report_says_where_each_topic_starts_and_how_far_school_has_got(
    container, family
):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS])
    with container.db.session() as db:
        progress.set_progress(db, db.get(Student, elder), states={CH1: "taught"})
    paper_id, view = await enter(rig, container, elder)
    await rig.engine.confirm_paper(
        paper_id,
        view["confirmation"]["id"],
        status="accepted",
        items=draft_items(view),
        title="七年级数学期中卷",
    )
    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "ready" and view["error"] == ""
    with container.db.session() as db:
        report = db.scalars(select(Report)).one()
        # 学校讲到过本年级 3 个知识点里的 1 个；这个知识点卷面上对一题错一题，从起步档练。
        assert (report.numbers["grade_kps"], report.numbers["grade_taught_kps"]) == (3, 1)
        assert "本年级 3 个知识点，学校讲到过 1 个" in report.narrative
        assert report.conclusions[0]["start_tier"] == 3
        state = db.scalars(select(StudentKpState).where(StudentKpState.kp_id == KP)).one()
        assert (state.tier, state.attempts, state.correct) == (3, 2, 1)
        student = db.get(Student, elder)
        assert student.onboarding_state == "calibrated"
        summary = onboarding.view(db, student)
    assert [step["done"] for step in summary["steps"]] == [True, True, True, True]
    assert summary["report"] == {"id": report.id, "title": "起点报告"}
    assert summary["inference"]["top_tier"] == 3
    assert [entry["kp_id"] for entry in summary["inference"]["ability"]] == [KP]
    assert summary["inference"]["focus"] == [KP]


async def test_without_the_progress_the_baseline_report_leaves_the_school_part_out(
    container, family
):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS])
    paper_id, view = await enter(rig, container, elder)
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )
    with container.db.session() as db:
        report = db.scalars(select(Report)).one()
        assert "grade_kps" not in report.numbers and "学校" not in report.narrative
        # 家长没说过讲到哪了：向导的第二步还是没做。
        summary = onboarding.view(db, db.get(Student, elder))
    assert [step["done"] for step in summary["steps"]] == [True, False, True, True]


async def test_a_blank_paper_does_not_count_as_the_paper_step(container, family):
    elder, _ = family
    rig = Rig(container, [page(question("1", BOX1)), locate(96, 204), tag(KP), verify()])
    paper_id, view = await enter(rig, container, elder)
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )
    with container.db.session() as db:
        summary = onboarding.view(db, db.get(Student, elder))
    assert summary["paper"] == {"id": paper_id, "title": "六年级数学期中卷", "status": "ready"}
    assert [step["done"] for step in summary["steps"]] == [True, False, False, False]


def test_finishing_marks_the_child_as_up_and_running(app: App):
    child = app.child()
    url = f"/api/students/{child['id']}"
    # 没定位过起点，点了“做完了”也不算正常在用。
    app.client.post(f"{url}/onboarding/finish")
    assert app.client.get(url).json()["onboarding_state"] == "created"
    with app.container.db.session() as db:
        db.get(Student, child["id"]).onboarding_state = "calibrated"
        db.commit()
    response = app.client.post(f"{url}/onboarding/finish")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "active"
    assert app.client.get(url).json()["onboarding_state"] == "active"
