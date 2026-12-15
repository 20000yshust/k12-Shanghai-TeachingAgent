# 作者: Niles Yang，商用必究
"""教练放松：做到一半可以先给教练看，想问就问，开口要提示也算数。都不批改、不算作答、不多调模型。"""

from __future__ import annotations

import pytest

from app.db.models import ArtifactKind, KnowledgePoint, KpGradeRequirement, Student, TurnKind
from app.harness import guards
from app.harness.drawing import shown_steps
from app.harness.sessions import EngineError
from app.harness.store import get_session, list_turns
from tests.test_drawing_flow import DRAWN, FIGURED
from tests.test_engine import DRAFT, HELLO, VERIFY, Rig, grading_json, js, text_of

LOOK = js({"reply": "这一步没问题，接着往下。", "next_action": "continue_problem"})
ECHO = js({"reply": "对，$x=2$ 没错。接着往下想。", "next_action": "continue_problem"})
HINT1 = js({"reply": "先看看含 x 的项在哪边。", "next_action": "give_hint", "hint_level": 1})
HINT2 = js({"reply": "把含 x 的项移到一边。", "next_action": "give_hint", "hint_level": 2})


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


async def test_half_finished_work_is_shown_to_the_coach_without_being_graded(container, child):
    rig = Rig(container, [DRAFT, VERIFY, HELLO, LOOK])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    await rig.engine.draft(practice_id, text="移项，得 $3x=6$，下一步我还没想好")

    # 只多一次教练，没有批改员。
    assert rig.roles() == ["出题员", "验题员", "教练", "教练"]
    said = text_of(rig.seen[3][-1])
    assert "## 学生给你看的过程" in said and "移项，得 $3x=6$" in said
    view = rig.engine.view(practice_id)
    assert view["item"]["attempts"] == 0 and view["item"]["grading"] is None
    assert [turn["text"] for turn in view["turns"][-2:]] == [
        "移项，得 $3x=6$，下一步我还没想好",
        "这一步没问题，接着往下。",
    ]


async def test_the_coach_may_confirm_what_the_student_wrote(container, child):
    rig = Rig(container, [DRAFT, VERIFY, HELLO, ECHO])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    await rig.engine.draft(practice_id, text="我算出来 $x=2$，对吗")

    # 话里带着答案，可那是学生自己写的：不算漏答案，这句照说。
    assert rig.engine.view(practice_id)["turns"][-1]["text"] == "对，$x=2$ 没错。接着往下想。"
    assert all(entry.status == "accepted" for entry in rig.log.entries)


async def test_asking_for_a_hint_in_words_counts_as_clicking_the_next_hint(container, child):
    rig = Rig(container, [DRAFT, VERIFY, HELLO, HINT1, HINT2])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    await rig.engine.draft(practice_id, text="不会")

    item = rig.engine.view(practice_id)["item"]
    assert item["max_hint_level"] == 1 and item["figure"] is None  # 这道题没有解答图
    with container.db.session() as db:
        notes = [
            turn.text
            for turn in list_turns(db, get_session(db, practice_id))
            if turn.kind == TurnKind.NOTE
        ]
    assert "（你开口要了提示，这是第 1 级）" in notes

    await rig.engine.draft(practice_id, text="给点提示")
    assert rig.engine.view(practice_id)["item"]["max_hint_level"] == 2


def test_only_a_short_plea_for_help_counts():
    assert guards.wants_hint("不会") and guards.wants_hint("给点提示")
    assert guards.wants_hint("下一步怎么做？")
    # 写了一串过程、顺口说不会：那是给你看的半成品，不是点提示。说想换题的也不算。
    assert not guards.wants_hint(
        "我先用勾股定理算出斜边是 13，然后设那边为 x，列方程 3x 加 5 等于 13，然后不会了"
    )
    assert not guards.wants_hint("这题太难了，换一题")


