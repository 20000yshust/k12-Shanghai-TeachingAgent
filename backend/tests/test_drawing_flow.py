"""配图：出题员说要图，画图员写画法，程序画出来，验题员顺便核对，图跟着题目进题库、发到页面上。"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import select

from app.db.models import (
    ArtifactKind,
    KnowledgePoint,
    KpGradeRequirement,
    Question,
    SessionItem,
    SessionTurn,
    Student,
)
from app.figures import Figure, build, render
from app.figures.examples import GEOMETRY
from app.figures.markers import item_marker, marker, strip
from app.harness import drawing
from tests.test_engine import DRAFT, HELLO, HINT, KEEP_GOING, VERIFY, Rig, js, text_of

STEM = "如图，在 $\\triangle ABC$ 中 $AB=AC$，$AD\\perp BC$。求 $AD$ 的长。"
STEPS = ["$AB=AC$，$AD\\perp BC$，所以 $D$ 是 $BC$ 的中点", "算得 $AD=4$"]
FIGURED = js({"stem": STEM, "solution_steps": STEPS, "final_answer": "$x=2$", "figure": "both"})
SOLUTION_ONLY = js(
    {"stem": STEM, "solution_steps": STEPS, "final_answer": "$x=2$", "figure": "solution"}
)
DRAWN = js(GEOMETRY)
# 题目自己不说“如图”，只是解答要画图（学生先自己画）。
UNFIGURED = js(
    {
        "stem": "在 $\\triangle ABC$ 中 $AB=AC$，$AD\\perp BC$。求 $AD$ 的长。",
        "solution_steps": STEPS,
        "final_answer": "$x=2$",
        "figure": "solution",
    }
)
WRONG = js({**GEOMETRY, "facts": ["BC=7"]})  # 说的长度和点对不上，程序画不出来
MISMATCHED = js(
    {
        "verdict": "pass",
        "reasons": [],
        "solution_steps": ["略"],
        "final_answer": "x=2",
        "figure_problem": "图里 AB 和 AC 画得不一样长",
    }
)


@pytest.fixture
def child(container):
    with container.db.session() as db:
        student = Student(name="陈舟", nickname="小舟", grade=6)
        db.add_all(
            [
                student,
                KnowledgePoint(id="M6-01", grade=6, name="一元一次方程", position=1),
                KpGradeRequirement(kp_id="M6-01", grade=6, requirement="掌握", tier_cap=4),
            ]
        )
        db.commit()
        return student.id


def stored(container) -> Question:
    with container.db.session() as db:
        return db.scalars(select(Question)).one()


async def test_a_question_that_needs_a_figure_gets_one_and_the_verifier_is_told_what_it_shows(
    container, child
):
    rig = Rig(container, [FIGURED, DRAWN, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    assert rig.roles() == ["出题员", "画图员", "验题员", "教练"]
    # 画图员拿到题目、解答和要画哪一种图，还带着样例。
    said = text_of(rig.seen[1][-1])
    assert "## 题目\n" + STEM in said and "## 这次要画什么\n题目图写进 draw" in said
    assert "## 例子" in said and "你是画图员" in text_of(rig.seen[1][0])
    # 验题员看不到图，拿到的是图的文字清单。
    checked = text_of(rig.seen[2][-1])
    assert "## 这道题的配图" in checked and "程序照画法量出来的：AB=5、AC=5、BC=6" in checked
    assert "解答图分 1 步加上去的：1. 作 AD⊥BC；标出 AD=4" in checked
    # 指图的记号不发给任何角色。
    assert all("![](" not in text_of(message) for seen in rig.seen for message in seen)

    question = stored(container)
    assert question.figures["need"] == "both"
    assert question.figures["program"]["points"]["D"] == {"foot": ["A", "B", "C"]}
    assert question.stem == f"{STEM}\n{marker(question.id, 'question')}"
    assert question.solution_steps == [*STEPS[:1], f"{STEPS[1]}\n{marker(question.id, 'solution')}"]
    # 学生看到的题目带着图，题里的“如图”这回是有的。
    assert rig.engine.view(practice_id)["item"]["stem"] == question.stem
    assert all(entry.status == "accepted" for entry in rig.log.entries)


async def test_when_the_draftsman_cannot_draw_it_the_question_is_sent_back_and_redone_without(
    container, child
):
    rig = Rig(container, [FIGURED, WRONG, WRONG, DRAFT, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")

    # 画不成带着原因再试一回；两回都不行才打回。
    assert rig.roles() == ["出题员", "画图员", "画图员", "出题员", "验题员", "教练"]
    # 画不出来的时候，第二稿带着第一稿画不出来的原因。
    assert "## 上一稿的毛病" in text_of(rig.seen[2][-1])
    # 两稿都不行，出题员听到的是：这道题要配上图，改成不用看图的写法。
    assert "画图员画不出来（你说 BC=7，照你给的点算出来 BC=6）" in text_of(rig.seen[3][-1])
    question = stored(container)
    assert question.stem == "解方程 $3x+1=7$" and question.figures is None
    # 打回的稿子、画不出的画法，在记录里都记成“改过”。
    assert [entry.status for entry in rig.log.entries[:3]] == ["rewritten"] * 3


async def test_a_solution_figure_that_cannot_be_drawn_is_simply_left_out(container, child):
    rig = Rig(container, [UNFIGURED, WRONG, WRONG, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")

    assert rig.roles() == ["出题员", "画图员", "画图员", "验题员", "教练"]
    question = stored(container)
    assert question.stem == json.loads(UNFIGURED)["stem"]  # 题目原样，没有指图的记号
    assert question.solution_steps == STEPS and question.figures is None


async def test_a_figure_the_verifier_says_does_not_match_is_redrawn_with_its_complaint(
    container, child
):
    rig = Rig(container, [FIGURED, DRAWN, MISMATCHED, FIGURED, DRAWN, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")

    assert rig.roles() == ["出题员", "画图员", "验题员", "出题员", "画图员", "验题员", "教练"]
    assert "配图和题目对不上：图里 AB 和 AC 画得不一样长" in text_of(rig.seen[3][-1])
    assert "验题员看了图的文字清单，说：图里 AB 和 AC 画得不一样长" in text_of(rig.seen[4][-1])
    assert stored(container).figures["need"] == "both"


async def test_see_the_figure_is_still_refused_when_only_the_solution_has_one(container, child):
    rig = Rig(container, [SOLUTION_ONLY, DRAWN, VERIFY, DRAFT, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")

    assert rig.roles() == ["出题员", "画图员", "验题员", "出题员", "验题员", "教练"]
    assert "题目写着“如图”，可这道题没有配上图" in text_of(rig.seen[3][-1])
    assert stored(container).stem == "解方程 $3x+1=7$"


def test_markers_go_away_before_any_model_sees_the_text():
    text = f"{STEM}\n{marker(7, 'question')}"
    assert strip(text) == STEM
    step = f"算得 $AD=4$\n{marker(7, 'solution')}"
    assert strip(f"第一步\n{step}") == "第一步\n算得 $AD=4$"
    # 别的图片、别的地址不动。
    keep = "![照片](/api/artifacts/3.png) 不是记号"
    assert strip(keep) == keep


def test_the_figure_is_served_as_a_picture(client):
    with client.app.state.container.db.session() as db:
        question = Question(
            subject="math",
            stem=STEM,
            solution_steps=STEPS,
            final_answer="4",
            figures={"program": GEOMETRY, "need": "both"},
        )
        db.add(question)
        db.commit()
        db.refresh(question)
        plain = Question(subject="math", stem="没有图的题", solution_steps=STEPS, final_answer="4")
        db.add(plain)
        db.commit()
        db.refresh(plain)
        ids = question.id, plain.id

    base = f"/api/questions/{ids[0]}/figures"
    question = client.get(f"{base}/question.svg")
    assert question.status_code == 200
    assert question.headers["content-type"].startswith("image/svg+xml") and "<svg" in question.text
    assert "#b03a2e" not in question.text  # 题目图里没有辅助线
    for name in ("solution.svg", "solution-1.svg", "solution-9.svg"):
        assert "#b03a2e" in client.get(f"{base}/{name}").text
    assert ">4</text>" in client.get(f"{base}/solution-1.svg").text  # 解答里才标的数
    assert ">4</text>" not in question.text
    for missing in (f"{base}/nope.svg", f"/api/questions/{ids[1]}/figures/question.svg"):
        assert client.get(missing).status_code == 404


def test_a_drawing_that_stopped_working_is_not_served_as_a_broken_picture(client):
    with client.app.state.container.db.session() as db:
        question = Question(
            subject="math",
            stem=STEM,
            solution_steps=STEPS,
            final_answer="4",
            figures={"program": {**GEOMETRY, "points": {"A": [1e12, 0]}}, "need": "both"},
        )
        db.add(question)
        db.commit()
        db.refresh(question)
        qid = question.id
    assert client.get(f"/api/questions/{qid}/figures/question.svg").status_code == 404


def test_the_same_question_is_still_recognised_with_and_without_its_marker():
    from app.harness.pipelines import same_question

    assert same_question(f"{STEM}\n{marker(3, 'question')}", STEM)
    assert same_question(f"{STEPS[1]}\n{marker(3, 'solution')}", STEPS[1])
    assert not same_question(STEM, "另一道题")


def test_a_program_that_was_stored_draws_again():
    built = build(Figure(**GEOMETRY))
    assert render(built, upto=0).count("#b03a2e") == 0 and render(built).count("#b03a2e") > 0


# ---------- 解题辅导：学生带来的题，讲的时候配图 ----------

NOTE = "等腰三角形 ABC，A 在上，D 在 BC 的中点，AD 竖着"
READ_OWN = js({"stem": STEM, "has_figure": True, "figure_note": NOTE, "unclear": []})
TAG_OWN = js(
    {"kp_ids": ["M6-01"], "difficulty_tier": 2, "question_type": "解答题", "confidence": 0.9}
)
PLAIN = js({"stem": "解方程 $2x=3$", "has_figure": False, "figure_note": "", "unclear": []})


def solved(figure: str) -> str:
    """验题员解这道题，顺手说讲的时候要不要配图。"""
    return js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": STEPS,
            "final_answer": "$AD=4$",
            "key_idea": "三线合一",
            "figure": figure,
        }
    )


# 核对图的时候验题员只被问图：不解题。
CHECKED = js(
    {
        "verdict": "pass",
        "reasons": [],
        "solution_steps": [],
        "final_answer": "",
        "figure_problem": "",
    }
)
OFF = js(
    {
        "verdict": "pass",
        "reasons": [],
        "solution_steps": [],
        "final_answer": "",
        "figure_problem": "图里 AB 和 AC 画得不一样长",
    }
)


async def bring_own(rig, child: int) -> int:
    """孩子拍一道题来，确认读得对；等后台的图跑完，回这次练习的编号。"""
    practice_id = await rig.engine.start(
        student_id=child, artifact_id=rig.photo(child, ArtifactKind.QUESTION_PHOTO)
    )
    await rig.engine.confirm(
        practice_id, rig.engine.view(practice_id)["confirmation"]["id"], status="accepted"
    )
    await asyncio.gather(*list(rig.engine._tasks))
    return practice_id


async def test_a_brought_question_gets_a_figure_to_explain_with(container, child):
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, DRAWN, CHECKED, KEEP_GOING])
    practice_id = (
        await bring_own(child if False else child, child) if False else await bring_own(rig, child)
    )
    # 教练照常先开口；图在后台画：录入、标注、解题、教练之后，才是画图员和核对它的验题员。
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"] == {
        "where": "item",
        "question_id": None,
        "item_id": item["id"],
        "state": "ready",
        "need": "both",
        "steps": 1,
        "shown": 0,
        "notes": ["作 AD⊥BC；标出 AD=4"],
    }
    # 题目文字不动：题目图摆在对话里，页面照 item.figure 取；画法存在题目卡上，不进题库。
    assert item["stem"] == STEM and "/figures/" not in item["stem"]
    with container.db.session() as db:
        kept = db.get(SessionItem, item["id"])
        assert kept.stem == STEM and kept.question_id is None
        assert drawing.svg_of(drawing.stored(db, kept), "question").startswith("<svg")
        assert drawing.svg_of(drawing.stored(db, kept), "solution-1").startswith("<svg")
    # 画图员拿到了题目原来的图的描述；核对的时候只被问图。
    said = text_of(rig.seen[4][-1])
    assert "## 题目原来的图" in said and NOTE in said and "题目图写进 draw" in said
    assert "不用解题" in text_of(rig.seen[5][-1]) and "这道题的配图" in text_of(rig.seen[5][-1])
    # 教练讲的时候知道图里画了什么。
    await rig.engine.say(practice_id, "我看看图")
    said = text_of(rig.seen[-1][-1])
    # 教练知道图摆在对话里（不在题目卡上），讲的时候指得着：提示的图就贴在它这句话下面。
    brief = said[said.index("## 这道题配的图") :]
    assert "题目图画了：" in brief and "题目图在对话里、教练第一句话的下面" in brief
    assert "你给提示的话下面，紧跟着一张画到那一步的图" in brief
    assert "图上还没有加线，你这句话下面还没有图" in brief
    assert "题目下面" not in brief


async def test_the_figure_of_a_brought_question_grows_with_hints_and_is_whole_with_the_solution(
    container, child
):
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, DRAWN, CHECKED, HINT, HINT])
    practice_id = await bring_own(rig, child)
    item_id = rig.engine.view(practice_id)["item"]["id"]
    assert rig.engine.view(practice_id)["item"]["solution_steps"] == []  # 没点“看解答”
    await rig.engine.hint(practice_id, 1)
    await rig.engine.hint(practice_id, 2)
    # 只有一道辅助线的：第一级提示还只提问，第二级才画出来。
    assert rig.engine.view(practice_id)["item"]["figure"]["shown"] == 1
    await rig.engine.view_solution(practice_id)
    # 题目卡上的参考解答不带图；对话里参考解答那一句，最后一步后面是完整的图（画法没写每一步对应
    # 解答的第几步，就不逐步摆）。存着的那句话不动，不带记号。
    view = rig.engine.view(practice_id)
    assert view["item"]["solution_steps"] == STEPS
    [card] = [turn for turn in view["turns"] if turn["kind"] == "solution"]
    assert f"2. {STEPS[1]}\n{item_marker(item_id, 'solution')}\n\n最终答案" in card["text"]
    with container.db.session() as db:
        kept = db.scalar(
            select(SessionTurn).where(
                SessionTurn.session_id == practice_id, SessionTurn.kind == "solution"
            )
        )
        assert kept is not None and "![](" not in kept.text
        assert f"2. {STEPS[1]}\n\n最终答案" in kept.text
    said = text_of(rig.seen[-1][-1])
    assert "他看过解答了，参考解答里带着完整的图" in said


# 画图员写了每一步对应解答的第几步：两步解答，各有一张图。
PLACED = {
    **GEOMETRY,
    "aux": [
        {"what": "seg", "pts": ["A", "D"], "dash": True, "step": 1, "why": "作 AD⊥BC", "at": 1},
        {
            "what": "text",
            "pts": [[3, 2]],
            "label": "4",
            "side": "right",
            "step": 2,
            "why": "标出 AD=4",
            "at": 2,
        },
    ],
}


async def test_each_step_of_the_reference_solution_carries_the_figure_of_that_step(
    container, child
):
    rig = Rig(
        container, [READ_OWN, TAG_OWN, solved("both"), HELLO, js(PLACED), CHECKED, HINT, HINT]
    )
    practice_id = await bring_own(rig, child)
    item_id = rig.engine.view(practice_id)["item"]["id"]
    assert rig.engine.view(practice_id)["item"]["figure"]["notes"] == ["作 AD⊥BC", "标出 AD=4"]
    await rig.engine.hint(practice_id, 1)
    await rig.engine.hint(practice_id, 2)
    # 他要提示的那两句：带上那一级提示画到了第几步，页面把图贴在提示后面。两步的图分三级给，
    # 第一、二级都只画到第一步，第三级才画到第二步。
    asked = [
        turn["meta"]
        for turn in rig.engine.view(practice_id)["turns"]
        if turn["kind"] == "note" and turn["meta"]
    ]
    assert asked == [{"level": 1, "figure": 1}, {"level": 2, "figure": 1}]
    await rig.engine.view_solution(practice_id)
    [card] = [turn for turn in rig.engine.view(practice_id)["turns"] if turn["kind"] == "solution"]
    # 一步文字一步图：每一步后面紧跟那一步的图。
    assert card["text"] == "\n".join(
        [
            "关键思路：三线合一",
            "",
            f"1. {STEPS[0]}",
            item_marker(item_id, "solution-1"),
            f"2. {STEPS[1]}",
            item_marker(item_id, "solution-2"),
            "",
            "最终答案：$AD=4$",
        ]
    )


async def test_a_question_that_reads_fine_without_a_figure_is_not_drawn(container, child):
    rig = Rig(container, [PLAIN, TAG_OWN, solved("none"), HELLO])
    practice_id = await bring_own(rig, child)
    # 画图员一次都没被叫；页面上没有“图正在画”，题目文字照旧。
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练"]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"] is None and item["stem"] == "解方程 $2x=3$"


async def test_a_figure_the_verifier_does_not_vouch_for_is_not_shown(container, child):
    rig = Rig(
        container,
        [READ_OWN, TAG_OWN, solved("both"), HELLO, WRONG, DRAWN, OFF, DRAWN, OFF],
    )
    practice_id = await bring_own(rig, child)
    # 画不出来带着原因重画；画出来了验题员说对不上，带着意见再画一次；还不对就不出图。
    assert rig.roles() == [
        "录入员",
        "标注员",
        "验题员",
        "教练",
        "画图员",
        "画图员",
        "验题员",
        "画图员",
        "验题员",
    ]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"] is None and item["stem"] == STEM
    assert "验题员说图和题目对不上：图里 AB 和 AC 画得不一样长" in text_of(rig.seen[7][-1])
    # 原因留在题目卡上，以后查得着；取图的接口回“没有这张图”。
    with container.db.session() as db:
        kept = db.get(SessionItem, item["id"])
        assert kept.figures["status"] == "failed" and "AB 和 AC" in kept.figures["why"]
        assert drawing.stored(db, kept) is None


async def test_a_figure_redrawn_after_a_complaint_can_still_be_used(container, child):
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("question"), HELLO, DRAWN, OFF, DRAWN, CHECKED])
    practice_id = await bring_own(rig, child)
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"]["state"] == "ready" and item["figure"]["need"] == "question"
    # 只要题目图的：解答图不跟着提示走。
    assert item["figure"]["steps"] == 0
    await rig.engine.hint(practice_id, 2)
    assert rig.engine.view(practice_id)["item"]["figure"]["shown"] == 0
