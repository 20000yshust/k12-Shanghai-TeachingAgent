# 作者: Niles Yang，商用必究
"""一个孩子学好几科：今日、周计划、复习、补漏诊断、起点报告、家长总览，各科分开算，也合在一起看。

模型按剧本来。
"""

from __future__ import annotations

import logging
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import dates
from app.db.models import (
    ExtensionItem,
    KnowledgePoint,
    Mistake,
    Report,
    SessionStatus,
    Student,
    StudentKpState,
)
from app.harness import (
    mistakes,
    onboarding,
    papers,
    parent,
    planning,
    progress,
    store,
    subjects,
)
from app.kb import loader
from app.main import build_app
from app.packs import load_subject_pack
from tests.conftest import make_settings
from tests.test_api_practice import KP, App
from tests.test_engine import js
from tests.test_reviews import A1, A2, B1, CH1, CH2

P_CH1, P_CH2 = "第 1 章 声", "第 2 章 光"
P1, P3, P2 = "P8-0101", "P8-0102", "P8-0201"  # 声音的产生、声音的特性、光的反射

PHYSICS_FILE = """
subject: physics
region: 测试
grades:
  - grade: 8
    name: 八年级
    chapters:
      - number: 1
        name: 声
        points:
          - { id: P8-0101, name: 声音的产生 }
  - grade: 9
    name: 九年级
    chapters:
      - number: 1
        name: 压力压强
        points:
          - { id: P9-0101, name: 压力 }
"""


def maths_points() -> list[KnowledgePoint]:
    """八年级数学三章各一个知识点（前两章学校讲过）。"""
    return [
        KnowledgePoint(id=A1, grade=8, name="一元一次方程", chapter=CH1, position=1),
        KnowledgePoint(id=A2, grade=8, name="一元一次方程的应用", chapter=CH1, position=2),
        KnowledgePoint(id=B1, grade=8, name="分数运算", chapter=CH2, position=1),
    ]


def physics_points() -> list[KnowledgePoint]:
    """八年级物理两章三个知识点（都讲过）。"""
    return [
        KnowledgePoint(
            id=P1, grade=8, subject="physics", name="声音的产生", chapter=P_CH1, position=1
        ),
        KnowledgePoint(
            id=P3, grade=8, subject="physics", name="声音的特性", chapter=P_CH1, position=2
        ),
        KnowledgePoint(
            id=P2, grade=8, subject="physics", name="光的反射", chapter=P_CH2, position=1
        ),
    ]


@pytest.fixture
def learner(container) -> int:
    """八年级的孩子，学数学和物理，两科都标了进度：第 1 章学过、第 2 章正在学。"""
    with container.db.session() as db:
        student = Student(name="周远", grade=8, selected_subjects=["math", "physics"])
        db.add_all([student, *maths_points(), *physics_points()])
        db.commit()
        progress.set_progress(db, student, subject="math", states={CH1: "taught", CH2: "current"})
        progress.set_progress(
            db, student, subject="physics", states={P_CH1: "taught", P_CH2: "current"}
        )
        return student.id


def wrong(container, student_id: int, number: int, kp_id: str, subject: str) -> int:
    """昨天记下的一道错题：第一次复习今天到期。"""
    with container.db.session() as db:
        row = mistakes.add(
            db,
            student_id=student_id,
            source="paper_item",
            source_id=number,
            origin=f"卷子《期中卷》第 {number} 题",
            stem="做题",
            subject=subject,
            kp_ids=[kp_id],
            today=dates.add_days(dates.today(), -1),
        )
        db.commit()
        return row.id


def diagnosed_both(container, student_id: int) -> None:
    """两科几天前都做过补漏诊断：排计划时不用再排。"""
    with container.db.session() as db:
        for subject in ("math", "physics"):
            db.add(Report(student_id=student_id, subject=subject, kind="gap", title="补漏诊断"))
        db.commit()