async def test_a_photo_of_half_finished_work_is_read_before_the_coach_sees_it(container, child):
    rig = Rig(container, [DRAFT, VERIFY, HELLO, js({"lines": ["3x=6"], "unclear": []}), LOOK])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")
    photo = rig.photo(child, ArtifactKind.WORK_PHOTO)

    await rig.engine.draft(practice_id, artifact_id=photo)

    assert rig.roles() == ["出题员", "验题员", "教练", "录入员", "教练"]
    assert "3x=6" in text_of(rig.seen[4][-1])
    assert rig.engine.view(practice_id)["item"]["attempts"] == 0


async def test_a_photo_nobody_can_read_is_asked_for_again(container, child):
    rig = Rig(container, [DRAFT, VERIFY, HELLO, "", LOOK])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    await rig.engine.draft(practice_id, artifact_id=rig.photo(child, ArtifactKind.WORK_PHOTO))

    # 录入员那几次空回话（连同重试）之后，最后一次调用才是教练的。
    assert "可是没认出上面写的字" in text_of(rig.seen[-1][-1])


async def test_nothing_to_show_is_refused(container, child):
    rig = Rig(container, [DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")
    with pytest.raises(EngineError):
        await rig.engine.draft(practice_id, text="   ")


async def test_work_that_is_right_so_far_is_not_reported_as_a_mistake(container, child):
    partial = grading_json(
        final_correct=False, first=None, error_type="other", steps=(("3×4=12", True, ""),)
    )
    rig = Rig(container, [DRAFT, VERIFY, HELLO, partial, LOOK])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    await rig.engine.submit(practice_id, text="3×4=12")

    # 以前这里告诉教练的是“第 1 步先出了问题”，其实没错，只是没做完。
    assert "写出来的步骤都对，只是还没做完" in text_of(rig.seen[4][-1])
    assert "先出了问题" not in text_of(rig.seen[4][-1])


async def test_the_figure_in_a_hint_is_drawn_step_by_step(container, child):
    rig = Rig(container, [FIGURED, DRAWN, VERIFY, HELLO, HINT1, HINT2])
    practice_id = await rig.engine.start(student_id=child, kp_id="M6-01")

    figure = rig.engine.view(practice_id)["item"]["figure"]
    assert figure == {
        "where": "question",  # 图存在题库那道题上
        "question_id": figure["question_id"],
        "item_id": rig.engine.view(practice_id)["item"]["id"],
        "state": "ready",
        "need": "both",
        "steps": 1,
        "shown": 0,
        "notes": ["作 AD⊥BC；标出 AD=4"],
    }

    await rig.engine.hint(practice_id, 1)
    # 只有一道辅助线的，第一级提示还只提问，图上不加线。
    view = rig.engine.view(practice_id)
    assert view["item"]["figure"]["shown"] == 0
    # 他要提示的那一句：这一级图上没有加线，就不带“画到第几步”。
    assert [turn["meta"] for turn in view["turns"] if turn["kind"] == "note"] == [{"level": 1}]

    await rig.engine.hint(practice_id, 2)
    assert rig.engine.view(practice_id)["item"]["figure"]["shown"] == 1
    said = text_of(rig.seen[5][-1])
    assert "## 这道题配的图" in said and "图上画到第 1 步，你这句话下面就摆着这张图" in said
    # 题库的题：题目图在题目卡上题目下面；提示的图贴在对话里的提示后面。
    assert "题目图在题目卡上、题目下面" in said
    assert "你给提示的话下面，紧跟着一张画到那一步的图" in said
    assert "全图的步骤是：1. 作 AD⊥BC；标出 AD=4" in said


def test_hints_are_spread_over_the_steps_of_the_figure():
    assert [shown_steps(level, 1) for level in (0, 1, 2, 3)] == [0, 0, 1, 1]
    assert [shown_steps(level, 2) for level in (0, 1, 2, 3)] == [0, 1, 1, 2]
    assert [shown_steps(level, 3) for level in (0, 1, 2, 3)] == [0, 1, 2, 3]
    assert [shown_steps(level, 4) for level in (0, 1, 2, 3)] == [0, 1, 3, 4]
