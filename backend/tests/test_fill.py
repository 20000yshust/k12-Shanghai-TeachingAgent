# 作者: Niles Yang，商用必究
"""自己出的练习卷做完，一键回填成一份卷子；主观题按采分点批、改一稿升格；模拟卷照整个学段；
失分结构账；画像拆成覆盖率、深度、保鲜度。模型按剧本来。"""

from __future__ import annotations

import time

from sqlalchemy import select

from app.db.models import Mistake, Paper, PaperItem, Student, StudentKpState
from app.harness import exams, profile, student_model
from app.llm.usage import utcnow
from tests.test_api_practice import App
from tests.test_engine import DRAFT, VERIFY, js
from tests.test_papers import DIAGNOSIS, INSIGHT
from tests.test_worksheets import KP, OTHER, REVIEW_PASS, answer, wait_sheet

RUBRIC_FIRST = js(
    {
        "points": [
            {"point": "写出本文的中心论点", "got": True, "value": 6},
            {"point": "举出一个恰当的事例", "got": False, "note": "例子和论点对不上", "value": 2},
            {"point": "结尾回扣论点", "got": False, "note": "结尾没有收", "value": 2},
        ],
        "score_got": 6,
        "advice": "先把例子换成能撑住论点的，再补一句结尾。",
    }
)
RUBRIC_SECOND = js(
    {
        "points": [
            {"point": "写出本文的中心论点", "got": True, "value": 8},
            {"point": "举出一个恰当的事例", "got": True, "value": 1},
            {"point": "结尾回扣论点", "got": False, "note": "结尾还是没有收", "value": 1},
            {"point": "", "got": True},
        ],
        # 报了 15 分：总分由程序照拿到的采分点加出来，是 9 分，超不过满分。
        "score_got": 15,
        "advice": "结尾再补一句。",
    }
)


def wait_paper(app: App, paper_id: int, timeout: float = 6.0) -> dict:
    deadline = time.time() + timeout
    while True:
        view = app.client.get(f"/api/papers/{paper_id}").json()
        if view["paper"]["status"] not in ("importing", "confirming") or time.time() > deadline:
            return view
        time.sleep(0.02)


def test_a_finished_sheet_can_be_filled_in_and_becomes_a_paper(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, VERIFY, DRAFT, VERIFY, DIAGNOSIS, INSIGHT)
    child = app.child("陈舟", grade=6)
    opened = app.client.post(
        "/api/worksheets", json={"student_id": child["id"], "kp_ids": [KP, OTHER]}
    )
    sheet = wait_sheet(app, opened.json()["id"])
    assert sheet["status"] == "ready"

    # 还没出完的卷子回填不了；一道都不填也回填不了。
    app.script()
    filled = app.client.post(
        f"/api/worksheets/{sheet['id']}/fill",
        json={
            "items": [
                {"at": 1, "mark": "correct"},
                {"at": 2, "mark": "wrong", "error_type": "concept"},
            ],
            "minutes": 18,
            "exam_date": "2026-12-15",
        },
    )
    assert filled.status_code == 202, filled.text
    paper_id = filled.json()["paper"]["id"]
    view = wait_paper(app, paper_id)
    paper = view["paper"]
    assert paper["status"] == "ready" and paper["worksheet_id"] == sheet["id"]
    assert (paper["minutes_taken"], paper["exam_date"]) == (18, "2026-12-15")
    items = view["items"]
    assert [(item["number"], item["mark"]) for item in items] == [("1", "correct"), ("2", "wrong")]
    assert items[0]["stem"] == "解方程 $3x+1=7$" and items[0]["solution_steps"]
    # 手滑又交了一遍：一张练习卷只录一份卷子；练习卷的页面上也指得到它。
    again = app.client.post(
        f"/api/worksheets/{sheet['id']}/fill", json={"items": [{"at": 1, "mark": "correct"}]}
    )
    assert again.status_code == 409 and "已经回填过了" in again.json()["detail"]
    assert app.client.get(f"/api/worksheets/{sheet['id']}").json()["paper_id"] == paper_id
    # 和拍来的卷子一样：做错的进错题本，两道都记进学生模型，报告也写了。
    with app.container.db.session() as db:
        kept = db.scalars(select(Mistake).where(Mistake.student_id == child["id"])).all()
        assert len(kept) == 1 and kept[0].error_type == "concept"
        assert kept[0].origin.startswith("卷子《薄弱点练习卷：") and kept[0].origin.endswith(
            "第 2 题"
        )
        states = {
            row.kp_id: row
            for row in db.scalars(
                select(StudentKpState).where(StudentKpState.student_id == child["id"])
            ).all()
        }
        assert (states[OTHER].attempts, states[OTHER].correct) == (1, 0)
        assert (states[KP].attempts, states[KP].correct) == (1, 1)
        assert db.get(Paper, paper_id).status == "ready"
    app.close()