def reviewed(db, student_id: int, subject: str):
    """一次已经结束的复习会话，复习的是这一科的错题。"""
    session = store.create_session(db, student_id=student_id, mode="review", subject=subject)
    session.status = SessionStatus.ENDED
    session.ended_at = dates.now_utc()
    session.elapsed_seconds = 300
    db.commit()
    return session


# ---------- 今日 ----------


def test_practice_takes_turns_between_the_subjects_a_child_learns(container, learner):
    physics = load_subject_pack("physics")
    third, saved = physics.difficulty_tiers[2], physics.difficulty_tiers[2].name
    third.name = "物理综合应用"  # 和数学区别开：看条目是不是跟着知识点所属的学科包走
    try:
        with container.db.session() as db:
            student = db.get(Student, learner)
            assert subjects.of_student(db, student) == ["math", "physics"]
            plan = planning.plan(db, student, minutes=60)
    finally:
        third.name = saved
    # 各科轮着取一个：数学一个、物理一个，再数学一个……
    assert [(entry["subject"], entry["kp_id"]) for entry in plan["entries"]] == [
        ("math", B1),
        ("physics", P2),
        ("math", A2),
        ("physics", P3),
    ]
    assert plan["entries"][1]["title"] == "练光的反射"
    # 档位的名字照这个知识点所属的学科包说。
    assert (plan["entries"][0]["tier_name"], plan["entries"][1]["tier_name"]) == (
        "综合应用",
        "物理综合应用",
    )
    assert (plan["needs_progress"], plan["note"], plan["progress_missing"]) == (False, "", [])


def test_the_subject_in_front_changes_from_day_to_day(container, learner):
    diagnosed_both(container, learner)
    with container.db.session() as db:
        student = db.get(Student, learner)
        today = dates.today()
        layouts = [
            planning.layout(db, student, dates.add_days(today, offset))["entries"]
            for offset in (0, 1)
        ]
    leads = [
        next(entry["kp_id"] for entry in entries if entry["kind"] == "practice")
        for entries in layouts
    ]
    assert leads in ([B1, P2], [P2, B1])  # 今天哪一科打头，明天换另一科


def test_when_only_one_subject_has_marked_its_progress_the_note_names_it(container, learner):
    with container.db.session() as db:
        student = db.get(Student, learner)
        db.delete(progress.load(db, student, subject="physics"))
        db.commit()
        plan = planning.plan(db, student, minutes=60)
    # 物理没标讲到哪了：不排没练过的物理；提示里说的是物理，不是笼统的“学校”。
    assert [entry["subject"] for entry in plan["entries"]] == ["math"] * 3
    assert (plan["needs_progress"], plan["progress_missing"]) == (True, ["physics"])
    assert plan["note"] == "还不知道学校物理讲到哪了。标一下讲到哪几章，这里才会推荐正在学的内容。"


def test_reviews_are_one_entry_per_subject_and_ticked_on_their_own(container, learner):
    wrong(container, learner, 1, A2, "math")
    physics_mistake = wrong(container, learner, 2, P1, "physics")
    with container.db.session() as db:
        student = db.get(Student, learner)
        plan = planning.ensure_day(db, student)
        reviews = {entry["subject"]: entry for entry in plan.entries if entry["kind"] == "review"}
        assert {subject: entry["count"] for subject, entry in reviews.items()} == {
            "math": 1,
            "physics": 1,
        }
        settled = planning.settle_session(db, reviewed(db, learner, "physics"))
        reviews = {
            entry["subject"]: entry for entry in settled.entries if entry["kind"] == "review"
        }
        assert reviews["physics"]["session_ids"] and not reviews["math"]["session_ids"]
        # 物理的错题收起来了：物理的复习算做完，数学那条还在。
        mistakes.retire(db, db.get(Mistake, physics_mistake), note="读错了")
        again = planning.settle_session(db, reviewed(db, learner, "physics"))
        reviews = {entry["subject"]: entry for entry in again.entries if entry["kind"] == "review"}
        assert (reviews["physics"]["done"], reviews["math"]["done"]) == (True, False)
        view = planning.day_view(db, student, again)
    assert {entry["subject"]: entry["subject_name"] for entry in view["entries"]} == {
        "math": "数学",
        "physics": "物理",
    }


