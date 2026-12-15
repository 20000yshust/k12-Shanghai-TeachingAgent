# 作者: Niles Yang，商用必究
"""模拟考试：卷面照上海中考、高考各科的卷面出，出整份卷子，导出去打印。只管出卷，孩子不在应用里做。"""

from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import func, select

from app.db.base import POOL_OVERFLOW, POOL_SIZE
from app.db.models import Question, Student, WorksheetItem
from app.harness import mocks, qtypes, worksheets
from app.llm.scripted import ScriptedProvider
from app.llm.types import ChatResult, Usage
from tests.test_api_practice import App
from tests.test_engine import DRAFT, VERIFY, js

CHOICE_DRAFT = js(
    {
        "stem": "下列说法正确的是（　）【字母】\nA. 甲\nB. 乙",
        "solution_steps": ["甲不对，乙对"],
        "final_answer": "B",
    }
)
CHOICE_OK = js({"verdict": "pass", "final_answer": "B"})
FILL_DRAFT = js(
    {
        "stem": "方程 $3x+1=7$ 的解是 $x=$ ______ 。【填】",
        "solution_steps": ["移项，得 $3x=6$", "系数化为 1，得 $x=2$"],
        "final_answer": "$x=2$",
    }
)
# 成套的题（阅读、作文、听力、综合题）：答案不唯一，验题员核过参考答案就算数。
SET_STEM = "\n".join(
    [
        "阅读下面的文字，完成小题。【成套】",
        "",
        "（材料略）",
        "",
        "（1）第一问。",
        "（2）第二问，说明理由。",
    ]
)
SET_DRAFT = js(
    {
        "stem": SET_STEM,
        "solution_steps": ["（1）在第一段", "（2）在第二段"],
        "final_answer": "（1）参考答案一；（2）参考答案二",
    }
)
REVIEW_OK = js(
    {"verdict": "pass", "reasons": [], "solution_steps": ["在第一段"], "final_answer": "x=2"}
)
RECITE_LINES = "(1) 红军不怕远征难；(2) 万水千山只等闲；(3) 三军过后尽开颜；(4) 更喜岷山千里雪"
RECITE_STEM = "\n".join(
    ["【默写】(1) ______（《七律·长征》）", "(2) ______", "(3) ______", "(4) ______"]
)
RECITE_DRAFT = js(
    {
        "stem": RECITE_STEM,
        "solution_steps": ["出自《七律·长征》"],
        "final_answer": RECITE_LINES,
    }
)
LETTERS = "(1) A；(2) B；(3) C；(4) D；(5) E；(6) F；(7) G；(8) H"
WORDS = "(1) quickly；(2) better；(3) runs；(4) went；(5) done"
LETTERS_DRAFT = js(
    {
        "stem": "【字母组】短文里有八个空，(1) 到 (8)。",
        "solution_steps": ["每个空一句为什么"],
        "final_answer": LETTERS,
    }
)
WORDS_DRAFT = js(
    {
        "stem": "【词】五个句子，每句一个空。(1) 到 (5)。",
        "solution_steps": ["每句一句为什么"],
        "final_answer": WORDS,
    }
)
TWO_CHOICE = js(
    {
        "stem": "【选择】(1) 下列加点字读音正确的一项是（　）\nA. 甲\nB. 乙\n"
        "C. 丙\nD. 丁\n(2) 下一题同上",
        "solution_steps": ["（1）乙对", "（2）丙对"],
        "final_answer": "(1) B；(2) C",
    }
)