def test_a_subjective_answer_is_graded_by_rubric_points_and_a_second_draft_lifts_it(tmp_path):
    app = App(tmp_path)
    app.script(
        answer("(1) B；(2) It is cheap."), REVIEW_PASS, RUBRIC_FIRST, DIAGNOSIS, RUBRIC_SECOND
    )
    child = app.child("陈舟", grade=6)
    opened = app.client.post(
        "/api/worksheets",
        json={"student_id": child["id"], "subject": "english", "qtypes": {"reading": 1}},
    )
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])
    assert sheet["status"] == "ready" and sheet["ok"] == 1
    filled = app.client.post(
        f"/api/worksheets/{sheet['id']}/fill",
        json={"items": [{"at": 1, "answer_text": "(1) A；(2) It's cheap. Because..."}]},
    )
    assert filled.status_code == 202, filled.text
    view = wait_paper(app, filled.json()["paper"]["id"])
    item = view["items"][0]
    rubric = item["rubric"]
    # 采分点逐条摆着：哪条拿到、哪条没拿到、先改哪一处；分数和对错照它来。
    assert [(point["point"], point["got"], point["value"]) for point in rubric["points"]] == [
        ("写出本文的中心论点", True, 6.0),
        ("举出一个恰当的事例", False, 2.0),
        ("结尾回扣论点", False, 2.0),
    ]
    assert (rubric["score_full"], rubric["score_got"], rubric["advice"]) == (
        10.0,
        6.0,
        "先把例子换成能撑住论点的，再补一句结尾。",
    )
    assert (item["mark"], item["score_got"], item["score_full"]) == ("partial", 6.0, 10.0)
    assert len(rubric["drafts"]) == 1
    asked = app.provider.seen[2][-1]["content"]
    assert "满分" in asked and "10 分" in asked and "It's cheap" in asked

    # 升格：改了第二稿再交，按采分点再批一遍，两稿都留着；分取高的那次（报的分和采分点对不上
    # 就照采分点重算，空白的采分点去掉）。
    revised = app.client.post(
        f"/api/papers/{view['paper']['id']}/items/{item['id']}/revise",
        json={"text": "(1) A；(2) It's cheap. For example... So I think..."},
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["ok"] is True
    after = wait_paper(app, view["paper"]["id"])["items"][0]
    rubric = after["rubric"]
    assert [draft["score_got"] for draft in rubric["drafts"]] == [6.0, 9.0]
    assert [point["point"] for point in rubric["points"]] == [
        "写出本文的中心论点",
        "举出一个恰当的事例",
        "结尾回扣论点",
    ]
    assert (after["score_got"], after["mark"]) == (9.0, "correct")
    assert after["student_answer"].startswith("(1) A；(2) It's cheap. For example")
    # 不是按采分点批过的题，做不了升格。
    with app.container.db.session() as db:
        row = db.get(PaperItem, item["id"])
        row.grading = None
        db.commit()
    refused = app.client.post(
        f"/api/papers/{view['paper']['id']}/items/{item['id']}/revise", json={"text": "再改一稿"}
    )
    assert refused.status_code == 409 and "做不了升格" in refused.json()["detail"]
    app.close()


def test_the_rubric_total_is_the_sum_of_the_points_taken():
    from app.agents.schemas import RubricGrade, RubricPoint
    from app.harness import guards

    def grade(*rows: tuple[str, bool, float], score: float) -> RubricGrade:
        return RubricGrade(
            points=[RubricPoint(point=name, got=got, value=value) for name, got, value in rows],
            score_got=score,
        )

    def rules(verdict) -> list[str]:
        return [change.rule for change in verdict.changes]

    # 报的总分和采分点对不上：不采信它报的数，照拿到的采分点加出来。
    verdict = guards.check_rubric(
        grade(("甲", True, 6), ("乙", False, 2), ("丙", True, 2), score=9), 10
    )
    assert verdict.result.score_got == 8.0 and rules(verdict) == ["rubric_score"]
    # 各条分值加起来不是满分：按比例折算成满分。
    verdict = guards.check_rubric(grade(("甲", True, 3), ("乙", False, 1), score=7.5), 10)
    assert [point.value for point in verdict.result.points] == [7.5, 2.5]
    assert verdict.result.score_got == 7.5 and rules(verdict) == ["rubric_values"]
    # 没给分值：每条一样重。
    verdict = guards.check_rubric(
        grade(("甲", True, 0), ("乙", False, 0), ("丙", True, 0), ("丁", False, 0), score=9), 10
    )
    assert verdict.result.score_got == 5.0 and rules(verdict) == ["rubric_score"]
    # 都拿到了就是满分：报得再高也超不过去。
    verdict = guards.check_rubric(grade(("甲", True, 20), score=20), 10)
    assert verdict.result.score_got == 10.0
    assert rules(verdict) == ["rubric_values", "rubric_score"]
    # 对得上的照原样，不记一笔。
    verdict = guards.check_rubric(grade(("甲", True, 6), ("乙", False, 4), score=6), 10)
    assert verdict.result.score_got == 6.0 and rules(verdict) == []


def test_a_rubric_that_could_not_be_done_leaves_the_item_for_a_person(tmp_path):
    app = App(tmp_path)
    app.script(answer("(1) B；(2) It is cheap."), REVIEW_PASS, "", "", DIAGNOSIS, INSIGHT)
    child = app.child("陈舟", grade=6)
    opened = app.client.post(
        "/api/worksheets",
        json={"student_id": child["id"], "subject": "english", "qtypes": {"reading": 1}},
    )
    sheet = wait_sheet(app, opened.json()["id"])
    filled = app.client.post(
        f"/api/worksheets/{sheet['id']}/fill", json={"items": [{"at": 1, "answer_text": "x"}]}
    )
    view = wait_paper(app, filled.json()["paper"]["id"])
    item = view["items"][0]
    # 没批出来就不给分、不算错：标成没能判断，请家长给个分。
    assert (item["mark"], item["score_got"], item["rubric"]) == ("none", None, None)
    app.close()


# ---------- 模拟卷照整个学段 ----------


def test_the_mock_exam_of_a_graduation_year_covers_the_whole_stage(tmp_path):
    app = App(tmp_path)
    from tests.test_mocks import load

    load(app, "math")
    teen = app.child("陈舟", grade=9)
    form = app.client.get("/api/mocks/form", params={"student_id": teen["id"], "subject": "math"})
    assert form.status_code == 200, form.text
    form = form.json()
    assert form["available"] and "整个学段" in form["scope"]
    grades = {row["grade"] for row in form["chapters"]}
    assert len(grades) == 4 and any("预备班" in label for label in grades)
    assert any("初三" in label for label in grades)
    # 平时照旧只看本年级。
    younger = app.child("陈溪", grade=7)
    form = app.client.get(
        "/api/mocks/form", params={"student_id": younger["id"], "subject": "math"}
    ).json()
    assert {row.get("grade") for row in form["chapters"]} == {None}
    assert form["scope"] == ""
    app.close()


def test_the_scope_of_a_graduation_year_runs_over_every_grade_of_the_stage(container):
    from app.db.models import KnowledgePoint
    from app.harness import mocks as book

    with container.db.session() as db:
        teen = Student(name="陈舟", grade=9, selected_subjects=["math"])
        kid = Student(name="陈溪", grade=7, selected_subjects=["math"])
        db.add_all([teen, kid])
        for grade, name in ((6, "预备班"), (7, "初一"), (8, "初二"), (9, "初三"), (10, "高一")):
            db.add(
                KnowledgePoint(
                    id=f"M{grade}-01",
                    grade=grade,
                    name=f"{name}的知识点",
                    chapter=f"第 {grade} 章",
                    position=1,
                )
            )
        db.commit()
        assert book.scope_grades(db, teen, "math") == [6, 7, 8, 9]
        assert book.scope_grades(db, kid, "math") == [7]
        picked = book._scope(
            db, teen, subject="math", chapters=(), taught={k.id for k in db.query(KnowledgePoint)}
        )
        assert sorted(picked) == ["M6-01", "M7-01", "M8-01", "M9-01"]


# ---------- 失分结构账 ----------


def test_the_loss_ledger_says_which_layer_the_points_went_missing_in(container):
    from app.packs import load_subject_pack

    pack = load_subject_pack("math")

    def lost(tier: int, full: float, got: float, error: str = "") -> PaperItem:
        return PaperItem(
            mark="correct" if got >= full else "partial" if got > 0 else "wrong",
            tier=tier,
            score_full=full,
            score_got=got,
            error_type=error,
        )

    paper = Paper(title="期中卷", minutes_taken=90)
    base = exams.loss_ledger(paper, [lost(2, 10, 10), lost(4, 12, 4), lost(5, 14, 6)], pack)
    assert base["lost"] == 16.0 and base["by_points"] is True
    assert [(row["code"], row["lost"], row["share"]) for row in base["tiers"]] == [
        ("top", 16.0, 1.0)
    ]
    assert "接着往上冲" in base["advice"] and base["minutes"] == 90
    floor = exams.loss_ledger(
        paper,
        [lost(1, 5, 0, "concept"), lost(2, 5, 2, "standard"), lost(3, 8, 8), lost(5, 12, 12)],
        pack,
    )
    assert [(row["code"], row["lost"]) for row in floor["tiers"]] == [("base", 8.0)]
    assert "底盘" in floor["advice"] and "3 分是书写规范丢的" in floor["advice"]
    assert [(row["name"], row["lost"]) for row in floor["errors"]] == [
        ("概念不清", 5.0),
        ("书写规范", 3.0),
    ]
    assert floor["standard_lost"] == 3.0
    # 没写分值的卷子退一步按题数算：一道没做对算丢一道。
    counted = exams.loss_ledger(
        paper,
        [
            PaperItem(mark="correct", tier=3),
            PaperItem(mark="wrong", tier=2),
            PaperItem(mark="partial", tier=3),
        ],
        pack,
    )
    assert counted["by_points"] is False and counted["lost"] == 1.5  # 没做对一道、半对一道
    assert exams.loss_ledger(paper, [], pack) is None
    assert exams.loss_ledger(paper, [lost(3, 5, 5)], pack)["lost"] == 0.0


# ---------- 画像三拆 ----------


def test_the_profile_splits_into_coverage_depth_and_freshness(container):
    from datetime import timedelta

    from app.db.models import KnowledgePoint

    with container.db.session() as db:
        elder, _ = Student(name="老大", grade=8), Student(name="老二", grade=6)
        db.add_all(
            [
                elder,
                KnowledgePoint(id="M6-01", grade=6, name="有理数"),
                KnowledgePoint(id="M6-02", grade=6, name="一元一次方程"),
                KnowledgePoint(id="M6-03", grade=6, name="一元一次方程的应用"),
            ]
        )
        db.commit()
        model = student_model
        model.apply_session(
            db,
            student_id=elder.id,
            attempts=[model.Attempt(kp_ids=("M6-01",), tier=5, score=1.0)] * 3,
        )
        model.apply_session(
            db,
            student_id=elder.id,
            attempts=[model.Attempt(kp_ids=("M6-02",), tier=5, score=1.0)] * 3,
        )
        # 有理数练到第 5 档，可隔了半年：深度按收回来以后的算，也不算新鲜。
        stale = db.scalars(
            select(StudentKpState).where(
                StudentKpState.student_id == elder.id, StudentKpState.kp_id == "M6-01"
            )
        ).one()
        stale.last_practised_at = utcnow() - timedelta(days=180)
        db.commit()
        rows = {
            row.kp_id: row
            for row in db.scalars(
                select(StudentKpState).where(StudentKpState.student_id == elder.id)
            ).all()
        }
        ratings = {kp_id: row.rating for kp_id, row in rows.items()}
        scope = {"M6-01", "M6-02", "M6-03"}
        aspects = profile.aspects(ratings, {kp_id: 3 for kp_id in rows}, scope, rows)
        view = profile.view(db, elder, subject="math")
    # 三个知识点学过，练过两个：覆盖率三分之二；练过的两个里一个隔了半年，保鲜度一半。
    assert aspects["coverage"] == 67 and aspects["freshness"] == 50
    assert aspects["practised"] == 2 and aspects["fresh"] == 1
    # 深度：一个还站在第 5 档，一个收回到接近起点，两个取平均；乘上覆盖率才是画像分。
    strong = profile.level_score(profile.held(rows["M6-02"].rating, 3))
    faded = profile.level_score(profile.held(model.effective(stale), 3))
    assert aspects["depth"] == round((strong + faded) / 2, 1) < strong
    assert aspects["overall"] == round(aspects["coverage"] * aspects["depth"] / 100, 1)
    # 一个都没练过的孩子：三样都是 0，可页面上的那几块都在。
    assert view["aspects"]["coverage"] == 0 and view["methods"] == {"stories": [], "weak": []}
    assert view["pacing"]["items"] == 0 and view["pacing"]["quick_seconds"] == 45
