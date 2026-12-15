# 作者: Niles Yang，商用必究
"""配图：出题员说要图，画图员写画法，程序画出来，验题员顺便核对，图跟着题目进题库、发到页面上。"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import select

from app.agents.schemas import DraftQuestion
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
from app.llm.types import Thinking
from tests.test_engine import DRAFT, HELLO, HINT, KEEP_GOING, VERIFY, Rig, js, text_of

STEM = "如图，在 $\\triangle ABC$ 中 $AB=AC$，$AD\\perp BC$。求 $AD$ 的长。"
STEPS = ["$AB=AC$，$AD\\perp BC$，所以 $D$ 是 $BC$ 的中点", "算得 $AD=4$"]
FIGURED = js({"stem": STEM, "solution_steps": STEPS, "final_answer": "$x=2$", "figure": "both"})
SOLUTION_ONLY = js(
    {"stem": STEM, "solution_steps": STEPS, "final_answer": "$x=2$", "figure": "solution"}
)
DRAWN = js(GEOMETRY)
# 照上一稿改：验题员说 AB 和 AC 画得不一样长，画图员只把等长记号去掉，别的原样留着。
FIXED = js(
    {**GEOMETRY, "draw": [element for element in GEOMETRY["draw"] if element["what"] != "tick"]}
)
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
# 只要题目图、解答图空着的；解答图有、可是没写每一步对应解答的第几步的。
BARE = js({**GEOMETRY, "aux": []})
NO_AT = js(
    {
        **GEOMETRY,
        "aux": [
            {"what": "seg", "pts": ["A", "D"], "dash": True, "step": 1, "why": "作 AD⊥BC"},
            {
                "what": "text",
                "pts": [[3, 2]],
                "label": "4",
                "side": "right",
                "step": 1,
                "why": "标出 AD=4",
            },
        ],
    }
)
# B 摆到了镜像那一边（该从 A 往左下 233°，它写成 53°）：程序自己摆正，不退回去重画。
CROOKED = js(
    {
        **GEOMETRY,
        "points": {
            "A": [3, 4],
            "B": {"polar": ["A", 5, 53.13]},
            "C": [6, 0],
            "D": {"foot": ["A", "B", "C"]},
        },
    }
)
# 解答图两步，第二步漏写了 at（真实模型上高档出过两回：十来步里漏一步，就为这个重画了五六分钟）。
HALF_AT = js(
    {
        **GEOMETRY,
        "aux": [
            {"what": "seg", "pts": ["A", "D"], "dash": True, "step": 1, "at": 1, "why": "作 AD⊥BC"},
            {
                "what": "text",
                "pts": [[3, 2]],
                "label": "4",
                "side": "right",
                "step": 2,
                "why": "标出 AD=4",
            },
        ],
    }
)
# facts 里角的说法写错了顶点（真实模型上出过：点全对，十七条里错这一条）：程序换个顶点读，不打回。
SLIP = js({**GEOMETRY, "facts": [*GEOMETRY["facts"], "∠ABD=90°"]})
# B 的 polar 把距离和角度写反了（[A, 53.13, 5]：本意距离 5、角 53.13°）：程序对调，不退回去重画。
SWAPPED = js(
    {
        **GEOMETRY,
        "points": {
            "A": [3, 4],
            "B": {"polar": ["A", 53.13, 5]},
            "C": [6, 0],
            "D": {"foot": ["A", "B", "C"]},
        },
    }
)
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
    # 画图员一律高档；画不出来的时候，第二稿带着第一稿画不出来的原因。
    assert rig.provider.thinking_seen[1:3] == [Thinking(True, "high")] * 2
    assert "## 上一稿的毛病" in text_of(rig.seen[2][-1])
    # 都不行，出题员听到的是：这道题要配上图，改成不用看图的写法。
    assert "画图员画不出来（你说 BC=7，照你给的点算出来 BC=6" in text_of(rig.seen[3][-1])
    question = stored(container)
    assert question.stem == "解方程 $3x+1=7$" and question.figures is None
    # 打回的稿子、画不出的画法，在记录里都记成“改过”。
    assert [entry.status for entry in rig.log.entries[:3]] == ["rewritten"] * 3


async def test_when_the_first_drawing_fails_the_second_one_carries_the_reason_and_is_used(
    container, child
):
    """第一稿程序画不出来：带着原因再画一回，画成了这道题就配上图。"""
    rig = Rig(container, [FIGURED, WRONG, DRAWN, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")

    assert rig.roles() == ["出题员", "画图员", "画图员", "验题员", "教练"]
    assert rig.provider.thinking_seen[1:3] == [Thinking(True, "high")] * 2
    assert "## 上一稿的毛病" in text_of(rig.seen[2][-1])
    question = stored(container)
    assert question.figures["need"] == "both"
    assert "## 这道题的配图" in text_of(rig.seen[3][-1])  # 验题员照常拿到图的清单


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
    rig = Rig(container, [FIGURED, DRAWN, MISMATCHED, FIGURED, FIXED, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")

    assert rig.roles() == ["出题员", "画图员", "验题员", "出题员", "画图员", "验题员", "教练"]
    assert "配图和题目对不上：图里 AB 和 AC 画得不一样长" in text_of(rig.seen[3][-1])
    assert "验题员看了图的文字清单，说：图里 AB 和 AC 画得不一样长" in text_of(rig.seen[4][-1])
    # 题目没换：第二稿是照上一稿改的，上一稿的画法和意见一起给了画图员，不再给例子。
    revised = text_of(rig.seen[4][-1])
    assert "## 上一稿的画法" in revised and '{"what": "seg", "pts": ["A", "D"]' in revised
    assert "照上一稿改，不要从头另画" in revised and "## 例子" not in revised
    assert [change.rule for entry in rig.log.entries for change in entry.changes].count(
        "figure_revised"
    ) == 1
    assert [
        change.note
        for entry in rig.log.entries
        for change in entry.changes
        if change.rule == "figure_revised"
    ] == ["上一稿 8 样，原样留着 7 样，改了或新加了 0 样，去掉了 1 样；点 4 个改成 4 个"]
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
# 同一道几何题，照片里没有图（打字带来的，或者拍的就是纯文字）。
NO_NOTE = js({"stem": STEM, "has_figure": False, "figure_note": "", "unclear": []})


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


async def test_a_brought_question_whose_photo_has_a_figure_only_gets_a_solution_figure(
    container, child
):
    """照片里本来就有图的（孩子核对过“图里有什么”）：不单独另画一张题目图摆出来，只出解答图
    （用户定的，2026-12-15）。底下的图形程序照样画，解答图在它上面一步一步加线。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, DRAWN, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    # 教练照常先开口；图在后台画：录入、标注、解题、教练之后，才是画图员和核对它的验题员。
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"] == {
        "where": "item",
        "question_id": None,
        "item_id": item["id"],
        "state": "ready",
        "need": "solution",
        "steps": 1,
        "shown": 0,
        "notes": ["作 AD⊥BC；标出 AD=4"],
    }
    # 题目文字不动：题目图不摆了，页面照 item.figure 出提示和解答的图；画法存在题目卡上，不进题库。
    assert item["stem"] == STEM and "/figures/" not in item["stem"]
    with container.db.session() as db:
        kept = db.get(SessionItem, item["id"])
        assert kept.stem == STEM and kept.question_id is None
        assert drawing.svg_of(drawing.stored(db, kept), "solution-1").startswith("<svg")
    # 画图员拿到了题目原来的图的描述，照着它画底（不叫他画题目图）；核对的时候只被问图。
    said = text_of(rig.seen[4][-1])
    assert "## 题目原来的图" in said and NOTE in said
    assert "只出解答图，不单独摆题目图" in said and "底下的图形（draw）照它画" in said
    checked = text_of(rig.seen[5][-1])
    assert "不用解题" in checked and "这道题的配图" in checked
    assert "题目原来的图在学生拍的照片里，应用照着重画了一张当底，不单独摆出来" in checked
    assert "题目图画了" not in checked
    # 教练讲的时候知道图里画了什么：题目原来的图在照片里，不叫他让学生去看一张并不存在的题目图。
    await rig.engine.say(practice_id, "我看看图")
    said = text_of(rig.seen[-1][-1])
    brief = said[said.index("## 这道题配的图") :]
    assert "题目原来的图在学生拍的照片里，应用没有单独另画" in brief
    assert "题目图画了" not in brief and "题目图在" not in brief
    assert "你给提示的话下面，紧跟着一张画到那一步的图" in brief
    assert "图上还没有加线，你这句话下面还没有图" in brief