def wait_exam(app: App, exam_id: int, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while True:
        exam = app.client.get(f"/api/mocks/{exam_id}").json()
        if exam["status"] != "drafting" or time.time() > deadline:
            return exam
        time.sleep(0.02)


def open_exam(app: App, student_id: int, **fields) -> dict:
    response = app.client.post(
        "/api/mocks", json={"student_id": student_id, "subject": "math", **fields}
    )
    assert response.status_code == 202, response.text
    return response.json()


def paper_script() -> list[str]:
    """出一份中考样式的卷子：6 道选择题、11 道填空题、7 道解答题，各出一稿、验一稿。"""
    return [CHOICE_DRAFT, CHOICE_OK] * 6 + [FILL_DRAFT, VERIFY] * 11 + [DRAFT, VERIFY] * 7


def said(messages) -> str:
    """模型看到的话：每条消息的内容是整段文字，也可能是几段文字的列表。"""
    parts = []
    for message in messages:
        content = message["content"]
        parts += (
            [content]
            if isinstance(content, str)
            else [part for part in content if isinstance(part, str)]
        )
    return "\n".join(parts)


class Steady(ScriptedProvider):
    """每一道题都在等模型：一次回话要等一小会儿，二十四道就同时在等。

    按角色回话，不看先后：同时有二十四道题在等，剧本没法按次序对号。
    """

    async def chat(self, messages, **options):
        await asyncio.sleep(0.05)
        text = said(messages)
        name = options["json_format"].name if options.get("json_format") else ""
        if name == "Verification":
            reply = CHOICE_OK if "下列说法正确的是" in text else VERIFY
        elif "选择题" in text:
            reply = CHOICE_DRAFT
        elif "填空题" in text:
            reply = FILL_DRAFT
        else:
            reply = DRAFT
        return ChatResult(
            content=reply, usage=Usage(input_tokens=10, output_tokens=5), model="scripted"
        )


class Noted(Steady):
    """按角色回话（见 Steady），顺手记下每一回给出题员的话。"""

    def __init__(self) -> None:
        super().__init__([])
        self.asked: list[str] = []

    async def chat(self, messages, **options):
        name = options["json_format"].name if options.get("json_format") else ""
        if name != "Verification":
            self.asked.append(said(messages))
        return await super().chat(messages, **options)


class ByType(ScriptedProvider):
    """按题型回话，记下每一回给出题员的话（考“补充要求”“这是第几道”有没有带到）。"""

    def __init__(self) -> None:
        super().__init__([])
        self.asked: list[str] = []

    async def chat(self, messages, **options):
        text = said(messages)
        name = options["json_format"].name if options.get("json_format") else ""
        if name == "Verification":
            reply = (
                REVIEW_OK
                if "【成套】" in text
                else js({"verdict": "pass", "final_answer": RECITE_LINES})
                if "【默写】" in text
                else js({"verdict": "pass", "final_answer": "(1) B；(2) C"})
                if "【选择】" in text
                else js({"verdict": "pass", "final_answer": LETTERS})
                if "【字母组】" in text
                else js({"verdict": "pass", "final_answer": WORDS})
                if "【词】" in text
                else CHOICE_OK
                if "【字母】" in text
                else VERIFY
            )
        else:
            self.asked.append(text)
            reply = (
                RECITE_DRAFT
                if "题型：默写" in text
                else TWO_CHOICE
                if "题型：基础知识" in text
                else CHOICE_DRAFT
                if "题型：选择题" in text or "题型：语法与词汇选择" in text
                else FILL_DRAFT
                if "题型：填空题" in text
                else LETTERS_DRAFT
                if "题型：选词填空" in text or "题型：完形填空" in text
                else WORDS_DRAFT
                if "题型：词形转换" in text or "题型：句型转换" in text
                else SET_DRAFT
            )
        return ChatResult(
            content=reply, usage=Usage(input_tokens=10, output_tokens=5), model="scripted"
        )


def load(app: App, *subjects: str) -> None:
    for subject in subjects:
        assert app.client.post("/api/kb/load", params={"subject": subject}).status_code == 200


# 每一份卷面：题数、满分、分钟数。满分是对着真题核的，见 mocks.BLUEPRINTS 每一份旁边的话。
SHAPES = {
    # 中考数学、高考地理照题库里 2026 年的真题排（题库里最新的卷子换了卷面，这里跟着换）。
    ("math", "中考"): (24, 150, 100),
    ("math", "高考"): (21, 150, 120),
    ("chinese", "中考"): (6, 150, 100),
    ("chinese", "高考"): (8, 150, 150),
    ("english", "中考"): (27, 140, 90),
    ("english", "高考"): (9, 115, 105),
    ("physics", "中考"): (20, 70, 60),
    ("physics", "高考"): (5, 100, 60),
    ("chemistry", "中考"): (21, 50, 45),
    ("chemistry", "高考"): (5, 100, 60),
    # 下面六份的题量、每题几分是按公开资料推定的（没找到原卷），见每一份旁边的话。
    ("history", "中考"): (12, 30, 40),
    ("politics", "中考"): (3, 30, 40),
    ("history", "高考"): (23, 100, 60),
    ("politics", "高考"): (23, 100, 60),
    ("geography", "高考"): (5, 100, 60),
    ("biology", "高考"): (23, 100, 60),
}


@pytest.mark.parametrize(("subject", "stage"), sorted(SHAPES, key=str))
def test_every_paper_of_every_subject_looks_like_the_real_shanghai_exam(subject, stage):
    paper = mocks.blueprint(subject, stage)
    rows = mocks.slots(paper)
    assert (len(rows), sum(row.score for row in rows), paper.minutes) == SHAPES[(subject, stage)]
    assert (paper.style, paper.basis) == (stage, paper.basis) and paper.basis
    # 题型都是这一科、这个学段的目录里有的。
    assert all(qtypes.get(row.qtype, subject, stage) is not None for row in rows)
    # 前面的容易、后面的难。照真题出最难到第 5 档：学科包里第 5 档才是“中考最后一两题”，
    # 第 6 档是竞赛入门，拔高才到（见 test_a_stretched_exam…）。
    assert all(1 <= row.tier <= 5 for row in rows)
    if subject == "math":
        assert rows[-1].tier == max(row.tier for row in rows) == 5
    # 每一大题里的题加起来是这一大题的分，各大题加起来是满分。
    assert [len(section.slots) for section in paper.sections] == [
        sum(1 for row in rows if row in section.slots) for section in paper.sections
    ]


def test_the_math_papers_keep_their_exact_shape():
    junior = mocks.slots(mocks.blueprint("math", qtypes.JUNIOR))
    # 2026 年的中考数学卷：填空少了一道（11 道），解答题的分值是 10、10、10、12、13、13、14。
    assert [slot.qtype for slot in junior] == ["choice"] * 6 + ["fill"] * 11 + ["solve"] * 7
    assert [slot.score for slot in junior if slot.qtype == "solve"] == [10, 10, 10, 12, 13, 13, 14]
    assert [slot.tier for slot in junior] == [1, 1, 1, 2, 2, 3] + [2] * 5 + [3] * 5 + [4] + [
        3,
        3,
        3,
        4,
        4,
        4,
        5,
    ]
    senior = mocks.slots(mocks.blueprint("math", qtypes.SENIOR))
    assert [slot.qtype for slot in senior] == ["fill"] * 12 + ["choice"] * 4 + ["solve"] * 5
    assert [slot.score for slot in senior if slot.qtype == "solve"] == [14, 14, 14, 18, 18]
    assert [slot.tier for slot in senior] == [2] * 6 + [3] * 5 + [4] + [1, 1, 2, 3] + [
        3,
        3,
        4,
        4,
        5,
    ]


def test_the_form_tells_the_parent_what_the_paper_looks_like(tmp_path):
    app = App(tmp_path)
    load(app, "chinese", "chemistry")
    child = app.child("陈舟", grade=6, subjects=["math", "chinese", "chemistry"])
    form = app.client.get(
        "/api/mocks/form", params={"student_id": child["id"], "subject": "math"}
    ).json()
    assert form["available"] and (form["style"], form["questions"]) == ("中考", 24)
    assert (form["minutes"], form["total_score"]) == (100, 150)
    assert [(row["name"], row["count"]) for row in form["sections"]] == [
        ("选择题", 6),
        ("填空题", 11),
        ("解答题", 7),
    ]
    assert form["chapters"] and form["minutes_est"] > 0 and form["cost_est"] > 0
    # 卷面照题库里 2026 年的中考数学卷排；这一科能出押题卷。
    assert (
        "2026 年卷" in form["basis"] and form["predict"] and "不保证考到" in form["predict_basis"]
    )
    # 高一以上照高考卷。
    senior = app.child("陈溪", grade=10)
    form = app.client.get(
        "/api/mocks/form", params={"student_id": senior["id"], "subject": "math"}
    ).json()
    assert (form["style"], form["questions"]) == ("高考", 21)
    # 语文：三大题（古诗文、现代文、综合运用、写作）各几分、照实说，还说明是照哪年的真题定的。
    form = app.client.get(
        "/api/mocks/form", params={"student_id": child["id"], "subject": "chinese"}
    ).json()
    assert form["available"] and (form["questions"], form["total_score"]) == (6, 150)
    assert [row["scores"] for row in form["sections"]] == [[13, 21], [14, 22], [20], [60]]
    assert "2024 年上海中考语文卷" in form["basis"]
    # 还没开始学的科目说清楚出不了：预备班没有化学。
    form = app.client.get(
        "/api/mocks/form", params={"student_id": child["id"], "subject": "chemistry"}
    ).json()
    assert form["available"] is False and "还没开始学" in form["reason"]
    refused = app.client.post(
        "/api/mocks", json={"student_id": child["id"], "subject": "chemistry"}
    )
    assert refused.status_code == 422 and "还没开始学" in refused.json()["detail"]
    app.close()


def test_the_exam_number_is_not_the_worksheet_number(tmp_path):
    """练习卷和模拟考试各编各的号：一场考试的编号在 mock 里。卷子的编号拿去问考试，是问不到的
    （页面开完一场跳到哪一场，就得认 mock 里的编号）。"""
    app = App(tmp_path)
    app.script(DRAFT, VERIFY, *paper_script())
    child = app.child("陈舟", grade=6)
    # 先出一张练习卷（出完了再开考试，两边不抢模型）：练习卷和考试的编号从这里起就错开了。
    sheet = app.client.post(
        "/api/worksheets",
        json={
            "student_id": child["id"],
            "kp_ids": ["M6-0101"],
            "per_kp": 1,
            "qtypes": {"solve": 1},
        },
    )
    assert sheet.status_code == 202, sheet.text
    deadline = time.time() + 8
    while time.time() < deadline:
        made = app.client.get(f"/api/worksheets/{sheet.json()['id']}").json()
        if made["status"] != "drafting":
            break
        time.sleep(0.02)
    assert made["status"] == "ready"
    opened = open_exam(app, child["id"])
    exam_id = opened["mock"]["id"]
    assert opened["id"] != exam_id
    assert app.client.get(f"/api/mocks/{exam_id}").status_code == 200
    assert app.client.get(f"/api/mocks/{opened['id']}").status_code == 404
    listed = app.client.get("/api/mocks", params={"student_id": child["id"]}).json()
    assert [row["id"] for row in listed] == [exam_id]
    app.close()


def test_a_whole_exam_is_made_in_the_background_like_a_shanghai_paper(tmp_path):
    app = App(tmp_path)
    app.script(*paper_script())
    child = app.child("陈舟", grade=6)
    opened = open_exam(app, child["id"])
    exam_id = opened["mock"]["id"]
    assert (opened["status"], opened["total"], opened["mock"]["status"]) == (
        "drafting",
        24,
        "drafting",
    )
    exam = wait_exam(app, exam_id)
    assert exam["status"] == "ready" and (exam["ok"], exam["failed"]) == (24, 0)
    assert exam["title"] == "中考风格模拟卷：六年级（预备班）数学（第 1 次）"
    assert [item["qtype"] for item in exam["items"]] == ["choice"] * 6 + ["fill"] * 11 + [
        "solve"
    ] * 7
    assert [item["score"] for item in exam["items"]][-7:] == [10, 10, 10, 12, 13, 13, 14]
    # 知识点轮着用：开头几道各考一个；档位一道比一道高。
    assert len({item["kp_id"] for item in exam["items"][:3]}) == 3
    assert exam["items"][17]["tier"] < exam["items"][23]["tier"] == 5
    # 平常的模拟卷不是押题卷：没有依据那一栏。
    assert (exam["mock"]["predict"], exam["mock"]["reasons"], exam["mock"]["papers"]) == (
        False,
        [],
        [],
    )
    assert exam["items"][0]["question"]["final_answer"] == "B"
    # 卷子上带着考试自己的事：中考卷、限时 100 分钟、满分 150 分。没有计时、交卷这些。
    info = exam["mock"]
    assert (info["style"], info["minutes"], info["total_score"], info["stretch"]) == (
        "中考",
        100,
        150,
        False,
    )
    assert not {"paper", "started_at", "finished_at"} & set(info)
    # 分几大题、每大题里是卷面上第几道，页面照着排。
    assert [(row["name"], [part["at"] for part in row["parts"]]) for row in info["sections"]] == [
        ("选择题", [1, 2, 3, 4, 5, 6]),
        ("填空题", list(range(7, 18))),
        ("解答题", list(range(18, 25))),
    ]
    # 模拟卷不在练习卷的列表里，有自己的列表。
    assert app.client.get("/api/worksheets", params={"student_id": child["id"]}).json() == []
    listed = app.client.get("/api/mocks", params={"student_id": child["id"]}).json()
    assert len(listed) == 1
    assert (listed[0]["ready"], listed[0]["total"], listed[0]["failed"]) == (24, 24, 0)
    assert listed[0]["title"] == exam["title"] and listed[0]["status"] == "ready"
    app.close()


def test_a_stretched_exam_is_one_tier_harder_and_can_narrow_to_some_chapters(tmp_path):
    app = App(tmp_path)
    app.script(*paper_script(), *paper_script())
    child = app.child("陈舟", grade=6)
    chapters = app.client.get(
        "/api/mocks/form", params={"student_id": child["id"], "subject": "math"}
    ).json()["chapters"]
    first = wait_exam(app, open_exam(app, child["id"])["mock"]["id"])
    chapter = next(row for row in chapters if row["kps"] > 0)
    second = wait_exam(
        app,
        open_exam(app, child["id"], chapters=[chapter["key"]], stretch=True)["mock"]["id"],
    )
    assert second["title"].endswith("（第 2 次）") and second["mock"]["stretch"] is True
    # 拔高：每一道都高一档，最高第 6 档。
    assert [item["tier"] for item in second["items"]] == [
        min(6, item["tier"] + 1) for item in first["items"]
    ]
    # 只考勾了的那一章：知识点都出自那一章。
    wanted = set(_chapter_kps(app, chapter["key"]))
    assert wanted and {item["kp_id"] for item in second["items"]} <= wanted
    app.close()


def _chapter_kps(app: App, key: str) -> list[str]:
    from app.kb import store as kb

    with app.container.db.session() as db:
        return [
            kp.id
            for chapter in kb.chapters_for_grade(db, 6, subject="math")
            if chapter["key"] == key
            for kp in chapter["kps"]
        ]


def test_a_question_that_could_not_be_made_leaves_a_hole_and_the_rest_is_still_printed(tmp_path):
    """个别题几回都没对上：卷子上空着这一道，页面上写着原因，其余的照常印。"""
    app = App(tmp_path)
    refused = js({"verdict": "fail", "reasons": ["条件自相矛盾"], "final_answer": "x=1"})
    # 第 24 题（压轴题）三稿都被验题员打回：压轴题比别的多给一回。
    script = paper_script()[:-2] + [DRAFT, refused, DRAFT, refused, DRAFT, refused]
    app.script(*script)
    child = app.child("陈舟", grade=6)
    exam_id = open_exam(app, child["id"])["mock"]["id"]
    exam = wait_exam(app, exam_id)
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 23, 1)
    last = exam["items"][-1]
    assert (last["at"], last["status"], last["question"]) == (24, "failed", None)
    assert "自相矛盾" in last["note"]
    listed = app.client.get("/api/mocks", params={"student_id": child["id"]}).json()
    assert (listed[0]["ready"], listed[0]["total"], listed[0]["failed"]) == (23, 24, 1)
    app.close()


