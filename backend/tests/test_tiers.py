# 作者: Niles Yang，商用必究
"""难度进阶：练习里谁来定升降档、什么时候升；每一次变化都有记录和理由；退档沿先修回溯。"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.db.models import TierChange
from app.harness import sessions, student_model
from tests import test_engine as engine_tests
from tests import test_paper_review as review_tests
from tests.test_engine import (
    CORRECT,
    DRAFT,
    HELLO,
    KEEP_GOING,
    NEXT,
    SUMMARY,
    VERIFY,
    Rig,
    js,
)

# 夹具从 test_engine 和 test_paper_review 借来：六年级的两兄弟和一份测试应用。
children, app = engine_tests.children, review_tests.app

STAY = js(
    {
        "reply": "做对了。不过这一题你是试出来的，下一题还练这一档。",
        "next_action": "change_difficulty",
        "target": "stay",
        "reason": "他是代了两次数才试出来的，先在这一档站稳",
    }
)
DOWN = js(
    {
        "reply": "我们退一档，稳一点。",
        "next_action": "change_difficulty",
        "target": "easier",
        "reason": "他太粗心了",
    }
)


async def first_win(rig: Rig, student_id: int) -> int:
    """开一次练习：出题、打招呼、交一份全对的作答、教练回一句。"""
    session_id = await rig.engine.start(student_id=student_id, kp_id="M6-01")
    await rig.engine.submit(session_id, text="3×4=12")
    return session_id


def history(container, student_id: int) -> list[TierChange]:
    with container.db.session() as db:
        return list(
            db.scalars(
                select(TierChange)
                .where(TierChange.student_id == student_id)
                .order_by(TierChange.id)
            ).all()
        )


async def test_the_coach_can_hold_the_next_question_at_the_same_tier_and_says_why(
    container, children
):
    elder, younger = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, STAY, DRAFT, VERIFY, HELLO])
    session_id = await first_win(rig, elder)
    # 独立做对了本来会升一档；教练觉得还不该升，下一题留在第 3 档。
    assert rig.engine.view(session_id)["item"]["tier"] == 3
    rows = history(container, elder)
    assert [(row.from_tier, row.to_tier, row.decided_by, row.session_id) for row in rows] == [
        (3, 3, "coach", session_id)
    ]
    assert rows[0].reason == "他是代了两次数才试出来的，先在这一档站稳"
    assert rows[0].item_id is not None  # 练习里的调整，挂在做完的那道题上
    assert history(container, younger) == []


async def test_a_step_up_by_the_code_and_a_step_down_by_the_coach_are_both_recorded(
    container, children
):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT,
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            DOWN,
            DRAFT,
            VERIFY,
            HELLO,
        ],
    )
    session_id = await first_win(rig, elder)
    await rig.engine.submit(session_id, text="3×4=12")
    assert rig.engine.view(session_id)["item"]["tier"] == 3  # 第 4 档做对后教练退了一档
    rows = history(container, elder)
    assert [(row.from_tier, row.to_tier, row.decided_by) for row in rows] == [
        (3, 4, "code"),
        (4, 3, "coach"),
    ]
    # 系统升档的理由是代码写的；教练的理由里带着评判学生的词，不照抄。
    assert rows[0].reason == "独立做对了第 3 档的题，下一题升一档"
    assert rows[1].reason == "教练没有写理由"


async def test_a_tier_the_child_asks_for_is_recorded_as_theirs(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, KEEP_GOING, DRAFT, VERIFY, HELLO])
    session_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(session_id, text="我不会")
    await rig.engine.next_question(session_id, direction="easier")
    assert rig.engine.view(session_id)["item"]["tier"] == 2
    rows = history(container, elder)
    assert [(row.from_tier, row.to_tier, row.decided_by, row.reason) for row in rows] == [
        (3, 2, "student", "孩子点了“太难了”")
    ]


async def test_the_settled_move_is_recorded_with_the_session(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT,
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT,
            DRAFT,
            VERIFY,
            HELLO,
            js({"what_practised": ["一元一次方程"]}),
        ],
    )
    session_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(session_id, text="3×4=12")
    await rig.engine.submit(session_id, text="3×4=12")
    await rig.engine.end(session_id)
    # 练习里升过一档（教练没拦；这个知识点六年级最高练到第 4 档），收尾时知识点跟着升：两行都记着。
    rows = history(container, elder)
    assert [(row.from_tier, row.to_tier, row.decided_by) for row in rows] == [
        (3, 4, "code"),
        (3, 4, "code"),
    ]
    assert rows[0].item_id is not None  # 练习里的那一行挂在做对的那道题上
    assert rows[-1].reason == "这次 2 题里 2 题独立做对，最难做到第 4 档：从第 3 档升到第 4 档"
    assert rows[-1].session_id == session_id and rows[-1].item_id is None
    view = rig.engine.view(session_id)
    assert view["session"]["summary"]["moves"][0]["reason"] == rows[-1].reason


def test_stay_leaves_the_tier_alone():
    assert student_model.next_tier(3, "stay") == 3
    assert student_model.next_tier(5, "stay", tier_cap=4) == 4


def test_the_tier_history_lists_who_decided_and_why(app):
    child = app.child("陈舟", grade=6)
    other = app.child("陈溪", grade=6)
    with app.container.db.session_factory() as db:
        student_model.apply_session(
            db,
            student_id=child["id"],
            attempts=[
                student_model.Attempt(kp_ids=("M6-0302",), tier=3, score=1.0),
                student_model.Attempt(kp_ids=("M6-0302",), tier=4, score=1.0),
            ],
        )
    rows = app.client.get(f"/api/students/{child['id']}/tier-changes").json()
    assert [(row["kp_name"], row["from_tier"], row["to_tier"], row["by_word"]) for row in rows] == [
        ("一元一次方程及其解法", 3, 4, "系统")  # 六年级这个知识点最高练到第 4 档
    ]
    assert rows[0]["reason"] and rows[0]["created_at"]
    assert rows[0]["in_session"] is False  # 练完时按表现定下来的，不是练习里的调整
    # 别的孩子的记录里看不到。
    assert app.client.get(f"/api/students/{other['id']}/tier-changes").json() == []


async def test_ending_the_session_stops_the_background_stocking(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, SUMMARY])
    session_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    async def never_finishes() -> None:
        await asyncio.sleep(60)

    # 后台还在备下一道题，孩子就结束了练习：备题停下来，不再白白调模型。
    task = rig.engine.launch(never_finishes())
    rig.engine._stock[session_id] = sessions._Stock(tier=4, task=task)
    await asyncio.sleep(0)  # 让备题的任务先跑起来
    await rig.engine.end(session_id)
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled() and session_id not in rig.engine._stock
