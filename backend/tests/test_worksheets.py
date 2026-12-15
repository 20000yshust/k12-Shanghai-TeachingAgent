# 作者: Niles Yang，商用必究
"""家长出题：找薄弱点、开练习卷、后台出题过验题、接着出、一个孩子的卷子另一个看不到。"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import select

from app.db.models import Diagnosis, Mistake, Paper, Question, SessionItem, Student, Worksheet
from app.harness import student_model, worksheets
from app.harness.store import create_session
from tests.test_api_practice import App
from tests.test_engine import DRAFT, VERIFY, js

KP, OTHER, THIRD = "M6-0302", "M6-0301", "M6-0902"  # 一元一次方程及其解法、方程的概念、不等式
FAIL = js({"verdict": "fail", "reasons": ["条件自相矛盾"], "final_answer": "x=1"})
# 验题员独立解出来的答案和出题员的对不上。
OTHER_ANSWER = js(
    {"verdict": "pass", "reasons": [], "solution_steps": ["移项"], "final_answer": "x=5"}
)


def wait_sheet(app: App, sheet_id: int, timeout: float = 6.0) -> dict:
    """等一张卷子出完（或者出了 timeout 这么久还没完，就把现在的样子交回去）。"""
    deadline = time.time() + timeout
    while True:
        sheet = app.client.get(f"/api/worksheets/{sheet_id}").json()
        if sheet["status"] != "drafting" or time.time() > deadline:
            return sheet
        time.sleep(0.02)


def open_sheet(app: App, student_id: int, **fields) -> dict:
    response = app.client.post(
        "/api/worksheets", json={"student_id": student_id, "kp_ids": [KP], **fields}
    )
    assert response.status_code == 202, response.text
    return response.json()


def _question(source: str, stem: str, owner: int) -> Question:
    return Question(
        source=source,
        owner_id=owner,
        kp_ids=[KP],
        difficulty_tier=4,
        stem=stem,
        final_answer="x=2",
    )


def practised(app: App, student_id: int, kp_id: str, *tiers_scores: tuple[int, float]) -> None:
    with app.container.db.session() as db:
        student_model.apply_session(
            db,
            student_id=student_id,
            attempts=[
                student_model.Attempt(kp_ids=(kp_id,), tier=tier, score=score)
                for tier, score in tiers_scores
            ],
        )


def test_weak_points_come_from_the_records_weakest_first(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    practised(app, child["id"], THIRD, (3, 1.0), (3, 1.0))  # 连着做对：稳了，不用补
    practised(app, child["id"], OTHER, (3, 1.0))  # 做对过一回：在练
    practised(app, child["id"], KP, (3, 0.0))  # 上次没做出来
    with app.container.db.session() as db:
        db.add(Mistake(student_id=child["id"], stem="解方程", kp_ids=[KP], subject="math"))
        db.commit()

    response = app.client.get(f"/api/students/{child['id']}/weak", params={"subject": "math"})
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["kp_id"] for row in rows] == [KP, OTHER]
    weak = rows[0]
    assert (weak["status_word"], weak["mistakes"]) == ("上次没做出来", 1)
    assert "练习里上次没做出来" in weak["reason"] and "错题本里还有 1 道" in weak["reason"]
    assert rows[1]["status_word"] == "在练" and "还没连着做对" in rows[1]["reason"]
    app.close()


def test_points_the_paper_says_are_solid_are_not_weak_points(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    practised(app, child["id"], THIRD, (3, 1.0), (3, 1.0))  # 连着做对：稳了
    with app.container.db.session() as db:
        paper = Paper(student_id=child["id"], subject="math", status="ready", title="月考")
        db.add(paper)
        db.flush()
        db.add(
            Diagnosis(
                student_id=child["id"],
                paper_id=paper.id,
                kind="post_exam",
                findings=[
                    {"kp_id": THIRD, "status": "mastered"},
                    {"kp_id": OTHER, "status": "missing"},
                ],
            )
        )
        db.commit()
    # 诊断员说稳的，不因为卷子上点过名就算薄弱；说不会的算。
    rows = app.client.get(f"/api/students/{child['id']}/weak", params={"subject": "math"}).json()
    assert [(row["kp_id"], row["status_word"], row["reason"]) for row in rows] == [
        (OTHER, "上次没做出来", "卷子上没做出来")
    ]
    app.close()


def test_a_sheet_is_made_in_the_background_and_every_question_is_verified(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, VERIFY, DRAFT, VERIFY, DRAFT, VERIFY, DRAFT, VERIFY)
    child = app.child("陈舟", grade=6)
    opened = app.client.post(
        "/api/worksheets",
        json={"student_id": child["id"], "kp_ids": [KP, OTHER], "per_kp": 2, "tier_mode": "up"},
    )
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])

    assert sheet["status"] == "ready" and (sheet["total"], sheet["ok"], sheet["failed"]) == (
        4,
        4,
        0,
    )
    assert sheet["title"].startswith("薄弱点练习卷：一元一次方程及其解法")
    # 一轮一轮地排：先给每个知识点各出一道。
    assert [item["kp_id"] for item in sheet["items"]] == [KP, OTHER, KP, OTHER]
    # 没练过的知识点从第 3 档起步，“高一档”就是第 4 档。
    assert [item["tier"] for item in sheet["items"]] == [4] * 4
    assert all(item["question"]["stem"] == "解方程 $3x+1=7$" for item in sheet["items"])
    assert sheet["items"][0]["question"]["final_answer"] == "$x=2$"
    assert sheet["finished_at"]
    with app.container.db.session() as db:
        made = db.scalars(select(Question).where(Question.origin == "家长出题")).all()
        assert len(made) == 4
        assert {row.owner_id for row in made} == {child["id"]}
        assert {row.source for row in made} == {"coach"}
        # 出题员、验题员各出场一次一道题，记录里不挂在哪次练习上。
        from app.db.models import DecisionRow

        rows = db.scalars(select(DecisionRow).where(DecisionRow.role == "出题员")).all()
        assert len(rows) == 4 and {row.session_id for row in rows} == {None}
    app.close()


def test_the_tier_can_follow_the_child_go_one_higher_or_be_named(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    practised(app, child["id"], KP, (3, 1.0), (4, 1.0))
    with app.container.db.session() as db:
        student = db.get(Student, child["id"])
        # 练过一回、做到第 4 档：现在就是第 4 档，高一档是第 5 档。
        now = student_model.tier_for(db, student_id=child["id"], kp_id=KP, tier_cap=6)
        assert now == 4
        for mode, want in (("now", 4), ("up", 5), ("2", 2), ("9", 6)):
            assert worksheets.plan_tier(db, student, KP, "math", mode) == want
    # 档位没选对、一个知识点都没挑：说给家长听的一句话。
    bad = app.client.post(
        "/api/worksheets", json={"student_id": child["id"], "kp_ids": [KP], "tier_mode": "很高"}
    )
    assert (bad.status_code, bad.json()) == (422, {"detail": "档位没选对"})
    unknown = app.client.post(
        "/api/worksheets", json={"student_id": child["id"], "kp_ids": ["M6-9999"]}
    )
    assert (unknown.status_code, unknown.json()) == (
        422,
        {"detail": "有知识点不在知识库里，换一个试试"},
    )
    other_subject = app.client.post(
        "/api/worksheets",
        json={"student_id": child["id"], "subject": "physics", "kp_ids": [KP]},
    )
    assert (other_subject.status_code, other_subject.json()) == (
        422,
        {"detail": "挑的知识点里有不是这一科的"},
    )
    app.close()


def test_a_question_above_the_grade_requirement_tells_the_setter_not_to_hold_back(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, VERIFY)
    child = app.child("陈舟", grade=6)
    sheet = wait_sheet(app, open_sheet(app, child["id"], tier_mode="6")["id"])
    assert sheet["ok"] == 1 and sheet["items"][0]["tier"] == 6
    asked = app.provider.seen[0][1]["content"]
    assert "## 这一道要出得比课本要求更难" in asked
    assert "最高练到第" not in asked and "这道题的档位\n6：拔高拓展" in asked
    app.close()


@pytest.mark.parametrize("second", [FAIL, OTHER_ANSWER], ids=["验题员说不合格", "答案对不上"])
def test_questions_that_do_not_pass_are_left_out_and_said_so(tmp_path, second):
    app = App(tmp_path)
    app.script(DRAFT, second, DRAFT, second)
    child = app.child("陈舟", grade=6)
    sheet = wait_sheet(app, open_sheet(app, child["id"])["id"])
    assert sheet["status"] == "ready" and (sheet["ok"], sheet["failed"]) == (0, 1)
    item = sheet["items"][0]
    assert item["question"] is None and item["note"].startswith("出题员和验题员没对上：")
    # 没验过的题不进题库。
    with app.container.db.session() as db:
        assert db.scalars(select(Question).where(Question.origin == "家长出题")).all() == []
    # 家长点“接着出”：重新排队。
    again = app.client.post(f"/api/worksheets/{sheet['id']}/resume")
    assert again.status_code == 202 and again.json()["status"] == "drafting"
    app.close()


def test_a_question_the_child_has_not_seen_is_taken_from_the_bank_first(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    fresh = _question("coach", "题库里的题", child["id"])
    done = _question("coach", "做过的题", child["id"])
    from_paper = _question("paper", "卷子上的题", child["id"])
    with app.container.db.session() as db:
        db.add_all([fresh, done, from_paper])
        db.flush()
        session = create_session(db, student_id=child["id"], mode="coach")
        db.add(
            SessionItem(
                student_id=child["id"],
                session_id=session.id,
                question_id=done.id,
                kp_ids=[KP],
                stem=done.stem,
            )
        )
        db.commit()
    # 题库里有他没见过的：不请模型。
    sheet = wait_sheet(app, open_sheet(app, child["id"])["id"])
    assert sheet["ok"] == 1 and sheet["items"][0]["question"]["stem"] == "题库里的题"
    assert app.provider.seen == []
    with app.container.db.session() as db:
        row = db.get(Question, fresh.id)
        assert row.times_used == 1
    # 已经用在练习卷上的题，下一张不再用。
    app.script(DRAFT, VERIFY)
    second = wait_sheet(app, open_sheet(app, child["id"])["id"])
    assert second["items"][0]["question"]["stem"] == "解方程 $3x+1=7$"
    app.close()


def test_a_sheet_cut_off_by_closing_the_app_can_be_finished_later(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, VERIFY, DRAFT, VERIFY)
    child = app.child("陈舟", grade=6)
    # 开了卷子，可后台还没开始出（应用就关了）。
    with app.container.db.session() as db:
        student = db.get(Student, child["id"])
        sheet = worksheets.create(
            db, student, subject="math", kp_ids=[KP, OTHER], per_kp=1, tier_mode="now"
        )
        assert sheet.status == "drafting"
    assert worksheets.recover(app.container.db.session_factory) == [sheet.id]
    with app.container.db.session() as db:
        assert db.get(Worksheet, sheet.id).status == "interrupted"
    resumed = app.client.post(f"/api/worksheets/{sheet.id}/resume")
    assert resumed.status_code == 202, resumed.text
    assert wait_sheet(app, sheet.id)["ok"] == 2
    # 出好了的没有可接着出的了。
    assert app.client.post(f"/api/worksheets/{sheet.id}/resume").status_code == 409
    assert app.client.delete(f"/api/worksheets/{sheet.id}").status_code == 204
    assert app.client.get(f"/api/worksheets/{sheet.id}").status_code == 404
    with app.container.db.session() as db:
        from app.db.models import WorksheetItem

        assert db.scalars(select(WorksheetItem)).all() == []
    app.close()


def test_one_child_sheets_are_not_listed_for_another(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, VERIFY)
    mine, theirs = app.child("陈舟", grade=6), app.child("陈溪", grade=8)
    open_sheet(app, mine["id"])
    assert [
        row["id"]
        for row in app.client.get("/api/worksheets", params={"student_id": theirs["id"]}).json()
    ] == []
    assert len(app.client.get("/api/worksheets", params={"student_id": mine["id"]}).json()) == 1
    assert app.client.get("/api/students/999/weak").status_code == 404
    app.close()


# ---------- 题型 ----------

CHOICE_KP = "E6-0102"  # 语篇阅读：School life
TRAVEL_KP = "E6-0602"  # 语篇阅读：Travelling around China


def open_types(app: App, student_id: int, subject: str, qtypes: dict, **fields):
    """开一张勾了题型的卷子。出错了把回话原样交回去，让测试看那句话。"""
    response = app.client.post(
        "/api/worksheets",
        json={"student_id": student_id, "subject": subject, "qtypes": qtypes, **fields},
    )
    return response


def answer(final_answer: str, stem: str = "读下面的短文，完成小题。") -> str:
    return js({"stem": stem, "solution_steps": ["在第一段"], "final_answer": final_answer})


def user_text(seen: list, at: int) -> str:
    return seen[at][1]["content"]


REVIEW_PASS = js(
    {"verdict": "pass", "reasons": [], "solution_steps": ["在第一段"], "final_answer": "x=2"}
)
REVIEW_FAIL = js({"verdict": "fail", "reasons": ["文章第三段的事实写错了"], "final_answer": ""})


def test_the_types_on_offer_follow_the_exam_paper_of_each_stage(tmp_path):
    app = App(tmp_path)
    sixth, senior = app.child("陈舟", grade=6), app.child("陈溪", grade=10)
    app.client.post("/api/kb/load", params={"subject": "english"})

    def types(student: dict, subject: str) -> dict:
        response = app.client.get(
            f"/api/students/{student['id']}/qtypes", params={"subject": subject}
        )
        assert response.status_code == 200, response.text
        return response.json()

    junior, senior_types = types(sixth, "english"), types(senior, "english")
    assert junior["stage"] == "中考" and senior_types["stage"] == "高考"
    names = [item["name"] for item in junior["types"]]
    # 中考英语卷面上有的：听力、语法词汇、词形和句型转换、选词填空、完形、阅读、首字母、作文。
    for name in (
        "听力",
        "语法与词汇选择",
        "词形转换",
        "句型转换",
        "选词填空",
        "完形填空",
        "首字母填空",
        "作文",
    ):
        assert name in names, name
    assert "六选四" not in names
    assert {"六选四", "概要写作", "翻译", "语法填空"} <= {
        item["name"] for item in senior_types["types"]
    }
    assert "首字母填空" not in {item["name"] for item in senior_types["types"]}
    reading = next(item for item in junior["types"] if item["name"] == "阅读理解")
    # 成套的题型不绑知识点；阅读可以出不止一篇，作文只能一篇。
    assert (reading["single"], reading["count"], reading["most"]) == (False, 2, 4)
    assert next(item for item in junior["types"] if item["name"] == "作文")["most"] == 1
    assert next(item for item in junior["types"] if item["name"] == "语法与词汇选择")["single"]
    chinese_junior = [item["name"] for item in types(sixth, "chinese")["types"]]
    chinese_senior = [item["name"] for item in types(senior, "chinese")["types"]]
    assert "名著阅读" in chinese_junior and "综合运用" in chinese_junior
    assert "名著阅读" not in chinese_senior and {"默写", "文言文阅读", "现代文阅读", "作文"} <= set(
        chinese_senior
    )
    assert [item["name"] for item in types(sixth, "math")["types"]] == [
        "选择题",
        "填空题",
        "解答题",
    ]
    assert [item["name"] for item in types(sixth, "physics")["types"]] == [
        "选择题",
        "填空题",
        "作图题",
        "实验题",
        "计算题",
    ]
    assert "多选题" in [item["name"] for item in types(senior, "physics")["types"]]
    assert app.client.get("/api/students/999/qtypes").status_code == 404
    app.close()


def test_each_point_gets_the_single_types_in_turn_and_the_paper_order_is_kept(tmp_path):
    app = App(tmp_path)
    choice = answer("B", stem="下列说法正确的是（　）\nA. 甲\nB. 乙\nC. 丙\nD. 丁")
    app.script(choice, js({"verdict": "pass", "final_answer": "B"}), DRAFT, VERIFY)
    child = app.child("陈舟", grade=6)
    opened = open_types(app, child["id"], "math", {"choice": 1, "fill": 1}, kp_ids=[KP], per_kp=2)
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])

    assert (sheet["ok"], sheet["failed"]) == (2, 0)
    # 一个知识点出两道：第一道选择题，第二道填空题；卷面上选择题在填空题前面。
    assert [(item["qtype_name"], item["kp_id"]) for item in sheet["items"]] == [
        ("选择题", KP),
        ("填空题", KP),
    ]
    assert [(section["name"], section["numbers"]) for section in sheet["types"]] == [
        ("选择题", [1]),
        ("填空题", [2]),
    ]
    # 选择题留的地方小，填空题也是；题型写进了题库。
    assert [item["work"] for item in sheet["items"]] == ["short", "short"]
    assert "## 题型：选择题" in user_text(app.provider.seen, 0)
    assert "final_answer 只写选项字母" in user_text(app.provider.seen, 0)
    assert "## 知识点\n一元一次方程及其解法" in user_text(app.provider.seen, 0)
    assert "## 题型\n选择题。这是选择题" in user_text(app.provider.seen, 1)
    assert "## 题型：填空题" in user_text(app.provider.seen, 2)
    with app.container.db.session() as db:
        made = {
            row.stem: row
            for row in db.scalars(select(Question).where(Question.origin == "家长出题"))
        }
        assert made["下列说法正确的是（　）\nA. 甲\nB. 乙\nC. 丙\nD. 丁"].question_type == "选择题"
        assert made["解方程 $3x+1=7$"].question_type == "填空题"
    app.close()


def test_a_chinese_type_goes_to_the_point_it_fits(tmp_path):
    app = App(tmp_path)
    app.client.post("/api/kb/load", params={"subject": "chinese"})
    app.script(DRAFT, VERIFY, DRAFT, VERIFY, DRAFT, VERIFY, DRAFT, VERIFY)
    child = app.child("陈舟", grade=6)
    recite, words = "Y6-0202", "Y6-0101"  # 古诗文默写：《七律·长征》；字词积累：第一单元
    opened = open_types(
        app, child["id"], "chinese", {"recite": 1, "basics": 1}, kp_ids=[recite, words], per_kp=2
    )
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])
    # 默写配“古诗文默写”，基础知识配“字词积累”：每个知识点先出配的，第二道再出另一种。
    assert [(item["qtype_name"], item["kp_id"]) for item in sheet["items"]] == [
        ("默写", recite),
        ("默写", words),
        ("基础知识", words),
        ("基础知识", recite),
    ]
    assert (
        sheet["title"]
        == "薄弱点练习卷：古诗文默写：《七律·长征》、字词积累：第一单元（字音字形、词语成语）"
    )
    app.close()


def test_whole_passage_types_are_not_tied_to_one_point(tmp_path):
    app = App(tmp_path)
    app.client.post("/api/kb/load", params={"subject": "english"})
    app.script(DRAFT, REVIEW_PASS, DRAFT, REVIEW_PASS, DRAFT, REVIEW_PASS)
    child = app.child("陈舟", grade=6)
    opened = open_types(
        app,
        child["id"],
        "english",
        {"reading": 2, "writing": 1},
        kp_ids=[CHOICE_KP, TRAVEL_KP],
        per_kp=1,
    )
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])

    assert (sheet["status"], sheet["ok"]) == ("ready", 3)
    assert [(item["qtype_name"], item["kp_id"]) for item in sheet["items"]] == [
        ("阅读理解", ""),
        ("阅读理解", ""),
        ("作文", ""),
    ]
    # 两篇阅读轮着围绕挑的知识点；作文留的是一篇作文的地方。
    assert [item["focus"] for item in sheet["items"]] == [
        "语篇阅读：School life",
        "语篇阅读：Travelling around China",
        "语篇阅读：School life",
    ]
    assert [(item["work"], item["lines"]) for item in sheet["items"]] == [
        ("lines", 6),
        ("lines", 6),
        ("essay", 14),
    ]
    assert [(section["name"], section["numbers"]) for section in sheet["types"]] == [
        ("阅读理解", [1, 2]),
        ("作文", [3]),
    ]
    assert [kp["name"] for kp in sheet["kps"]] == [
        "语篇阅读：School life",
        "语篇阅读：Travelling around China",
    ]
    first, second, third = (user_text(app.provider.seen, at) for at in (0, 2, 4))
    assert "## 这一篇优先围绕\n语篇阅读：School life" in first
    assert (
        "## 可以顺带考到的知识点\n语篇阅读：School life；语篇阅读：Travelling around China" in first
    )
    assert "## 知识点\n" not in first and "用到的知识不超出上面列出的知识点" not in first
    assert "## 题型：阅读理解" in first and "本卷一共出 2 道「阅读理解」，这是第 1 道" in first
    assert (
        "这是第 2 道" in second and "## 这一篇优先围绕\n语篇阅读：Travelling around China" in second
    )
    assert "## 题型：作文" in third
    # 答案不唯一的题：验题员看到出题员的参考答案，先自己做一遍再核对。
    review = app.provider.seen[1]
    assert "核对一道答案不唯一的题" in review[0]["content"]
    assert (
        "## 出题员给的参考答案（先把题目自己做一遍，再看它）\n最终答案：$x=2$"
        in review[1]["content"]
    )
    with app.container.db.session() as db:
        made = db.scalars(select(Question).where(Question.origin == "家长出题")).all()
        assert len(made) == 3 and all(row.kp_ids == [] for row in made)
        assert {row.question_type for row in made} == {"阅读理解", "作文"}
    app.close()


def test_open_ended_items_are_reviewed_and_choice_letters_must_still_match(tmp_path):
    app = App(tmp_path)
    mine = answer("(1) B；(2) It is cheap.")
    theirs = lambda choice: js(  # noqa: E731
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["在第一段"],
            "final_answer": f"(1) {choice}；(2) It's cheap.",
        }
    )
    app.script(mine, theirs("A"), mine, theirs("B"))
    child = app.child("陈舟", grade=6)
    opened = open_types(app, child["id"], "english", {"reading": 1})
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])
    # 验题员说合格，可第 1 小题两边选的字母不一样：打回重出，第二回对上了才收。
    assert (sheet["ok"], sheet["failed"]) == (1, 0)
    again = user_text(app.provider.seen, 2)
    assert "## 上一道题的问题" in again and "第 1 题的选项和验题员选的不一样" in again
    app.close()


def test_an_open_ended_item_the_reviewer_rejects_is_left_out(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, REVIEW_FAIL, DRAFT, REVIEW_FAIL)
    child = app.child("陈舟", grade=10)
    opened = open_types(app, child["id"], "english", {"summary": 1}, tier_mode="5")
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])
    assert (sheet["status"], sheet["ok"], sheet["failed"]) == ("ready", 0, 1)
    assert sheet["items"][0]["note"] == "出题员和验题员没对上：文章第三段的事实写错了"
    assert "## 上一道题的问题\n验题员打回了上一道题" in user_text(app.provider.seen, 2)
    app.close()


def test_choice_answers_are_compared_by_letter(tmp_path):
    app = App(tmp_path)
    mine = answer("B", stem="下列说法正确的是（　）\nA. 甲\nB. 乙")
    app.script(
        mine,
        js({"verdict": "pass", "final_answer": "C"}),
        mine,
        js({"verdict": "pass", "final_answer": "B"}),
    )
    child = app.child("陈舟", grade=6)
    opened = open_types(app, child["id"], "math", {"choice": 1}, kp_ids=[KP], tier_mode="4")
    sheet = wait_sheet(app, opened.json()["id"])
    assert sheet["ok"] == 1 and sheet["items"][0]["question"]["final_answer"] == "B"
    feedback = user_text(app.provider.seen, 2)
    assert "出题员的答案“B”和验题员的答案“C”对不上" in feedback
    app.close()


def test_a_translation_must_use_the_words_it_gives(tmp_path):
    app = App(tmp_path)
    stem = "(1) 他很诚实。(honest)\n(2) 我们去了公园。(go)"
    wrong = answer("(1) He is honest.\n(2) We went to the park.", stem=stem)
    right = answer("(1) He is honest.\n(2) We go to the park every week.", stem=stem)
    app.script(wrong, REVIEW_PASS, right, REVIEW_PASS)
    child = app.child("陈舟", grade=11)
    opened = open_types(app, child["id"], "english", {"translate": 1})
    sheet = wait_sheet(app, opened.json()["id"])
    # 验题员放过了，代码发现第 2 句没用上 go：照样打回。
    assert sheet["ok"] == 1 and "go to the park" in sheet["items"][0]["question"]["final_answer"]
    assert "参考译文里第 2 句没用上（go）" in user_text(app.provider.seen, 2)
    app.close()


def test_the_bank_is_only_used_for_the_same_type(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, VERIFY)
    child = app.child("陈舟", grade=6)
    with app.container.db.session() as db:
        db.add_all(
            [
                _question("coach", "题库里的选择题", child["id"]),
                _question("coach", "题库里的解答题", child["id"]),
            ]
        )
        db.flush()
        for row in db.query(Question).filter(Question.stem == "题库里的选择题"):
            row.question_type = "选择题"
        db.commit()
    opened = open_types(app, child["id"], "math", {"choice": 1, "fill": 1}, kp_ids=[KP], per_kp=2)
    sheet = wait_sheet(app, opened.json()["id"])
    assert [(item["qtype_name"], item["question"]["stem"]) for item in sheet["items"]] == [
        ("选择题", "题库里的选择题"),
        ("填空题", "解方程 $3x+1=7$"),
    ]
    # 选择题从题库里拿，没请模型；填空题题库里没有同题型的，出了一道。
    assert len(app.provider.seen) == 2 and "## 题型：填空题" in user_text(app.provider.seen, 0)
    app.close()


def test_a_sheet_can_be_types_alone_and_silly_choices_are_refused(tmp_path):
    app = App(tmp_path)
    app.script(DRAFT, REVIEW_PASS)
    child = app.child("陈舟", grade=6)
    opened = open_types(app, child["id"], "english", {"reading": 2, "writing": 1})
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])
    assert sheet["title"] == "英语中考题型练习卷：阅读理解、作文"
    # 没挑知识点：出题员自己选材，不编知识点出来考。
    assert "## 这一篇优先围绕" not in user_text(app.provider.seen, 0)
    assert "## 知识点" not in user_text(app.provider.seen, 0)

    refused = [
        ({"reading": 9}, "「阅读理解」最多出 4 道"),
        ({"reading": 0}, "先挑至少一个知识点，或者勾上一种整篇的题型"),
        ({"grammar": 1}, "先挑至少一个知识点，或者勾上一种整篇的题型"),
        ({"novels": 1}, "有题型这一科不考，换一个试试"),
    ]
    for qtypes, said in refused:
        response = open_types(app, child["id"], "english", qtypes)
        assert (response.status_code, response.json()) == (422, {"detail": said}), qtypes
    app.close()


# ---------- 组合题：几个知识点串成一道题，排在卷子最后 ----------


def used(*names: str) -> str:
    """验题员独立做完，报出这几个知识点都非用不可。答案和 DRAFT 的对得上。"""
    return js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["先用第一个知识点，再用第二个"],
            "final_answer": "x=2",
            "kp_used": list(names),
        }
    )


def names_of(app: App, *kp_ids: str) -> list[str]:
    with app.container.db.session() as db:
        from app.kb import store as kb

        return [kb.kp_name(db, kp_id) for kp_id in kp_ids]


def test_combination_groups_slide_along_the_picked_points():
    # 挨着串，一道比一道往后挪一个，挪到头转回来：每个知识点都进过组合题。
    assert worksheets.combo_groups(["A", "B", "C", "D"], 2, 3) == [
        ("A", "B"),
        ("B", "C"),
        ("C", "D"),
    ]
    assert worksheets.combo_groups(["A", "B"], 2, 3) == [
        ("A", "B"),
        ("B", "A"),
        ("A", "B"),
    ]
    assert worksheets.combo_groups(["A", "B", "C"], 3, 2) == [
        ("A", "B", "C"),
        ("B", "C", "A"),
    ]
    assert worksheets.combo_groups([], 2, 2) == []


def test_combination_questions_close_the_sheet_and_string_the_picked_points_together(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    one, two, three = names_of(app, KP, OTHER, THIRD)
    app.script(
        # 单题：每个知识点一道。
        DRAFT,
        VERIFY,
        DRAFT,
        VERIFY,
        DRAFT,
        VERIFY,
        # 组合题：验题员报出这两个都非用不可。
        DRAFT,
        used(one, two),
        DRAFT,
        used(two, three),
        DRAFT,
        used(three, one),
    )
    opened = app.client.post(
        "/api/worksheets",
        json={
            "student_id": child["id"],
            "kp_ids": [KP, OTHER, THIRD],
            "per_kp": 1,
            "tier_mode": "up",
            "combo_size": 2,
            "combo_count": 3,
        },
    )
    assert opened.status_code == 202, opened.text
    sheet = wait_sheet(app, opened.json()["id"])
    assert (sheet["status"], sheet["total"], sheet["ok"], sheet["failed"]) == ("ready", 6, 6, 0)
    singles, combos = sheet["items"][:3], sheet["items"][3:]
    assert [item["kp_id"] for item in singles] == [KP, OTHER, THIRD]
    assert all(item["combo"] == [] for item in singles)
    assert [(item["qtype"], item["qtype_name"], item["kp_id"]) for item in combos] == [
        ("combo", "组合题", "")
    ] * 3
    assert [item["combo"] for item in combos] == [[one, two], [two, three], [three, one]]
    # 档位跟这几个里排得最低的那一个走：都没练过，“高一档”都是第 4 档。
    assert [item["tier"] for item in sheet["items"]] == [4] * 6
    assert sheet["types"][-1] == {"code": "combo", "name": "组合题", "numbers": [4, 5, 6]}
    with app.container.db.session() as db:
        made = sorted(
            db.scalars(select(Question).where(Question.origin == "家长出题")).all(),
            key=lambda row: row.id,
        )
        assert [row.kp_ids for row in made][-3:] == [[KP, OTHER], [OTHER, THIRD], [THIRD, KP]]
    app.close()


def test_a_combination_that_leaves_a_point_out_is_not_accepted(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    one = names_of(app, KP)[0]
    # 三稿验题员都只认出一个知识点：这道组合题不收，卷子上空着。组合题比单题多一回机会。
    app.script(
        DRAFT,
        VERIFY,
        DRAFT,
        VERIFY,
        DRAFT,
        used(one),
        DRAFT,
        used(one),
        DRAFT,
        used(one),
    )
    sheet = wait_sheet(
        app,
        app.client.post(
            "/api/worksheets",
            json={
                "student_id": child["id"],
                "kp_ids": [KP, OTHER],
                "per_kp": 1,
                "combo_size": 2,
                "combo_count": 1,
            },
        ).json()["id"],
    )
    assert (sheet["ok"], sheet["failed"]) == (2, 1)
    combo = sheet["items"][2]
    assert (combo["status"], combo["question"]) == ("failed", None)
    assert combo["note"]
    app.close()


def test_a_combination_is_taken_from_the_bank_when_these_points_were_stringed_before(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    with app.container.db.session() as db:
        db.add(
            Question(
                source="coach",
                owner_id=child["id"],
                kp_ids=[KP, OTHER],
                difficulty_tier=4,
                stem="以前串过这两个的题",
                final_answer="x=2",
            )
        )
        db.commit()
    app.script(DRAFT, VERIFY, DRAFT, VERIFY)  # 只有单题要请模型
    sheet = wait_sheet(
        app,
        app.client.post(
            "/api/worksheets",
            json={
                "student_id": child["id"],
                "kp_ids": [KP, OTHER],
                "per_kp": 1,
                "combo_size": 2,
                "combo_count": 1,
            },
        ).json()["id"],
    )
    assert sheet["items"][2]["question"]["stem"] == "以前串过这两个的题"
    assert len(app.provider.seen) == 4
    app.close()


@pytest.mark.parametrize(
    ("picked", "size", "count", "why"),
    [
        ([KP, OTHER], 2, 0, "组合题出 1 到 6 道"),
        ([KP, OTHER], 3, 1, "组合题每组要 3 个知识点，先多勾几个"),
        ([KP, OTHER], 1, 1, "组合题只能是两个一组，或者三个一组"),
        ([KP, OTHER], 0, 2, "出组合题要先选几个知识点一组"),
    ],
)
def test_a_combination_that_cannot_be_made_is_refused_with_a_plain_message(
    tmp_path, picked, size, count, why
):
    app = App(tmp_path)
    child = app.child("陈舟", grade=6)
    refused = app.client.post(
        "/api/worksheets",
        json={
            "student_id": child["id"],
            "kp_ids": picked,
            "per_kp": 1,
            "combo_size": size,
            "combo_count": count,
        },
    )
    assert refused.status_code == 422 and refused.json()["detail"] == why
    assert (
        app.provider.seen == []
        and app.client.get("/api/worksheets", params={"student_id": child["id"]}).json() == []
    )
    app.close()