def test_a_chinese_exam_follows_the_real_paper_and_each_part_sits_on_a_fitting_point(tmp_path):
    """中考语文卷：古诗文 34（默写 13、古诗 11、文言 10）、现代文 36、综合运用 20、写作 60。

    默写围着默写的知识点出，古诗鉴赏也围着背过的诗；一篇阅读算一道题，给出题员的话里带着
    “这是第几道”和按真题定的补充要求（几道小题）。
    """
    app = App(tmp_path)
    load(app, "chinese")
    app.provider = ByType()
    app.container.llm = app.provider
    child = app.child("陈舟", grade=6, subjects=["chinese"])
    opened = open_exam(app, child["id"], subject="chinese")
    exam = wait_exam(app, opened["mock"]["id"])
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 6, 0)
    assert [item["qtype"] for item in exam["items"]] == [
        "recite",
        "classical",
        "modern",
        "modern",
        "use",
        "writing",
    ]
    # 古诗文 34 分是默写 13 分加两篇文言文合着的 21 分（2024 年的真题没有单独考古诗）。
    assert [item["score"] for item in exam["items"]] == [13, 21, 14, 22, 20, 60]
    assert exam["title"] == "中考风格模拟卷：六年级（预备班）语文（第 1 次）"
    info = exam["mock"]
    assert (info["minutes"], info["total_score"], info["note"]) == (100, 150, "")
    assert [
        (row["name"], [part["label"] for part in row["parts"]]) for row in info["sections"]
    ] == [
        ("古诗文阅读", ["默写与运用", "阅读下文"]),
        ("现代文阅读", ["阅读下文", "阅读下文"]),
        ("综合运用", [""]),
        ("写作", [""]),
    ]
    items = exam["items"]
    # 默写是围着知识点出的单题；古诗鉴赏是成套的题，知识点只说是它优先围绕的那一个。
    assert items[0]["kp_name"].startswith(("古诗文默写", "古诗词曲默写", "课外古诗词诵读"))
    assert items[1]["focus"].startswith("文言文阅读")
    asked = next(text for text in app.provider.asked if "题型：" in text and "两篇文言文" in text)
    assert "6 道小题" in asked and "谈自己的看法" in asked
    assert items[5]["qtype_name"] == "作文" and items[5]["work"] == "essay"
    second = next(
        text for text in app.provider.asked if "题型：现代文阅读" in text and "这是第 2 道" in text
    )
    assert "四到五道小题" in second and "补充要求" in second
    app.close()