async def test_a_brought_question_whose_photo_only_needs_the_question_figure_gets_none(
    container, child
):
    """照片里本来就有图、验题员说只要题目图的：图已经在照片里了，一张都不画，画图员不用请。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("question"), HELLO])
    practice_id = await bring_own(rig, child)
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练"]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"] is None and item["stem"] == STEM
    with container.db.session() as db:
        assert db.get(SessionItem, item["id"]).figures is None


async def test_a_question_without_a_figure_in_the_photo_still_gets_both_figures(container, child):
    """照片里没有图的（打字带来的、拍的就是纯文字）：验题员说两种都要，照旧两种都画。"""
    rig = Rig(container, [NO_NOTE, TAG_OWN, solved("both"), HELLO, DRAWN, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"]["need"] == "both" and item["figure"]["steps"] == 1
    assert "题目原来的图" not in text_of(rig.seen[4][-1])
    assert "题目不带图" not in text_of(rig.seen[5][-1])  # 验题员拿到的是题目图的清单
    await rig.engine.say(practice_id, "我看看图")
    brief = text_of(rig.seen[-1][-1]).split("## 这道题配的图")[1]
    assert "题目图在对话里、教练第一句话的下面" in brief


async def test_the_figure_of_a_brought_question_grows_with_hints_and_is_whole_with_the_solution(
    container, child
):
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, DRAWN, CHECKED, HINT, HINT])
    practice_id = await bring_own(rig, child)
    item_id = rig.engine.view(practice_id)["item"]["id"]
    assert rig.engine.view(practice_id)["item"]["solution_steps"] == []  # 没点“看解答”
    # 以前存的画法没写每一步对应解答的第几步（现在这样的画法会被打回去重画，可老图还在）。
    with container.db.session() as db:
        kept = db.get(SessionItem, item_id)
        program = kept.figures["program"]
        kept.figures = {
            **kept.figures,
            "program": {
                **program,
                "aux": [{k: v for k, v in e.items() if k != "at"} for e in program["aux"]],
            },
        }
        db.commit()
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
        [READ_OWN, TAG_OWN, solved("both"), HELLO, WRONG, DRAWN, OFF, FIXED, OFF],
    )
    practice_id = await bring_own(rig, child)
    # 画不出来带着原因重画；画出来了验题员说对不上，带着意见再来一回；还不对就不出图。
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
    # 解题辅导里画图、核对都是高档。
    assert rig.provider.thinking_seen[4:] == [Thinking(True, "high")] * 5
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"] is None and item["stem"] == STEM
    assert "验题员说图和题目对不上：图里 AB 和 AC 画得不一样长" in text_of(rig.seen[7][-1])
    # 原因留在题目卡上，以后查得着；取图的接口回“没有这张图”。
    with container.db.session() as db:
        kept = db.get(SessionItem, item["id"])
        assert kept.figures["status"] == "failed" and "AB 和 AC" in kept.figures["why"]
        assert drawing.stored(db, kept) is None


async def test_when_both_drawings_of_a_round_fail_it_tries_again_with_the_reason(container, child):
    """解题辅导里一回合的两稿程序都画不出来：带着原因再来一回，画成了照常核对、照常出图。"""
    rig = Rig(
        container,
        [READ_OWN, TAG_OWN, solved("both"), HELLO, WRONG, WRONG, DRAWN, CHECKED, KEEP_GOING],
    )
    practice_id = await bring_own(rig, child)
    assert rig.roles() == [
        "录入员",
        "标注员",
        "验题员",
        "教练",
        "画图员",
        "画图员",
        "画图员",
        "验题员",
    ]
    assert rig.engine.view(practice_id)["item"]["figure"]["state"] == "ready"
    assert "上一回没画成" in text_of(rig.seen[6][-1])
    assert rig.provider.thinking_seen[4:] == [Thinking(True, "high")] * 4


async def test_a_point_set_down_the_wrong_way_is_straightened_here_not_sent_back(container, child):
    """点摆到了镜像那一边：程序换个方向试，说法都对得上就用摆正以后的，画图员只请了一回。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, CROOKED, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    [entry] = [entry for entry in rig.log.entries if entry.role == "画图员"]
    assert entry.status == "rewritten" and [change.rule for change in entry.changes] == [
        "figure_straightened"
    ]
    assert "B 从距离 5、角 53.13°改成距离 5、角 233.13°" in entry.changes[0].note
    assert rig.engine.view(practice_id)["item"]["figure"]["state"] == "ready"