# ---------- 周计划 ----------


def test_the_week_keeps_each_subject_apart_and_says_which_is_which(container, learner):
    wrong(container, learner, 1, A2, "math")
    wrong(container, learner, 2, P1, "physics")
    monday = dates.week_start(dates.today())
    with container.db.session() as db:
        student = db.get(Student, learner)
        draft = planning.draft_week(db, student, monday, today=monday)
    sessions = draft["sessions"]
    # 复习一科一条，都在到期的那天（错题是昨天记的，今天到期）；两科各排一次补漏诊断，不在同一天。
    due_day = dates.today().isoformat()
    assert [(s["day"], s["subject"]) for s in sessions if s["kind"] == "review"] == [
        (due_day, "math"),
        (due_day, "physics"),
    ]
    gaps = [s for s in sessions if s["kind"] == "diagnose"]
    assert sorted(s["subject"] for s in gaps) == ["math", "physics"]
    assert len({s["day"] for s in gaps}) == 2
    practices = [s for s in sessions if s["kind"] == "practice"]
    assert [(s["subject"], s["kp_id"]) for s in practices] == [
        ("math", B1),
        ("physics", P2),
        ("math", A2),
        ("physics", P3),
        ("math", A1),
    ]
    # 这一周练的不止一科：目标里写上是哪一科的。
    assert draft["goal"] == (
        "复习 2 道到期的错题；6 个知识点补漏诊断；"
        "数学·分数运算、物理·光的反射、数学·一元一次方程的应用、物理·声音的特性、数学·一元一次方程"
    )


def test_moving_the_reviews_moves_every_subject_and_says_what_did_not_move():
    monday = dates.week_start(dates.today())
    thursday, friday = (dates.add_days(monday, offset) for offset in (3, 4))
    rule = planning.PlanRule(
        today=monday,
        days=tuple(planning.week_days(monday)),
        limit=60,
        shortest=15,
        longest=20,
        topics={},
        reasons={},
    )

    def review(day, subject) -> dict:
        return {
            "day": day.isoformat(),
            "kind": "review",
            "subject": subject,
            "count": 1,
            "minutes": 4,
            "kp_id": "",
            "kp_ids": [],
        }

    def where(sessions) -> list[tuple[str, str]]:
        return sorted((session["subject"], session["day"]) for session in sessions)

    # 没说是哪一科的复习：那天有几科，就几科一起挪。
    applied = planning.apply_changes(
        [review(monday, "math"), review(monday, "physics")],
        [{"op": "move", "kind": "review", "day": "周一", "to": "周四"}],
        rule,
    )
    assert applied.refused == []
    assert where(applied.sessions) == [
        ("math", thursday.isoformat()),
        ("physics", thursday.isoformat()),
    ]
    # 只挪一科：说清楚是哪一科，另一科不动。
    applied = planning.apply_changes(
        [review(monday, "math"), review(monday, "physics")],
        [{"op": "move", "kind": "review", "subject": "physics", "to": "周五"}],
        rule,
    )
    assert where(applied.sessions) == [
        ("math", monday.isoformat()),
        ("physics", friday.isoformat()),
    ]
    # 目标那天已经有一科的复习：那一科挪不了，另一科照挪，话里带一句。
    applied = planning.apply_changes(
        [review(monday, "math"), review(monday, "physics"), review(friday, "physics")],
        [{"op": "move", "kind": "review", "day": "周一", "to": "周五"}],
        rule,
    )
    assert where(applied.sessions) == [
        ("math", friday.isoformat()),
        ("physics", monday.isoformat()),
        ("physics", friday.isoformat()),
    ]
    assert applied.notes == [
        "周一的错题复习挪到了周五；物理的复习没挪：周五已经有这一科的错题复习了"
    ]