def test_an_english_exam_tells_the_setter_how_many_sub_questions_the_real_paper_has(tmp_path):
    """中考英语卷：听力 25（四节）、单项选择 15 题 15 分、语法词汇其余 30 分、阅读 50、写作 20。

    听力第四节照真题是“听对话填词”：补充要求说给了出题员。卷首说明家长照着参考答案里的材料读。
    """
    app = App(tmp_path)
    load(app, "english")
    app.provider = ByType()
    app.container.llm = app.provider
    child = app.child("陈舟", grade=6, subjects=["english"])
    opened = open_exam(app, child["id"], subject="english")
    exam = wait_exam(app, opened["mock"]["id"])
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 27, 0)
    scores = [item["score"] for item in exam["items"]]
    assert scores[:4] == [5, 5, 5, 10] and sum(scores[4:19]) == 15 and sum(scores) == 140
    info = exam["mock"]
    assert (info["minutes"], info["total_score"]) == (90, 140)
    assert "家长照着读两遍" in info["note"] and "听说测试" in info["note"]
    assert [part["label"] for part in info["sections"][0]["parts"]] == ["A", "B", "C", "D"]
    listening = [text for text in app.provider.asked if "题型：听力" in text]
    assert len(listening) == 4
    last = next(text for text in listening if "这是第 4 道" in text)
    assert "每空格限填一词" in last
    # 第一到三节没有补充要求的，不说那段话。
    assert all("补充要求" not in text for text in listening if "这是第 1 道" in text)
    app.close()