async def test_distances_and_angles_written_back_to_front_are_swapped_here_not_sent_back(
    container, child
):
    """polar 的距离和角度写反了：程序对调，说法对得上就用对调以后的，画图员只请了一回。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, SWAPPED, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    [entry] = [entry for entry in rig.log.entries if entry.role == "画图员"]
    assert [change.rule for change in entry.changes] == ["figure_straightened"]
    # 先整个对调（B 是唯一按角度定的点），再发现它还在镜像那一边。
    assert entry.changes[0].note == (
        "距离和角度写反了，对调了：B；B 从距离 5、角 53.13°改成距离 5、角 233.13°"
    )
    assert rig.engine.view(practice_id)["item"]["figure"]["state"] == "ready"


async def test_a_figure_for_a_brought_question_is_drawn_and_checked_carefully(container, child):
    """解题辅导里的图在后台画，没人等：解答只有两步的简单题也一律高档画、高档核对
    （用户定的：正确性第一，速度第二）。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, DRAWN, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    assert rig.provider.thinking_seen[4:6] == [Thinking(True, "high")] * 2
    assert rig.engine.view(practice_id)["item"]["figure"]["state"] == "ready"


async def test_a_solution_step_that_lost_its_place_is_placed_here_not_sent_back(container, child):
    """解答图里有一步没写对应解答的第几步：程序照旁边一步的位置替它补上，画图员只请了一回。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, HALF_AT, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    [entry] = [entry for entry in rig.log.entries if entry.role == "画图员"]
    assert entry.status == "rewritten"
    assert [change.rule for change in entry.changes] == ["figure_placed"]
    assert entry.changes[0].note == "解答图的第 2 步没写 at，摆在解答第 1 步后面"
    with container.db.session() as db:
        kept = db.scalar(select(SessionItem).where(SessionItem.session_id == practice_id))
        assert [element["at"] for element in kept.figures["program"]["aux"]] == [1, 1]
    assert rig.engine.view(practice_id)["item"]["figure"]["steps"] == 2


async def test_an_angle_fact_with_the_wrong_vertex_is_read_here_not_sent_back(container, child):
    """画图员把角的说法写错了顶点：程序换个顶点读，读得通就按读得通的算，画图员只请了一回。"""
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, SLIP, CHECKED, KEEP_GOING])
    practice_id = await bring_own(rig, child)
    assert rig.roles() == ["录入员", "标注员", "验题员", "教练", "画图员", "验题员"]
    [entry] = [entry for entry in rig.log.entries if entry.role == "画图员"]
    assert [change.rule for change in entry.changes] == ["fact_reworded"]
    assert "∠ABD=90° 应是 ∠ADB=90°" in entry.changes[0].note
    assert rig.engine.view(practice_id)["item"]["figure"]["state"] == "ready"


SEAT = DraftQuestion(stem=STEM, solution_steps=STEPS, final_answer="$AD=4$", figure="both")
LINE = {"what": "seg", "pts": ["A", "D"], "dash": True, "why": "作 AD⊥BC"}


@pytest.mark.parametrize(
    ("aux", "seats", "note"),
    [
        (
            [{**LINE, "step": 1, "at": 1}, {**LINE, "step": 2}],
            [1, 1],
            ["解答图的第 2 步没写 at，摆在解答第 1 步后面"],
        ),
        (
            [{**LINE, "step": 1}, {**LINE, "step": 2, "at": 2}],
            [2, 2],
            ["解答图的第 1 步没写 at，摆在解答第 2 步后面"],
        ),
        (
            [
                {**LINE, "step": 1, "at": 2},
                {**LINE, "step": 2},
                {**LINE, "step": 3, "why": "又一步"},
            ],
            [2, 2, 2],
            [
                "解答图的第 2 步没写 at，摆在解答第 2 步后面",
                "解答图的第 3 步没写 at，摆在解答第 2 步后面",
            ],
        ),
        (
            [{**LINE, "step": 1, "at": 1}, {**LINE, "step": 2, "at": 5}],
            [1, 2],
            ["解答图的第 2 步把 at 写成了 5，解答只有 2 步，摆在解答第 2 步后面"],
        ),
    ],
    ids=["漏了后面一步", "漏了第一步", "连着漏两步", "写得超出了解答的步数"],
)
def test_a_solution_step_without_its_place_is_placed_beside_its_neighbours(aux, seats, note):
    """解答只有两步。漏写的照前面最近一步摆，前面没有照后面的；写超了的摆在最后一步后面。"""
    placed = drawing._seat(SEAT, Figure(**{**GEOMETRY, "aux": aux}))
    assert [element.at for element in placed[0].aux] == seats
    assert placed[1] == note


@pytest.mark.parametrize(
    ("need", "aux"),
    [
        ("both", []),
        ("both", [{**LINE, "step": 1}]),  # 一步 at 都没写：没处照，只能带着原因打回
        ("question", [LINE]),
    ],
    ids=["没有解答图", "一步都没写", "只要题目图"],
)
def test_nothing_to_place_a_solution_step_by_is_still_sent_back(need, aux):
    draft = DraftQuestion(stem=STEM, solution_steps=STEPS, final_answer="$AD=4$", figure=need)
    assert drawing._seat(draft, Figure(**{**GEOMETRY, "aux": aux})) is None


async def test_a_figure_the_verifier_rejects_twice_is_given_up_after_one_more_try(container, child):
    """验题员说对不上，带着意见再画一回就到头了（每回最多两稿，不再来第三回）。"""
    rig = Rig(
        container,
        [
            READ_OWN,
            TAG_OWN,
            solved("both"),
            HELLO,
            DRAWN,
            OFF,
            FIXED,
            OFF,
        ],
    )
    practice_id = await bring_own(rig, child)
    assert rig.roles() == [
        "录入员",
        "标注员",
        "验题员",
        "教练",
        "画图员",
        "验题员",
        "画图员",
        "验题员",
    ]
    assert "验题员说图和题目对不上" in text_of(rig.seen[6][-1])
    with container.db.session() as db:
        kept = db.scalar(select(SessionItem).where(SessionItem.session_id == practice_id))
        assert kept.figures["status"] == "failed"
        assert "验题员说图和题目对不上" in kept.figures["why"]


@pytest.mark.parametrize(
    ("thin", "words"),
    [(BARE, "要的是解答图，可 aux 里一步都没有"), (NO_AT, "没写 at")],
    ids=["没有解答图", "没写对应解答的第几步"],
)
async def test_a_solution_figure_that_is_missing_or_unplaced_is_sent_back(
    container, child, thin, words
):
    """要的是解答图，画图员只画了题目图，或者没写每一步对应解答的第几步：图和题目对得上，
    程序以前挑不出毛病，可解答里就没有一步文字一步图了（真实模型上出过）。带着原因打回去重画。"""
    rig = Rig(
        container, [READ_OWN, TAG_OWN, solved("both"), HELLO, thin, DRAWN, CHECKED, KEEP_GOING]
    )
    practice_id = await bring_own(rig, child)
    assert rig.roles() == [
        "录入员",
        "标注员",
        "验题员",
        "教练",
        "画图员",
        "画图员",
        "验题员",
    ]
    assert words in text_of(rig.seen[5][-1])
    bounced = [entry.changes[0].rule for entry in rig.log.entries if entry.changes]
    assert bounced == ["figure_undrawn", "figure_revised"]
    # 第二稿照被退回的那一稿改：上一稿的画法也在请求里。
    assert "## 上一稿的画法" in text_of(rig.seen[5][-1])
    assert rig.engine.view(practice_id)["item"]["figure"]["steps"] == 1


async def test_when_drawing_crashes_the_page_stops_saying_the_figure_is_being_drawn(
    container, child, monkeypatch
):
    """画图这一路出了没料到的错（真实模型上出过：画法里一个没定义的点让核对崩了）：
    “正在画”也要收掉，写明出了错；不然页面上一直写着“图正在画”。"""

    async def boom(*args, **kwargs):
        raise RuntimeError("测试用的意外错误")

    monkeypatch.setattr(drawing, "for_own_question", boom)
    rig = Rig(container, [READ_OWN, TAG_OWN, solved("both"), HELLO, DRAWN])
    practice_id = await bring_own(rig, child)
    with container.db.session() as db:
        kept = db.scalar(select(SessionItem).where(SessionItem.session_id == practice_id))
        assert kept.figures["status"] == "failed"
        assert "画图的时候出了错：RuntimeError" in kept.figures["why"]
    assert rig.engine.view(practice_id)["item"]["figure"] is None


async def test_a_figure_redrawn_after_a_complaint_can_still_be_used(container, child):
    # 照片里没有图的题：验题员说只要题目图，就照旧只画题目图（照片里有图的只要题目图就不画了）。
    rig = Rig(container, [NO_NOTE, TAG_OWN, solved("question"), HELLO, DRAWN, OFF, FIXED, CHECKED])
    practice_id = await bring_own(rig, child)
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"]["state"] == "ready" and item["figure"]["need"] == "question"
    # 只要题目图的：解答图不跟着提示走。
    assert item["figure"]["steps"] == 0
    await rig.engine.hint(practice_id, 2)
    assert rig.engine.view(practice_id)["item"]["figure"]["shown"] == 0


# ---------- 被打回的只改不重画（用户定的，2026-12-15） ----------

# 出题员重新出的另一道题（题干不一样）：上一张图对不上新题，画图员从头画。
OTHER = js(
    {
        "stem": "如图，在 $\\triangle ABC$ 中 $AB=AC=5$，$BC=6$。求 $BC$ 边上的高。",
        "solution_steps": STEPS,
        "final_answer": "$x=2$",
        "figure": "both",
    }
)


async def test_when_the_setter_changes_the_question_the_figure_is_drawn_from_scratch(
    container, child
):
    rig = Rig(container, [FIGURED, DRAWN, MISMATCHED, OTHER, DRAWN, VERIFY, HELLO])
    await rig.engine.start(student_id=child, kp_id="M6-01")
    assert rig.roles() == ["出题员", "画图员", "验题员", "出题员", "画图员", "验题员", "教练"]
    again = text_of(rig.seen[4][-1])
    # 意见照旧带到；题换了，上一稿的画法不带，例子照旧给。
    assert "验题员看了图的文字清单" in again
    assert "## 上一稿的画法" not in again and "## 例子" in again
    assert not [c for e in rig.log.entries for c in e.changes if c.rule == "figure_revised"]


async def test_a_revision_that_changes_nothing_is_asked_for_again_without_bothering_the_verifier(
    container,
    child,
):
    """叫它照上一稿改，它交回来的和上一稿一模一样：毛病还在。不拿这张没变的图去占验题员几分钟，
    直接再叫它改一回；改了才拿去核对。"""
    rig = Rig(
        container,
        [NO_NOTE, TAG_OWN, solved("both"), HELLO, DRAWN, OFF, DRAWN, FIXED, CHECKED],
    )
    practice_id = await bring_own(rig, child)
    # 画图员三次（第二回交了一模一样的），验题员只两回。
    assert rig.roles() == [
        "录入员",
        "标注员",
        "验题员",
        "教练",
        "画图员",
        "验题员",
        "画图员",
        "画图员",
        "验题员",
    ]
    again = text_of(rig.seen[7][-1])
    assert "一模一样" in again and "图里 AB 和 AC 画得不一样长" in again  # 原来的毛病还带着
    notes = [c.note for e in rig.log.entries for c in e.changes if c.rule == "figure_undrawn"]
    assert notes == [drawing.UNCHANGED]
    item = rig.engine.view(practice_id)["item"]
    assert item["figure"]["state"] == "ready" and item["figure"]["need"] == "both"


async def test_a_revision_that_never_changes_is_given_up_without_another_check(
    container,
    child,
):
    """两回都交一模一样的：照上一稿改这条道走不通，这一回就不出图（宁可没有图，不能给错的图）。
    没变的图不拿去让验题员再看一遍。"""
    rig = Rig(
        container,
        [NO_NOTE, TAG_OWN, solved("both"), HELLO, DRAWN, OFF, DRAWN, DRAWN, FIXED, CHECKED],
    )
    practice_id = await bring_own(rig, child)
    # 画图员三次：第一稿、改（一样）、再改（一样）；验题员只两回（解题、核对第一稿）。
    assert rig.roles() == [
        "录入员",
        "标注员",
        "验题员",
        "教练",
        "画图员",
        "验题员",
        "画图员",
        "画图员",
    ]
    notes = [c.note for e in rig.log.entries for c in e.changes if c.rule == "figure_undrawn"]
    assert notes == [drawing.UNCHANGED] * 2
    with container.db.session() as db:
        kept = db.scalar(select(SessionItem).where(SessionItem.session_id == practice_id))
        assert kept.figures["status"] == "failed"
        assert "验题员说图和题目对不上" in kept.figures["why"] and "一模一样" in kept.figures["why"]
    assert rig.engine.view(practice_id)["item"]["figure"] is None