# ---------- 初始化、起点报告、家长总览 ----------


def test_setup_is_tracked_for_each_subject_and_summed_up_for_the_parent(container, learner):
    with container.db.session() as db:
        student = db.get(Student, learner)
        maths = onboarding.view(db, student)
        assert (maths["subject"], maths["subject_name"], maths["progress"]["subject"]) == (
            "math",
            "数学",
            "math",
        )
        physics = onboarding.view(db, student, subject="physics")
        assert (physics["subject"], physics["progress"]["chapters"][0]["state"]) == (
            "physics",
            "taught",
        )
        assert [
            (row["id"], row["progress"], row["paper"], row["report"]) for row in maths["subjects"]
        ] == [("math", True, False, False), ("physics", True, False, False)]
        # 数学有了起点报告：只算数学做完了这一步。物理的第一份卷子照样会写起点报告。
        db.add(Report(student_id=learner, subject="math", kind="baseline", title="起点报告"))
        db.commit()
        assert papers._has_report(db, learner, "baseline", subject="math") is True
        assert papers._has_report(db, learner, "baseline", subject="physics") is False
        assert onboarding.view(db, student, subject="math")["steps"][3]["done"] is True
        assert onboarding.view(db, student, subject="physics")["steps"][3]["done"] is False
        # 下一步：排在前面的那一科还差什么就是什么，话里带上是哪一科。
        assert onboarding.summary(db, student) == {
            "done": 4,
            "next": "数学：录一份做过的卷子",
            "next_subject": "math",
        }
        assert parent.overview(db)["children"][0]["setup"] == {
            "done": 4,
            "next": "数学：录一份做过的卷子",
            "next_subject": "math",
        }
        with pytest.raises(ValueError, match="不学这一科"):
            onboarding.view(db, student, subject="chemistry")
        # 有记录的知识点按科列：只列得出这一科的。
        db.add(StudentKpState(student_id=learner, kp_id="P8-0101", tier=3, attempts=2, correct=1))
        db.commit()
        assert [row["kp_id"] for row in onboarding.ability(db, student, subject="physics")] == [
            "P8-0101"
        ]
        assert onboarding.ability(db, student, subject="math") == []
        assert [row["kp_id"] for row in onboarding.ability(db, student)] == ["P8-0101"]
        # 起点报告那一步列的也只是这一科的。
        db.add(Report(student_id=learner, subject="physics", kind="baseline", title="起点报告"))
        db.commit()
        physics = onboarding.view(db, student, subject="physics")
        assert [row["kp_id"] for row in physics["inference"]["ability"]] == ["P8-0101"]
        # 正在学的那一章也是物理的：夹具里物理第 2 章“光”正在学。
        assert (physics["inference"]["top_tier"], physics["inference"]["current"]) == (3, ["光"])
        assert onboarding.view(db, student)["inference"]["ability"] == []


# ---------- 接口 ----------


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


def with_physics(app) -> None:
    with app.container.db.session() as db:
        db.add_all(physics_points())
        db.commit()