def test_history_and_politics_papers_are_open_book_and_say_which_kind_each_one_is(tmp_path):
    """中考历史：选择题 10 道共 20 分、材料分析题 2 道共 10 分，开卷 40 分钟、满分 30 分。
    中考道德与法治：三道综合题各 10 分，综合理解题、时政探究题、案例分析题各一道。
    初中的地理、生命科学只有合格考：说清楚没有中考那一份。
    """
    app = App(tmp_path)
    load(app, "history", "politics", "geography", "biology")
    app.provider = ByType()
    app.container.llm = app.provider
    child = app.child("陈舟", grade=8, subjects=["history", "politics"])
    opened = open_exam(app, child["id"], subject="history")
    exam = wait_exam(app, opened["mock"]["id"])
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 12, 0)
    assert [item["qtype"] for item in exam["items"]] == ["choice"] * 10 + ["material"] * 2
    assert [item["score"] for item in exam["items"]] == [2] * 10 + [5, 5]
    info = exam["mock"]
    assert (info["minutes"], info["total_score"]) == (40, 30) and "开卷" in info["note"]
    # 材料分析题是围着知识点出的单题，答案不唯一：由验题员核对参考答案。
    assert exam["items"][10]["kp_name"] and exam["items"][10]["qtype_name"] == "材料分析题"

    opened = open_exam(app, child["id"], subject="politics")
    exam = wait_exam(app, opened["mock"]["id"])
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 3, 0)
    assert [part["label"] for part in exam["mock"]["sections"][0]["parts"]] == [
        "综合理解题",
        "时政探究题",
        "案例分析题",
    ]
    asked = [text for text in app.provider.asked if "题型：综合题" in text]
    assert len(asked) == 3
    for kind, text in zip(["综合理解题", "时政探究题", "案例分析题"], asked, strict=True):
        assert f"这是一道{kind}" in text

    # 高一以上照等级考：选择题 20 道共 40 分，历史卷的综合题里最后一道是论述题，留一篇短文的地方。
    elder = app.child("陈溪", grade=10, subjects=["history"])
    form = app.client.get(
        "/api/mocks/form", params={"student_id": elder["id"], "subject": "history"}
    ).json()
    assert form["available"] and (form["style"], form["questions"], form["total_score"]) == (
        "高考",
        23,
        100,
    )
    opened = open_exam(app, elder["id"], subject="history")
    exam = wait_exam(app, opened["mock"]["id"])
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 23, 0)
    assert [(item["qtype"], item["score"], item["work"]) for item in exam["items"][-3:]] == [
        ("theme", 15, "lines"),
        ("theme", 20, "lines"),
        ("discuss", 25, "essay"),
    ]

    # 地理、生命科学不在中考里：七年级、八年级学是学的，中考那一份没有，说出原因来。
    younger = app.child("陈潮", grade=7, subjects=["geography"])
    for student_id, subject in ((younger["id"], "geography"), (child["id"], "biology")):
        form = app.client.get(
            "/api/mocks/form", params={"student_id": student_id, "subject": subject}
        ).json()
        assert form["available"] is False and "合格考" in form["reason"]
        refused = app.client.post("/api/mocks", json={"student_id": student_id, "subject": subject})
        assert refused.status_code == 422 and "合格考" in refused.json()["detail"]
    app.close()


