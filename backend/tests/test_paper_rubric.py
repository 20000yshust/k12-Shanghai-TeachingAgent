# 作者: Niles Yang，商用必究
"""拍来的卷子上，答案不唯一的题（作文、阅读、简答）也按采分点批。

老师给了分的：分照老师给的记，采分点只说分丢在哪；改一稿升格也不动卷面上的分。
老师没给的：分和对错由采分点来。模型按剧本来。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import KnowledgePoint, Mistake, Student
from app.harness import papers, qtypes
from app.packs import list_subject_packs, load_subject_pack
from tests.test_engine import js
from tests.test_papers import BOX1, Rig, locate, page

CKP = "C8-0101"
STEM = "阅读下面的文章，说说作者为什么喜欢那个院子。"
FIRST = "因为院子里有他小时候的事。"
SECOND = (
    "院子里有两样东西：一棵桂花树、一口水缸。桂花树是他爷爷种的，水缸边是他夏天乘凉的地方。"
    "这些都是他童年的记忆。"
)
TAG = js({"kp_ids": [CKP], "difficulty_tier": 3, "question_type": "现代文阅读", "confidence": 0.8})
SOLUTION = js(
    {
        "verdict": "pass",
        "reasons": [],
        "solution_steps": [
            "先写院子里的两样东西：桂花树、水缸",
            "再写这两样东西和他的家人、童年的关系",
        ],
        "final_answer": "因为院子里的一草一木都连着他的家人和童年。",
        "key_idea": "从景写到情",
    }
)
NOTE = "只写了“小时候的事”，没说是哪一件"
ADVICE = "先补上两样东西和家人的关系。"
DIAGNOSIS = js(
    {
        "findings": [{"kp_id": CKP, "status": "shaky", "evidence": "第 1 题只拿到一部分分"}],
        "focus": [CKP],
    }
)
INSIGHT = js(
    {
        "what_practised": [],
        "errors": [],
        "effective_explanations": [],
        "student_mood": "",
        "next_suggestion": "",
        "memory_notes": [{"text": "阅读题只答了一句，没展开", "kp_id": CKP}],
    }
)


def rubric(got: tuple[bool, bool, bool]) -> str:
    """一道 15 分的阅读题的采分点：5 + 7 + 3。没拿到的第一条写着缺什么。"""
    points = [
        {"point": text, "got": taken, "value": value}
        for text, taken, value in zip(
            ("写出院子里的两样东西", "两样东西和他的家人、童年的关系", "结尾点出“喜欢”"),
            got,
            (5, 7, 3),
            strict=True,
        )
    ]
    missed = next((point for point in points if not point["got"]), None)
    if missed is not None:
        missed["note"] = NOTE
    return js(
        {
            "points": points,
            "score_got": sum(point["value"] for point in points if point["got"]),
            "advice": ADVICE,
        }
    )


RUBRIC_FIRST = rubric((True, False, False))  # 5 分
RUBRIC_SECOND = rubric((True, True, False))  # 12 分
RUBRIC_FULL = rubric((True, True, True))  # 15 分


def item_of(number: str, *, answer: str, mark: str = "", full: float | None = None, got=None):
    return {
        "number": number,
        "box": BOX1,
        "continued": False,
        "stem": STEM,
        "options": [],
        "kind": "solve",
        "figure_note": "",
        "student_answer": answer,
        "teacher_mark": mark,
        "score_full": full,
        "score_got": got,
        "unclear": [],
    }


def sheet(*questions: dict) -> str:
    return page(*questions, title="八年级语文期中卷")


@pytest.fixture
def reader(container):
    """八年级、学语文的孩子，知识库里有一个阅读的知识点。"""
    with container.db.session() as db:
        child = Student(name="陈舟", nickname="小舟", grade=8, selected_subjects=["chinese"])
        db.add_all(
            [
                child,
                KnowledgePoint(
                    id=CKP,
                    grade=8,
                    name="现代文阅读",
                    chapter="第 1 章 阅读",
                    position=1,
                    subject="chinese",
                ),
            ]
        )
        db.commit()
        return child.id


async def enter(rig: Rig, student_id: int) -> tuple[int, dict]:
    """拍一份语文卷子进来，走到等家长核对那一步。"""
    paper_id = rig.engine.start_paper(
        student_id=student_id, artifact_ids=[rig.page(student_id)], subject="chinese"
    )
    await rig.engine.intake(paper_id)
    return paper_id, rig.engine.paper_view(paper_id)


async def confirm(rig: Rig, paper_id: int, view: dict, items: list[dict]) -> dict:
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=items
    )
    return rig.engine.paper_view(paper_id)


# ---------- 老师给了分的 ----------


async def test_a_teacher_scored_open_answer_is_broken_down_and_the_score_stays(container, reader):
    rig = Rig(
        container,
        [
            sheet(item_of("1", answer=FIRST, mark="△", full=15, got=9)),
            locate(96, 204),
            TAG,
            SOLUTION,
            RUBRIC_FIRST,
            DIAGNOSIS,
            INSIGHT,
        ],
    )
    paper_id, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    # 对错还是老师的，照旧要家长核对；多出来的是按采分点看的样子。
    assert (first["mark"], first["mark_source"], first["must_check"]) == (
        "partial",
        "teacher",
        True,
    )
    rubric = first["grading"]["rubric"]
    assert (rubric["score_source"], rubric["score_full"], rubric["score_got"]) == (
        "teacher",
        15,
        5,
    )
    assert rubric["full_assumed"] is False
    assert [(point["got"], point["value"]) for point in rubric["points"]] == [
        (True, 5),
        (False, 7),
        (False, 3),
    ]
    assert rubric["points"][1]["note"] == NOTE
    assert rubric["drafts"] == [
        {"text": FIRST, "points": rubric["points"], "score_got": 5, "advice": ADVICE}
    ]
    # 分照老师给的记：批改员按采分点算出来的 5 分只是参考，不往卷面上写。
    assert (first["score_got"], first["score_full"]) == (9, 15)
    # 答案不唯一的题不再让批改员按对错判一遍：按采分点批的那一次顶上了。
    assert rig.roles() == ["录入员", "录入员", "标注员", "验题员", "批改员"]
    assert "按采分点批改" in rig.seen[-1][0]["content"]
    assert "## 满分\n15 分" in rig.seen[-1][-1]["content"]

    stored = (await confirm(rig, paper_id, view, [{**first, "mark_checked": True}]))["items"][0]
    assert (stored["mark"], stored["score_got"], stored["score_full"]) == ("partial", 9, 15)
    assert stored["rubric"]["score_source"] == "teacher"
    with container.db.session() as db:
        kept = db.scalars(select(Mistake).where(Mistake.student_id == reader)).all()
    assert len(kept) == 1  # 没拿满分的照旧进错题本


async def test_a_second_draft_on_a_teacher_scored_answer_is_kept_but_the_paper_score_stays(
    container, reader
):
    rig = Rig(
        container,
        [
            sheet(item_of("1", answer=FIRST, mark="△", full=15, got=6)),
            locate(96, 204),
            TAG,
            SOLUTION,
            RUBRIC_FIRST,
            DIAGNOSIS,
            INSIGHT,
            RUBRIC_SECOND,
        ],
    )
    paper_id, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    view = await confirm(rig, paper_id, view, [{**first, "mark_checked": True}])
    answer = await rig.engine.revise_paper_item(paper_id, view["items"][0]["id"], SECOND)
    # 第二稿按采分点是 12 分，比老师给的 6 分高；卷面上记的还是 6 分：那是学校卷面上的分数。
    assert (answer["ok"], answer["score_got"]) == (True, 6)
    item = rig.engine.paper_view(paper_id)["items"][0]
    assert item["student_answer"] == SECOND
    assert (item["score_got"], item["mark"]) == (6, "partial")
    rubric = item["rubric"]
    assert [draft["score_got"] for draft in rubric["drafts"]] == [5, 12]
    assert rubric["best"] == 12 and rubric["score_source"] == "teacher"
    assert rubric["score_got"] == 12  # 最近这一稿的


async def test_when_the_rubric_cannot_be_done_a_teacher_scored_answer_is_left_as_it_was(
    container, reader
):
    rig = Rig(
        container,
        [
            sheet(item_of("1", answer=FIRST, mark="✗", full=15, got=0)),
            locate(96, 204),
            TAG,
            SOLUTION,
            "",
            DIAGNOSIS,
            INSIGHT,
        ],
    )
    _, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    # 批不出来：老师的分和对错照旧，什么都没多记。
    assert (first["mark"], first["mark_source"], first["score_got"]) == ("wrong", "teacher", 0)
    assert "rubric" not in (first.get("grading") or {})
    assert "mark_note" not in first


async def test_a_teacher_scored_full_mark_answer_gets_no_rubric(container, reader):
    # 老师判了全对：用不着说分丢在哪，参考解答也照旧先不解。
    rig = Rig(
        container,
        [sheet(item_of("1", answer=FIRST, mark="✓", full=15, got=15)), locate(96, 204), TAG],
    )
    _, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    assert (first["mark"], first["mark_source"]) == ("correct", "teacher")
    assert rig.roles() == ["录入员", "录入员", "标注员"]


# ---------- 老师没给分的 ----------


async def test_an_open_answer_nobody_scored_gets_its_mark_and_score_from_the_rubric(
    container, reader
):
    rig = Rig(
        container,
        [
            sheet(item_of("1", answer=FIRST, full=15)),
            locate(96, 204),
            TAG,
            SOLUTION,
            RUBRIC_FIRST,
            DIAGNOSIS,
            INSIGHT,
            RUBRIC_SECOND,
            RUBRIC_FULL,
        ],
    )
    paper_id, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    # 卷面上印着满分 15：按采分点拿到 5 分，是部分对。不用家长核对（不是老师写的记号）。
    assert (first["mark"], first["mark_source"], first["must_check"]) == (
        "partial",
        "system",
        False,
    )
    assert (first["score_got"], first["score_full"]) == (5, 15)
    assert first["grading"]["rubric"]["score_source"] == "rubric"
    stored = (await confirm(rig, paper_id, view, [first]))["items"][0]
    assert (stored["mark"], stored["score_got"]) == ("partial", 5)
    # 老师没给分的，升格以后卷面上的分跟着涨：第二稿 12 分。
    await rig.engine.revise_paper_item(paper_id, stored["id"], SECOND)
    item = rig.engine.paper_view(paper_id)["items"][0]
    assert (item["score_got"], item["mark"], item["rubric"]["best"]) == (12, "partial", 12)
    # 改到满分：改判做对。
    await rig.engine.revise_paper_item(paper_id, stored["id"], SECOND + "所以他对这个院子有感情。")
    item = rig.engine.paper_view(paper_id)["items"][0]
    assert (item["score_got"], item["mark"]) == (15, "correct")
    assert [draft["score_got"] for draft in item["rubric"]["drafts"]] == [5, 12, 15]


async def test_without_a_printed_full_score_the_mark_is_decided_on_an_assumed_scale(
    container, reader
):
    rig = Rig(
        container,
        [
            sheet(item_of("1", answer=FIRST)),
            locate(96, 204),
            TAG,
            SOLUTION,
            RUBRIC_SECOND,
            DIAGNOSIS,
            INSIGHT,
        ],
    )
    _, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    # 卷面上没印满分：按 10 分算（采分点 5+7+3 折成 10），只用来定对错；这个分不往卷面上记。
    rubric = first["grading"]["rubric"]
    assert rubric["full_assumed"] is True and rubric["score_full"] == 10
    assert [point["value"] for point in rubric["points"]] == [3.3, 4.7, 2.0]
    assert rubric["score_got"] == 8.0  # 拿到前两条：3.3 + 4.7
    assert (first["mark"], first["mark_source"]) == ("partial", "system")  # 8 / 10，不到 85%
    assert (first["score_got"], first["score_full"]) == (None, None)


async def test_when_the_rubric_cannot_be_done_and_nobody_scored_it_a_person_is_asked(
    container, reader
):
    rig = Rig(
        container,
        [
            sheet(item_of("1", answer=FIRST, full=15)),
            locate(96, 204),
            TAG,
            SOLUTION,
            "",
            DIAGNOSIS,
            INSIGHT,
        ],
    )
    _, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    # 没批出来就不给分、不算错：标成没能判断，请家长给个分。
    assert (first["mark"], first["mark_source"], first["score_got"]) == ("none", "none", None)
    assert first["mark_note"] == papers.RUBRIC_UNDONE_NOTE
    assert "rubric" not in (first.get("grading") or {})


async def test_an_open_answer_with_nothing_written_is_simply_blank(container, reader):
    rig = Rig(container, [sheet(item_of("1", answer="", full=15)), locate(96, 204), TAG])
    _, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    assert (first["mark"], first["mark_source"]) == ("blank", "code")
    assert "批改员" not in rig.roles()


# ---------- 家长核对时改了作答 ----------


async def test_when_the_parent_rewrites_the_answer_the_old_rubric_is_not_stored(container, reader):
    script = [
        sheet(item_of("1", answer=FIRST, mark="△", full=15, got=9)),
        locate(96, 204),
        TAG,
        SOLUTION,
        RUBRIC_FIRST,
        DIAGNOSIS,
        INSIGHT,
    ]
    rig = Rig(container, script)
    paper_id, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    assert first["grading"]["rubric"]["drafts"][0]["text"] == FIRST
    # 录入员少读了一半，家长照卷面补全了：按采分点批的是少了一半的那一份，不能跟着入库。
    edited = {**first, "mark_checked": True, "student_answer": SECOND}
    stored = (await confirm(rig, paper_id, view, [edited]))["items"][0]
    assert stored["rubric"] is None and stored["graded_correct"] is None
    # 只改对错、分数的，采分点照旧留着。
    rig = Rig(container, script)
    paper_id, view = await enter(rig, reader)
    first = view["draft"]["items"][0]
    edited = {**first, "mark_checked": True, "score_got": 7}
    stored = (await confirm(rig, paper_id, view, [edited]))["items"][0]
    assert (stored["score_got"], stored["rubric"]["score_source"]) == (7, "teacher")


# ---------- 哪些题算答案不唯一 ----------


def test_the_type_names_that_are_graded_by_rubric_points():
    assert "作文" in qtypes.subjective_names("chinese", "中考")
    assert "现代文阅读" in qtypes.subjective_names("chinese", "高考")
    # 数学解答题答案唯一，照旧按步骤批。
    assert qtypes.subjective_names("math", "中考") == frozenset()
    assert "作文" in qtypes.subjective_names("english", "中考")
    assert "概要写作" in qtypes.subjective_names("english", "高考")


def test_every_pack_lets_the_tagger_name_its_open_ended_types():
    """录卷时标注员只能从学科包的题型名单里挑。名单里没有“作文”“阅读”，卷面上就认不出它们。"""
    for subject in list_subject_packs():
        names = set(load_subject_pack(subject).notes.question_types.split("、"))
        for stage in ("中考", "高考"):
            missing = qtypes.subjective_names(subject, stage) - names
            assert not missing, f"{subject}（{stage}）的题型名单里缺 {missing}"


def test_an_item_counts_as_open_ended_only_with_a_type_a_saying_and_a_solution():
    chinese = type("Paper", (), {"subject": "chinese", "grade": 8})()
    maths = type("Paper", (), {"subject": "math", "grade": 8})()
    item = {"question_type": "现代文阅读", "student_answer": FIRST, "solution_steps": ["先写……"]}
    assert papers.open_ended(item, chinese) is True
    assert papers.open_ended(item, maths) is False
    assert papers.open_ended({**item, "question_type": "默写题"}, chinese) is False
    assert papers.open_ended({**item, "student_answer": ""}, chinese) is False
    assert papers.open_ended({**item, "student_answer": "[看不清]"}, chinese) is False
    assert papers.open_ended({**item, "solution_steps": []}, chinese) is False
