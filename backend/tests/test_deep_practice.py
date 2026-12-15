# 作者: Niles Yang，商用必究
"""练得更深一层：做对了回顾一步、混合盲测、热身题、受挫时调档、
练习里的错题进错题本、组合题按错步归因。模型按剧本来，数都是代码数的。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db.models import (
    KnowledgePoint,
    KpGradeRequirement,
    KpPrerequisite,
    Mistake,
    Student,
    StudentKpState,
    TierChange,
)
from app.harness import guards, mistakes
from app.harness.sessions import EngineError
from app.llm.usage import utcnow
from tests.test_engine import (
    CORRECT,
    DRAFT,
    FINISH,
    HELLO,
    NEXT,
    SUMMARY,
    VERIFY,
    Rig,
    grading_json,
    js,
    text_of,
)

EQUATIONS, FRACTIONS = "M6-01", "M6-02"
WRONG = grading_json()  # 第 2 步运算失误
GRADE_LINE = "没有全对，第 2 步先出了点问题（运算失误）。再试试。"


@pytest.fixture
def family(container):
    """一个六年级的、一个八年级的（初中了，家长放手一半：第一次交错先让他自己查）。
    分数运算是学一元一次方程要先会的。"""
    with container.db.session() as db:
        young, teen = (
            Student(name="陈舟", nickname="小舟", grade=6),
            Student(name="陈岚", nickname="小岚", grade=8),
        )
        db.add_all(
            [
                young,
                teen,
                KnowledgePoint(
                    id=EQUATIONS, grade=6, name="一元一次方程", position=1, chapter="第 2 章 方程"
                ),
                KnowledgePoint(
                    id=FRACTIONS, grade=6, name="分数运算", position=1, chapter="第 1 章 数"
                ),
                KpPrerequisite(kp_id=EQUATIONS, prerequisite_id=FRACTIONS),
                KpGradeRequirement(kp_id=EQUATIONS, grade=6, requirement="掌握", tier_cap=6),
                KpGradeRequirement(kp_id=FRACTIONS, grade=6, requirement="掌握", tier_cap=6),
            ]
        )
        db.commit()
        return young.id, teen.id


def steady(db, student_id: int, kp_id: str, *, tier: int = 3, rating: float = 3.2, ago: int = 0):
    """一个练稳了的知识点。ago 是隔了多少天没练。"""
    row = StudentKpState(
        student_id=student_id,
        kp_id=kp_id,
        rating=rating,
        tier=tier,
        attempts=3,
        correct=3,
        streak=3,
        last_practised_at=utcnow() - timedelta(days=ago),
    )
    db.add(row)
    db.commit()
    return row


def states(container, student_id: int) -> dict[str, StudentKpState]:
    with container.db.session() as db:
        rows = db.scalars(
            select(StudentKpState).where(StudentKpState.student_id == student_id)
        ).all()
        return {row.kp_id: row for row in rows}


def tier_changes(container, student_id: int) -> list[TierChange]:
    with container.db.session() as db:
        return list(
            db.scalars(
                select(TierChange)
                .where(TierChange.student_id == student_id)
                .order_by(TierChange.id)
            ).all()
        )


def mistake_rows(container, student_id: int) -> list[Mistake]:
    with container.db.session() as db:
        return list(
            db.scalars(
                select(Mistake).where(Mistake.student_id == student_id).order_by(Mistake.id)
            ).all()
        )


def last_log_rules(rig: Rig) -> list[str]:
    return [change.rule for change in rig.log.entries[-1].changes or []]


# ---------- 做对了较难的一题：先回顾一步 ----------


async def test_a_clean_win_on_a_hard_item_is_held_for_a_look_back(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, EQUATIONS, tier=4)
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, NEXT, NEXT, DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    assert rig.engine.view(practice_id)["item"]["tier"] == 4

    await rig.engine.submit(practice_id, text="3×4=12")
    view = rig.engine.view(practice_id)
    # 教练夸一句就想换题：题被留下了，系统摆一句请他回顾。教练拿到的局面里也写着先别换。
    assert view["item"]["tier"] == 4 and view["item"]["status"] == "graded"
    assert view["turns"][-1]["meta"]["reflect"] is True and "回顾一下" in view["turns"][-1]["text"]
    assert last_log_rules(rig) == ["reflect_hold"]
    assert "先回顾一步" in text_of(rig.seen[4][-1])

    # 他说了是怎么想到的：教练把方法点破，这才换下一题（独立做对，升一档）。
    await rig.engine.say(practice_id, "看到 3x 在左边，就想先把常数移过去")
    view = rig.engine.view(practice_id)
    assert (view["item"]["tier"], view["item"]["position"]) == (5, 2)
    assert "回顾过了" in text_of(rig.seen[5][-1])


async def test_asking_for_the_next_question_right_after_praise_is_obeyed(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, EQUATIONS, tier=4)
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, NEXT, NEXT, DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    await rig.engine.submit(practice_id, text="3×4=12")
    await rig.engine.say(practice_id, "下一题")
    # 他不想回顾：照他，教练说要换就换，关卡不留。
    assert last_log_rules(rig) == []
    assert rig.engine.view(practice_id)["item"]["tier"] == 5


async def test_a_win_on_an_easy_item_moves_straight_on(container, family):
    young, _ = family
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, NEXT, DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    await rig.engine.submit(practice_id, text="3×4=12")
    # 第 3 档的题做出得再多，也没什么可回头的：夸一句就换。
    assert last_log_rules(rig) == []
    assert rig.engine.view(practice_id)["item"]["tier"] == 4


# ---------- 混合盲测 ----------


async def test_steady_kps_are_mixed_into_a_blind_test_that_keeps_the_topic_secret(
    container, family
):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, EQUATIONS, rating=3.4)
        steady(db, young, FRACTIONS, rating=3.0)
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, CORRECT, NEXT, DRAFT, VERIFY, HELLO, CORRECT, NEXT, SUMMARY],
    )
    practice_id = await rig.engine.start(student_id=young, mix=True, subject="math")
    view = rig.engine.view(practice_id)
    session = view["session"]
    assert (session["mode"], session["title"], session["kp_ids"]) == ("mix", "混合盲测", [])
    assert session["mix"] == {"index": 1, "total": 2}
    assert (view["item"]["kp_ids"], view["item"]["kp_names"], view["item"]["blind"]) == (
        [],
        [],
        True,
    )
    assert "不说是哪一节" in view["turns"][0]["text"]
    assert "这是一次盲测" in text_of(rig.seen[2][-1])
    assert rig.engine.history(young)[0]["kp_ids"] == []

    # 交了才说这道考的是什么；下一道照样不亮考点。
    await rig.engine.submit(practice_id, text="3×4=12")
    view = rig.engine.view(practice_id)
    assert "（这道考的是：一元一次方程）" in [turn["text"] for turn in view["turns"]]
    assert (view["item"]["kp_names"], view["item"]["blind"]) == ([], True)
    assert view["session"]["mix"] == {"index": 2, "total": 2}

    await rig.engine.submit(practice_id, text="3×4=12")
    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "mix_done"
    assert "（这道考的是：分数运算）" in [turn["text"] for turn in view["turns"]]
    # 做完了，这一组考了哪几个也就不瞒了。
    assert view["session"]["kp_ids"] == [EQUATIONS, FRACTIONS]
    assert rig.engine.history(young)[0]["kp_ids"] == [EQUATIONS, FRACTIONS]
    assert set(states(container, young)) == {EQUATIONS, FRACTIONS}


async def test_a_coach_who_names_the_topic_in_a_blind_test_is_cut_short(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, EQUATIONS)
        steady(db, young, FRACTIONS)
    leak = js({"reply": "今天练一元一次方程，先自己做。", "next_action": "continue_problem"})
    rig = Rig(container, [DRAFT, VERIFY, leak])
    practice_id = await rig.engine.start(student_id=young, mix=True, subject="math")
    view = rig.engine.view(practice_id)
    assert view["turns"][-1]["text"] == guards.BLIND_REPLY
    assert last_log_rules(rig) == ["blind_leak"]


async def test_a_blind_test_needs_two_steady_kps_in_one_chapter_or_two_chapters(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, EQUATIONS)
    rig = Rig(container, [])
    with pytest.raises(EngineError, match="还没有能合起来盲测"):
        await rig.engine.start(student_id=young, mix=True, subject="math")


# ---------- 热身题 ----------


async def test_a_forgotten_prerequisite_is_warmed_up_before_the_new_topic(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, FRACTIONS, ago=60)
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, NEXT, DRAFT, VERIFY, HELLO, SUMMARY])
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    view = rig.engine.view(practice_id)
    assert "先热一下身" in view["turns"][0]["text"] and "分数运算" in view["turns"][0]["text"]
    # 第一道是热身题：分数运算隔了两个月，先退到第 2 档；卡上标着是热身题，教练也知道。
    item = view["item"]
    assert (item["kp_names"], item["tier"], item["warm"]) == (["分数运算"], 2, True)
    assert "这是一道热身题" in text_of(rig.seen[2][-1])

    await rig.engine.submit(practice_id, text="3×4=12")
    view = rig.engine.view(practice_id)
    # 热身好了才出今天的：一元一次方程从第 3 档起步，热身题做得怎么样不算在它头上。
    item = view["item"]
    assert (item["kp_names"], item["tier"], item["warm"]) == (["一元一次方程"], 3, False)
    assert "热身好了，练今天的：「一元一次方程」。" in [turn["text"] for turn in view["turns"]]
    # 退档记了一笔，家长在档位变化里看得到；热身题和正题不是同一个知识点，中间不记。
    assert [
        (row.kp_id, row.from_tier, row.to_tier, row.reason)
        for row in tier_changes(container, young)
    ] == [(FRACTIONS, 3, 2, "有 60 天没练，先退一档热身")]

    await rig.engine.end(practice_id)
    rows = states(container, young)
    # 收尾时热身的那一道也算练过一次分数运算（原来练过 3 次）；今天要练的那道没做，不算。
    assert (rows[FRACTIONS].attempts, rows[FRACTIONS].correct) == (4, 4)
    assert EQUATIONS not in rows


async def test_a_fresh_prerequisite_does_not_slow_the_start(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, FRACTIONS, ago=5)
    rig = Rig(container, [DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    view = rig.engine.view(practice_id)
    assert (view["item"]["kp_names"], view["item"]["warm"]) == (["一元一次方程"], False)
    assert tier_changes(container, young) == []


# ---------- 受挫时调档 ----------


async def test_three_losses_in_a_row_bring_the_next_question_down_a_tier(container, family):
    young, _ = family
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, WRONG, NEXT] * 3
        + [DRAFT, VERIFY, HELLO, CORRECT, NEXT, DRAFT, VERIFY, HELLO, SUMMARY],
    )
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    for _ in range(3):
        await rig.engine.submit(practice_id, text="3×4=12\n12+2=15\n15")
        await rig.engine.stock_wait(practice_id)
    # 三道都没做出来、也没点提示没开口：下一题先退一档，给道顺手的。
    assert rig.engine.view(practice_id)["item"]["tier"] == 2
    assert [(row.from_tier, row.to_tier, row.reason) for row in tier_changes(container, young)] == [
        (3, 2, "最近连着几道没做出来，先给一道顺手的")
    ]

    # 顺手的这道做出来了：连着的断了，下一题照常往上走。
    await rig.engine.submit(practice_id, text="3×4=12")
    assert rig.engine.view(practice_id)["item"]["tier"] == 3
    assert tier_changes(container, young)[-1].reason == "独立做对了第 2 档的题，下一题升一档"


# ---------- 练习里的错题进错题本 ----------


async def test_a_lost_question_at_the_starting_tier_goes_into_the_mistake_book(container, family):
    young, _ = family
    rig = Rig(
        container, [DRAFT, VERIFY, HELLO, grading_json(error_type="concept"), FINISH, SUMMARY]
    )
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    await rig.engine.submit(practice_id, text="3×4=12\n12+2=15\n15")
    assert rig.engine.view(practice_id)["session"]["status"] == "ended"
    kept = mistake_rows(container, young)
    assert len(kept) == 1
    assert (kept[0].origin, kept[0].error_type, kept[0].lane, kept[0].tier) == (
        "练习第 1 题",
        "concept",
        "gap",
        3,
    )
    with container.db.session() as db:
        assert len(mistakes.pending_of(db, kept[0].id)) == 5


async def test_on_a_hard_question_only_a_real_gap_is_kept_not_a_slip(container, family):
    young, _ = family
    with container.db.session() as db:
        steady(db, young, EQUATIONS, tier=4)
    # 冲高时运算失误：意料之中的跤，不记。
    rig = Rig(container, [DRAFT, VERIFY, HELLO, WRONG, FINISH, SUMMARY])
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    assert rig.engine.view(practice_id)["item"]["tier"] == 4
    await rig.engine.submit(practice_id, text="3×4=12\n12+2=15\n15")
    assert mistake_rows(container, young) == []
    # 冲高时概念不清：那是漏洞，记。
    rig = Rig(
        container, [DRAFT, VERIFY, HELLO, grading_json(error_type="concept"), FINISH, SUMMARY]
    )
    practice_id = await rig.engine.start(student_id=young, kp_id=EQUATIONS)
    await rig.engine.submit(practice_id, text="3×4=12\n12+2=15\n15")
    kept = mistake_rows(container, young)
    assert [(row.error_type, row.lane, row.tier, row.origin) for row in kept] == [
        ("concept", "gap", 4, "练习第 1 题")
    ]


# ---------- 组合题：错在哪一个知识点头上 ----------


async def test_a_combination_is_blamed_on_the_kp_of_the_first_wrong_step(container, family):
    young, _ = family
    tagged = js(
        {
            "final_correct": False,
            "first_error_step": 2,
            "error_type": "operation",
            "comment": "",
            "steps": [
                {
                    "index": 1,
                    "student_text": "通分",
                    "is_correct": True,
                    "issue": "",
                    "kp_id": FRACTIONS,
                },
                {
                    "index": 2,
                    "student_text": "去分母",
                    "is_correct": False,
                    "issue": "符号错了",
                    "kp_id": EQUATIONS,
                },
            ],
        }
    )
    both = js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["移项，得 $3x=6$", "两边同除以 3，得 $x=2$"],
            "final_answer": "x=2",
            "kp_used": ["一元一次方程", "分数运算"],
        }
    )
    rig = Rig(container, [DRAFT, both, HELLO, tagged, FINISH, SUMMARY])
    practice_id = await rig.engine.start(student_id=young, kp_ids=[EQUATIONS, FRACTIONS])
    await rig.engine.submit(practice_id, text="通分\n去分母")
    # 批改员被请来给每一步标知识点。
    assert "给每一步标上它用到的是哪一个的编号" in text_of(rig.seen[3][-1])
    assert rig.engine.view(practice_id)["session"]["status"] == "ended"
    rows = states(container, young)
    # 错在去分母那一步（一元一次方程）：它记没做出来；通分那一段（分数运算）是真做对了。
    assert (rows[EQUATIONS].attempts, rows[EQUATIONS].correct) == (1, 0)
    assert (rows[FRACTIONS].attempts, rows[FRACTIONS].correct) == (1, 1)


async def test_a_combination_without_step_tags_still_counts_against_every_kp(container, family):
    young, _ = family
    both = js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["移项，得 $3x=6$", "两边同除以 3，得 $x=2$"],
            "final_answer": "x=2",
            "kp_used": ["一元一次方程", "分数运算"],
        }
    )
    rig = Rig(container, [DRAFT, both, HELLO, WRONG, FINISH, SUMMARY])
    practice_id = await rig.engine.start(student_id=young, kp_ids=[EQUATIONS, FRACTIONS])
    await rig.engine.submit(practice_id, text="通分\n去分母")
    rows = states(container, young)
    # 批改员没标：说不清错在谁头上，照老样子都记没做出来。
    assert [(rows[kp].attempts, rows[kp].correct) for kp in (EQUATIONS, FRACTIONS)] == [
        (1, 0),
        (1, 0),
    ]