def test_a_predicted_paper_follows_the_real_papers_and_tells_why_each_question_is_there(tmp_path):
    """押题卷：每一道考什么按真题的排法定（题库里的真题加历年卷面的排法），题目照旧新出。

    出题员多听到的只有“押题依据”那一段：常考什么、题库里哪一年哪一题考过、怎么考，还有“不要照抄原题”。
    家长在卷面上看到每一道的依据；这一科用不着多调一次模型。
    """
    app = App(tmp_path)
    load(app, "math", "history")
    app.provider = Noted()
    app.container.llm = app.provider
    senior = app.child("陈舟", grade=9, subjects=["math"])
    opened = open_exam(app, senior["id"], predict=True)
    exam = wait_exam(app, opened["mock"]["id"])
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 24, 0)
    assert exam["title"] == "中考押题卷：九年级（初三）数学（第 1 次）"
    info = exam["mock"]
    assert info["predict"] is True and len(info["reasons"]) == 24
    assert (info["papers"][0]["year"], info["papers"][0]["kind"]) == (2026, "公开转录")
    # 最后一道是几何压轴：围着圆的知识点出，依据里说清是照 2026 年卷第 24 题的排法。
    last = exam["items"][-1]
    assert any(word in last["kp_name"] for word in ("垂径", "圆心角", "弦", "相似"))
    assert "2026 年卷第 24 题" in info["reasons"][-1] and "圆" in info["reasons"][-1]
    assert "常考 实数" in info["reasons"][0]
    asked = next(text for text in app.provider.asked if "题型：解答题" in text and "垂径" in text)
    assert "押题依据" in asked and "不要照抄题库里或者任何一年的原题" in asked
    # 平常的模拟卷照旧：出题员听不到“押题依据”。
    plain = open_exam(app, senior["id"])
    exam = wait_exam(app, plain["mock"]["id"])
    assert exam["mock"]["predict"] is False and exam["mock"]["reasons"] == []
    assert exam["title"] == "中考风格模拟卷：九年级（初三）数学（第 2 次）"
    # 没有真题也没有排法的科目（中考历史）：开不了押题卷，开卷的页面上也这么说。
    form = app.client.get(
        "/api/mocks/form", params={"student_id": senior["id"], "subject": "history"}
    )
    assert form.json()["predict"] is False and form.json()["predict_basis"] == ""
    refused = app.client.post(
        "/api/mocks", json={"student_id": senior["id"], "subject": "history", "predict": True}
    )
    assert refused.status_code == 422 and "押题" in refused.json()["detail"]
    app.close()