def test_the_interface_is_told_which_subjects_a_child_learns(app):
    with_physics(app)
    boot = app.client.get("/api/meta/boot").json()
    assert [
        (subject["id"], subject["name"], subject["grades"]) for subject in boot["subjects"]
    ] == [
        ("math", "数学", [6, 7, 8, 9, 10, 11, 12]),
        ("chinese", "语文", []),
        ("english", "英语", []),
        ("physics", "物理", [8]),
        ("chemistry", "化学", []),
        ("biology", "生命科学", []),
        ("geography", "地理", []),
        ("history", "历史", []),
        ("politics", "思想政治", []),
    ]  # 按“语数英理化生地史政”的次序；还没有知识库的学科，年级是空的。
    younger = app.child("陈溪", grade=6)
    elder = app.child("陈舟", grade=8)
    # 六年级：语数英和地史政；八年级：加上理化生。知识库还没载入的学科，也照数据文件算开课了。
    assert (younger["subjects"], elder["subjects"]) == (
        ["math", "chinese", "english", "geography", "history", "politics"],
        [
            "math",
            "chinese",
            "english",
            "physics",
            "chemistry",
            "biology",
            "geography",
            "history",
            "politics",
        ],
    )
    refused = app.client.get(
        f"/api/students/{younger['id']}/onboarding", params={"subject": "physics"}
    )
    assert refused.status_code == 422 and "不学这一科" in refused.json()["detail"]
    # 档案里选了的，照选的次序，没开课的也留着。
    picked = app.client.patch(
        f"/api/students/{younger['id']}", json={"selected_subjects": ["physics", "math"]}
    ).json()
    assert picked["selected_subjects"] == picked["subjects"] == ["physics", "math"]
    chosen = app.client.get(
        f"/api/students/{younger['id']}/onboarding", params={"subject": "physics"}
    )
    assert chosen.status_code == 200 and chosen.json()["subject"] == "physics"

    response = app.client.get(f"/api/students/{elder['id']}/roadmap", params={"subject": "physics"})
    assert response.status_code == 200, response.text
    body = response.json()
    # 物理八年级才开始：以前各年级一栏都不列。
    assert (body["subject"], body["earlier_grades"], len(body["chapters"])) == ("physics", [], 2)
    # 不说学科：孩子学的第一科。
    assert app.client.get(f"/api/students/{elder['id']}/roadmap").json()["subject"] == "math"

    setup = app.client.get(f"/api/students/{elder['id']}/onboarding", params={"subject": "physics"})
    assert setup.status_code == 200 and setup.json()["subject"] == "physics"
    assert app.client.get(f"/api/students/{elder['id']}/onboarding").json()["subject"] == "math"
    today = app.client.get(f"/api/students/{elder['id']}/today").json()
    # 一科都还没标：九科都等着标。
    assert today["progress_missing"] == [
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
    assert today["needs_progress"] is True


def test_the_mistake_book_can_be_looked_at_one_subject_at_a_time(app):
    child = app.child("陈舟", grade=8)
    with_physics(app)
    with app.container.db.session() as db:
        for number, (kp_id, subject) in enumerate(((KP, "math"), (P1, "physics")), start=1):
            mistakes.add(
                db,
                student_id=child["id"],
                source="paper_item",
                source_id=number,
                origin=f"第 {number} 题",
                stem="做题",
                subject=subject,
                kp_ids=[kp_id],
            )
        db.commit()
    page = app.client.get("/api/mistakes", params={"student_id": child["id"]}).json()
    assert [(row["subject"], row["subject_name"]) for row in page["rows"]] == [
        ("physics", "物理"),
        ("math", "数学"),
    ]
    physics = app.client.get(
        "/api/mistakes", params={"student_id": child["id"], "subject": "physics"}
    ).json()
    assert [row["kp_names"] for row in physics["rows"]] == [["声音的产生"]]
    # 几个数、接下来哪几天有复习，也只说这一科：一科一本，对得上页面上的清单。
    assert physics["counts"]["open"] == 1
    assert [slot["count"] for slot in physics["upcoming"]] == [1]
    whole = app.client.get("/api/mistakes", params={"student_id": child["id"]}).json()
    assert whole["counts"]["open"] == 2 and [slot["count"] for slot in whole["upcoming"]] == [2]


def test_a_material_belongs_to_one_subject_and_its_digest_only_sees_that_subject(app):
    with_physics(app)
    app.client.post("/api/extensions/sites", json={"host": "phys.example"})

    def register(path: str, **fields):
        return app.client.post(
            "/api/extensions/items", json={"url": f"https://phys.example/{path}", **fields}
        )

    sound = register("sound", title="声音是怎么来的", kp_ids=[P1], text="声音由振动产生。")
    assert sound.status_code == 201, sound.text
    assert (sound.json()["subject"], sound.json()["subject_name"]) == ("physics", "物理")
    # 没说是哪一科、也没挂知识点的，算数学的。
    plain = register("pi", title="圆周率", text="圆周率是圆的周长和直径的比。")
    assert plain.status_code == 201 and plain.json()["subject"] == "math"
    # 没有这个学科的不收，改也改不过去。
    assert register("story", title="随手记", subject="nowhere").status_code == 409
    changed = app.client.patch(
        f"/api/extensions/items/{plain.json()['id']}", json={"subject": "nowhere"}
    )
    assert changed.status_code == 409 and "没有这个学科" in changed.json()["detail"]
    renamed = app.client.patch(
        f"/api/extensions/items/{plain.json()['id']}", json={"subject": "physics"}
    )
    assert renamed.status_code == 200 and renamed.json()["subject"] == "physics"
    # 写摘要时给推荐员看的知识点清单里只有登记的那一科的：数学的知识点挂不上去。
    app.script(js({"summary": "讲声音是振动产生的。", "kp_ids": [KP, P1], "kind": "Article"}))
    done = app.client.post(f"/api/extensions/items/{sound.json()['id']}/digest").json()
    assert done["kp_ids"] == [P1]
    prompt = "\n".join(str(message["content"]) for message in app.provider.seen[-1])
    assert P1 in prompt and "声音的产生" in prompt and KP not in prompt
    assert "一元一次方程及其解法" not in prompt
    with app.container.db.session() as db:
        assert db.get(ExtensionItem, sound.json()["id"]).subject == "physics"


# ---------- 启动时载入新学科 ----------


def test_a_subject_installed_later_gets_its_knowledge_base_when_the_app_starts(
    tmp_path, monkeypatch
):
    """新装了一个学科包：应用启动时自动把它的知识库载进来，家长不用再去手动载入。"""
    data = tmp_path / "kb"
    shutil.copytree(loader.DATA_DIR / "math", data / "math")
    (data / "physics").mkdir()
    (data / "physics" / "test.yaml").write_text(PHYSICS_FILE, encoding="utf-8")
    monkeypatch.setattr(loader, "DATA_DIR", data)
    settings = make_settings(tmp_path)
    settings.autoload_kb = True
    with TestClient(build_app(settings)) as client:
        boot = client.get("/api/meta/boot").json()
        assert {subject["id"]: subject["grades"] for subject in boot["subjects"]} == {
            "math": [6, 7, 8, 9, 10, 11, 12],
            "physics": [8, 9],
            "chinese": [],
            "english": [],
            "chemistry": [],
            "biology": [],
            "geography": [],
            "history": [],
            "politics": [],
        }
    # 再启动一次：载过的原样留着，不会重复建。
    with TestClient(build_app(settings)) as client:
        again = client.get("/api/meta/boot").json()["subjects"]
        assert {subject["id"]: subject["grades"] for subject in again}["physics"] == [8, 9]


def test_a_changed_data_file_is_reloaded_the_next_time_the_app_starts(tmp_path, monkeypatch):
    """升级应用带来了改过的知识库：下次启动自动重新载入，家长不用手动去点。
    家长校对过的照旧；文件里删掉的知识点退场；文件没改的学科不动；再启动一次什么都不用载。"""
    data = tmp_path / "kb"
    shutil.copytree(loader.DATA_DIR / "math", data / "math")
    (data / "physics").mkdir()
    physics = data / "physics" / "test.yaml"
    made = "          - { id: P8-0101, name: 声音的产生 }\n"
    physics.write_text(
        PHYSICS_FILE.replace(made, made + "          - { id: P8-0102, name: 声音的特性 }\n"),
        encoding="utf-8",
    )
    monkeypatch.setattr(loader, "DATA_DIR", data)
    settings = make_settings(tmp_path)
    settings.autoload_kb = True
    with TestClient(build_app(settings)) as client:
        assert len(client.get("/api/kb/kps", params={"limit": 300}).json()) == 230
        corrected = client.patch("/api/kb/kps/P8-0101", json={"name": "家长核对过的名字"})
        assert corrected.status_code == 200
    # 新版本的数据文件：八年级少了一个知识点、多了一个，九年级多了一章。
    physics.write_text(
        physics.read_text(encoding="utf-8")
        .replace("{ id: P8-0102, name: 声音的特性 }", "{ id: P8-0103, name: 声音的利用 }")
        .replace(
            "          - { id: P9-0101, name: 压力 }\n",
            "          - { id: P9-0101, name: 压力 }\n"
            "      - number: 2\n"
            "        name: 浮力\n"
            "        points:\n"
            "          - { id: P9-0201, name: 浮力 }\n",
        ),
        encoding="utf-8",
    )
    with TestClient(build_app(settings)) as client:
        ninth = next(
            grade
            for grade in client.get("/api/kb/tree", params={"subject": "physics"}).json()
            if grade["grade"] == 9
        )
        assert [chapter["label"] for chapter in ninth["chapters"]] == [
            "第 1 章 压力压强",
            "第 2 章 浮力",
        ]
        eighth = next(
            grade
            for grade in client.get("/api/kb/tree", params={"subject": "physics"}).json()
            if grade["grade"] == 8
        )
        points = {
            point["id"]: point["name"]
            for chapter in eighth["chapters"]
            for point in chapter["points"]
        }
        assert points == {"P8-0101": "家长核对过的名字", "P8-0103": "声音的利用"}
        # 数学的数据文件没改：原样留着。
        assert len(client.get("/api/kb/kps", params={"limit": 300}).json()) == 230
        with client.app.state.container.db.session() as db:
            # 再对一遍：没有改过，什么都不用载入。
            assert subjects.sync_at_start(db) == {}


def test_a_subject_whose_ids_clash_with_what_is_already_there_is_not_loaded(
    container, monkeypatch, caplog, tmp_path
):
    data = tmp_path / "kb"
    (data / "physics").mkdir(parents=True)
    (data / "physics" / "test.yaml").write_text(PHYSICS_FILE, encoding="utf-8")
    monkeypatch.setattr(loader, "DATA_DIR", data)
    with container.db.session() as db:
        db.add(KnowledgePoint(id=P1, grade=8, subject="politics", name="已有的", chapter="第 1 章"))
        db.commit()
    with caplog.at_level(logging.WARNING):
        with container.db.session() as db:
            assert subjects.sync_at_start(db) == {}
    assert "撞了" in caplog.text
    with container.db.session() as db:
        found = db.scalar(select(KnowledgePoint.id).where(KnowledgePoint.subject == "physics"))
    assert found is None


def test_a_subject_whose_knowledge_base_is_not_loaded_still_starts_from_its_data_file(
    container,
):
    """知识库还没载入的学科，几年级开课看它的数据文件：孩子的档案里不会少了这一科。"""
    with container.db.session() as db:
        assert subjects.first_grade("physics") == subjects.first_grade("chemistry") == 8
        assert subjects.first_grade("math") == subjects.first_grade("chinese") == 6
        assert subjects.first_grade("nowhere") is None
        # 库里一个知识点都没有：各科都照数据文件算。
        assert subjects.of_grade(db, 7) == [
            "math",
            "chinese",
            "english",
            "geography",
            "history",
            "politics",
        ]
        assert subjects.of_grade(db, 8) == [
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
        assert subjects.started(db, "physics", 8) and not subjects.started(db, "physics", 7)