def test_the_bank_never_hands_one_subject_another_subjects_question(tmp_path):
    """语文和英语都有“作文”，物理和化学都有“实验题”“综合题”。

    成套的题不绑知识点，题库里先找现成的时候只按题型找过：姐姐出过英语卷，
    弟弟的语文卷就从题库里拿走了那篇英语作文，放在作文位上（用示范题把十种卷子各出两遍的时候试出来的）。
    同一个孩子自己的卷子上用过的题不会再拿来，所以要在两个孩子之间试。
    """
    app = App(tmp_path)
    load(app, "english", "chinese")
    app.provider = ByType()
    app.container.llm = app.provider
    elder = app.child("陈溪", grade=6, subjects=["english"])
    english = wait_exam(app, open_exam(app, elder["id"], subject="english")["mock"]["id"])
    assert (english["status"], english["ok"]) == ("ready", 27)
    younger = app.child("陈舟", grade=6, subjects=["chinese"])
    asked = len(app.provider.asked)
    chinese = wait_exam(app, open_exam(app, younger["id"], subject="chinese")["mock"]["id"])
    assert (chinese["status"], chinese["ok"]) == ("ready", 6)
    with app.container.db.session() as db:
        subjects = {
            item.qtype: db.get(Question, item.question_id).subject
            for item in db.scalars(
                select(WorksheetItem).where(WorksheetItem.worksheet_id == chinese["id"])
            ).all()
            if item.question_id is not None
        }
    assert set(subjects.values()) == {"chinese"}, subjects
    # 英语卷里的题一道也没拿来用：语文卷七道都是新出的。
    assert len(app.provider.asked) - asked == 6
    app.close()


def test_a_whole_exam_being_made_at_once_does_not_freeze_the_app(tmp_path):
    """二十五道同时出：模型回话慢的时候，一整份卷子照样在几秒内出完，出的时候页面随时有人答。

    以前每一道等模型的时候都占着一条数据库连接，连接池不够的话，多出来的那一道会在事件循环上
    干等连接（默认等 30 秒），整个应用跟着卡住，这条测试会卡住不结束。现在等模型的时候不占连接
    （见 test_waiting_for_the_model_holds_no_database_connection）；这条留着，盯住页面随时有人答。
    """
    app = App(tmp_path)
    app.provider = Steady([])
    app.container.llm = app.provider
    child = app.child("陈舟", grade=6)
    exam_id = open_exam(app, child["id"])["mock"]["id"]
    # 出的时候一遍一遍地问进度：每一次都要马上有人答。
    slowest, deadline = 0.0, time.time() + 10
    while True:
        asked = time.time()
        exam = app.client.get(f"/api/mocks/{exam_id}").json()
        slowest = max(slowest, time.time() - asked)
        if exam["status"] != "drafting" or time.time() > deadline:
            break
        time.sleep(0.01)
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 24, 0), exam["status"]
    assert slowest < 2, f"出卷的时候有一次请求等了 {slowest:.1f} 秒才有人答"
    app.close()


def test_the_database_pool_covers_a_whole_paper_being_made_at_once():
    """连接数要比同时出的题数多出一截：页面的请求也要有连接用（见 app/db/base.py）。"""
    assert POOL_SIZE + POOL_OVERFLOW >= worksheets.PARALLEL + 8


class Watching(Steady):
    """等模型回话的那一刻，记下连接池借出去几条、最多有几道题一起在等。"""

    def __init__(self, pool) -> None:
        super().__init__([])
        self.pool = pool
        self.busy = 0
        self.most_busy = 0
        self.held = 0
        self.samples = 0

    async def chat(self, messages, **options):
        self.busy += 1
        self.most_busy = max(self.most_busy, self.busy)
        await asyncio.sleep(0.02)
        # 同时有八道以上在等的时候看：这一刻别的协程都停在等模型上，谁也不该抱着连接。
        if self.busy >= 8:
            self.samples += 1
            self.held = max(self.held, self.pool.checkedout())
        reply = await super().chat(messages, **options)
        self.busy -= 1
        return reply


def test_waiting_for_the_model_holds_no_database_connection(tmp_path):
    """等模型回话的那几十秒里，出题的一条数据库连接也不占。

    以前每一道题都抱着一条连接等模型回话：一张卷子几十道、几张卷子一起出，连接池就借光了，
    页面的请求排在后面干等（见 test_a_whole_exam_being_made_at_once_does_not_freeze_the_app）。
    现在出一道题分三段，各用各的短会话：先查，再等模型，最后落库（worksheets.Maker._one）。
    """
    app = App(tmp_path)
    watching = Watching(app.container.db.engine.pool)
    app.provider = app.container.llm = watching
    child = app.child("陈舟", grade=6)
    # 不从接口开卷：接口自己那一条连接不算在出题头上。卷子直接开，出题的任务放到应用的循环上。
    with app.container.db.session() as db:
        exam = mocks.create(db, db.get(Student, child["id"]), subject="math")
        exam_id, sheet_id = exam.id, exam.worksheet_id
    maker = app.container.get_maker()
    app.client.portal.call(maker.start, app.container.get_engine().runtime, sheet_id)
    deadline = time.time() + 10
    while maker.running(sheet_id) and time.time() < deadline:
        time.sleep(0.01)
    exam = app.client.get(f"/api/mocks/{exam_id}").json()
    assert (exam["status"], exam["ok"], exam["failed"]) == ("ready", 24, 0), exam["status"]
    assert watching.most_busy >= 20, "二十四道题没有一起在等，出题被什么东西卡住了"
    assert watching.samples >= 10, "看得太少了，这条测试没说明什么"
    assert watching.held == 0, f"等模型的时候，连接池里最多借出去 {watching.held} 条"
    app.close()


def test_an_exam_can_be_thrown_away_and_the_questions_it_made_stay_in_the_bank(tmp_path):
    app = App(tmp_path)
    app.script(*paper_script())
    child = app.child("陈舟", grade=6)
    opened = open_exam(app, child["id"])
    exam_id, sheet_id = opened["mock"]["id"], opened["id"]
    wait_exam(app, exam_id)
    assert app.client.delete(f"/api/mocks/{exam_id}").status_code == 204
    assert app.client.get("/api/mocks", params={"student_id": child["id"]}).json() == []
    assert app.client.get(f"/api/mocks/{exam_id}").status_code == 404
    assert app.client.get(f"/api/worksheets/{sheet_id}").status_code == 404
    assert app.client.delete(f"/api/mocks/{exam_id}").status_code == 404
    # 出好的题留在题库里：花过钱出的，以后练习卷还能用。
    with app.container.db.session() as db:
        made = db.scalar(
            select(func.count()).select_from(Question).where(Question.origin == "家长出题")
        )
    assert made == 24
    app.close()


def test_an_address_whose_number_is_not_a_number_gets_plain_words(tmp_path):
    """地址里的编号不是数字（/api/mocks/abc）：页面原样显示接口的话，所以接口给一句人话。"""
    app = App(tmp_path)
    reply = app.client.get("/api/mocks/abc")
    assert reply.status_code == 422 and reply.json()["detail"] == "地址里的编号不是数字"
    assert app.client.get("/api/papers/abc").json()["detail"] == "地址里的编号不是数字"
    # 别的校验错误（请求体里缺了东西）照旧给出明细。
    body = app.client.post("/api/mocks", json={"subject": "math"})
    assert body.status_code == 422 and isinstance(body.json()["detail"], list)
    app.close()


def test_a_subject_whose_map_stops_in_an_earlier_grade_still_gives_a_paper(tmp_path):
    """地理的高中内容在知识地图里都记在高一：高二、高三的孩子照样开得出高考地理卷，照高一的章出，
    开卷的页面上说一声；到了初中那一头（另一个学段）不往回找。"""
    app = App(tmp_path)
    load(app, "geography")
    elder = app.child("陈溪", grade=11, subjects=["geography"])
    form = app.client.get(
        "/api/mocks/form", params={"student_id": elder["id"], "subject": "geography"}
    ).json()
    assert form["available"] and form["style"] == "高考"
    assert form["scope"].startswith("知识地图里这一科的内容记到高一为止")
    assert form["chapters"] and all(row["kps"] > 0 for row in form["chapters"])
    child = app.child("陈舟", grade=9, subjects=["geography"])
    junior = app.client.get(
        "/api/mocks/form", params={"student_id": child["id"], "subject": "geography"}
    ).json()
    assert junior["available"] is False and "合格考" in junior["reason"]
    app.close()
