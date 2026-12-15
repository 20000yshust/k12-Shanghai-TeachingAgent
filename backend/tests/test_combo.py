# 作者: Niles Yang，商用必究
"""组合题：几个知识点串在一道题里。开练、出题、验题把关、档位、记到每个知识点、每日计划、推荐。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app import dates
from app.agents.roles import draft_request
from app.db.models import (
    DailyPlan,
    KnowledgePoint,
    KpGradeRequirement,
    KpPrerequisite,
    Question,
    SessionStatus,
    Student,
    StudentKpState,
    TierChange,
)
from app.harness import combos, guards, planning, progress, student_model, weekly
from app.harness.guards import SETTER_GAVE_UP
from app.harness.invoke import REWRITTEN
from app.harness.sessions import EngineError
from app.harness.store import create_session, focus_kps, get_session
from app.packs import load_subject_pack
from tests.test_api_practice import App
from tests.test_engine import CORRECT, DRAFT, HELLO, NEXT, VERIFY, Rig, js, text_of

LIN, SYS, APP = "M8-02-01", "M8-01-01", "M8-01-02"  # 一次函数、二元一次方程组、列方程组解应用题
ANG, AREA, FRAC, LIGHT = "M8-03-01", "M8-03-02", "M6-0101", "P8-01-01"


def verified(*names: str) -> str:
    """验题员独立做完，报出这几个知识点都非用不可。答案和 DRAFT 的对得上。"""
    return js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["解方程组，得 $x=2$", "代入一次函数，求出另一个量"],
            "final_answer": "x=2",
            "kp_used": list(names),
        }
    )


# 一次函数和二元一次方程组串在一起。
BOTH = verified("一次函数的图象与性质", "二元一次方程组")
# 分数运算和一次函数串在一起。
SUMS = verified("分数运算", "一次函数的图象与性质")
# 验题员的解答只用上了一个：这道题不算组合题。
ONE = js(
    {
        "verdict": "pass",
        "reasons": [],
        "solution_steps": ["代入消元，得 $x=2$"],
        "final_answer": "$x=2$",
        "kp_used": ["一次函数的图象与性质"],
    }
)
DRAFT_TWO = js(
    {
        "stem": "直线 $y=2x+b$ 经过方程组 $x+y=4$、$x-y=0$ 的解对应的点，求横坐标。",
        "solution_steps": ["解方程组，得 $x=2$", "横坐标就是 $x$"],
        "final_answer": "$x=2$",
    }
)


@pytest.fixture
def trio(container):
    """八年级的孩子，和几个能搭在一起的数学知识点。

    分数运算是六年级的，在这个年级最高只到第 4 档；二元一次方程组最高到第 5 档；
    一次函数最高到第 6 档，要先会前面两个。光的反射是物理的。
    """
    with container.db.session() as db:
        student = Student(name="陈舟", nickname="小舟", grade=8, selected_subjects=["math"])
        db.add_all(
            [
                student,
                KnowledgePoint(id=FRAC, grade=6, name="分数运算", chapter="第 6 章 数"),
                KnowledgePoint(
                    id=SYS, grade=8, name="二元一次方程组", chapter="第 1 章 方程", position=1
                ),
                KnowledgePoint(
                    id=APP, grade=8, name="列方程组解应用题", chapter="第 1 章 方程", position=2
                ),
                KnowledgePoint(
                    id=LIN, grade=8, name="一次函数的图象与性质", chapter="第 2 章 函数", position=1
                ),
                KnowledgePoint(
                    id=ANG, grade=8, name="三角形的内角和", chapter="第 3 章 几何", position=1
                ),
                KnowledgePoint(
                    id=AREA, grade=8, name="三角形的面积", chapter="第 3 章 几何", position=2
                ),
                KnowledgePoint(
                    id=LIGHT, grade=8, name="光的反射", chapter="第 1 章 光", subject="physics"
                ),
                KpGradeRequirement(kp_id=FRAC, grade=8, requirement="熟练运算", tier_cap=4),
                KpGradeRequirement(kp_id=SYS, grade=8, requirement="会解", tier_cap=5),
                KpGradeRequirement(kp_id=LIN, grade=8, requirement="会用", tier_cap=6),
                KpPrerequisite(kp_id=LIN, prerequisite_id=SYS),
                KpPrerequisite(kp_id=LIN, prerequisite_id=FRAC),
                KpPrerequisite(kp_id=APP, prerequisite_id=SYS),
            ]
        )
        db.commit()
        return student.id


def practised(container, student_id: int, kp_id: str, tiers: tuple[int, ...]) -> None:
    """这个知识点他已经独立做对过几档的题。"""
    with container.db.session() as db:
        student_model.apply_session(
            db,
            student_id=student_id,
            attempts=[
                student_model.Attempt(kp_ids=(kp_id,), tier=tier, score=1.0) for tier in tiers
            ],
        )


def state(container, student_id: int, kp_id: str) -> StudentKpState:
    with container.db.session() as db:
        row = db.scalars(
            select(StudentKpState).where(
                StudentKpState.student_id == student_id, StudentKpState.kp_id == kp_id
            )
        ).first()
        assert row is not None, kp_id
        return row


def rows(container, student_id: int) -> list[TierChange]:
    with container.db.session() as db:
        return list(
            db.scalars(
                select(TierChange)
                .where(TierChange.student_id == student_id)
                .order_by(TierChange.id)
            ).all()
        )


def bank(container) -> list[Question]:
    with container.db.session() as db:
        return list(db.scalars(select(Question).order_by(Question.id)).all())


# ---------- 开练 ----------


async def test_a_combination_starts_on_the_weakest_kp_and_asks_for_a_joined_question(
    container, trio
):
    # 一次函数练到第 4 档，二元一次方程组没练过（第 3 档）：组合题从第 3 档起步。
    practised(container, trio, LIN, (3, 4))
    rig = Rig(container, [DRAFT, BOTH, HELLO])
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])

    view = rig.engine.view(session_id)
    assert view["session"]["mode"] == "coach"
    assert view["session"]["kp_ids"] == [LIN, SYS]
    assert view["session"]["focus_kp_id"] == ""  # 不再是围着单独一个知识点
    assert view["session"]["title"] == "组合题：一次函数的图象与性质、二元一次方程组"
    item = view["item"]
    assert item["status"] == "ready" and item["tier"] == 3
    assert item["kp_names"] == ["一次函数的图象与性质", "二元一次方程组"]
    # 出题员被要求把两个串起来；验题员被要求报出哪几个非用不可。
    setter, verifier = text_of(rig.seen[0][-1]), text_of(rig.seen[1][-1])
    assert "一次函数的图象与性质" in setter and "二元一次方程组" in setter
    assert "## 这是一道组合题" in setter and "出一道把它们串起来的新题" in setter
    assert "## 这道题要用到的知识点\n一次函数的图象与性质、二元一次方程组" in verifier
    assert "kp_used" in verifier
    # 题进了题库，挂着两个知识点；下次练这一组可以直接用。
    assert [(question.kp_ids, question.origin) for question in bank(container)] == [
        ([LIN, SYS], "组合题")
    ]
    assert rig.engine.history(trio)[0]["kp_ids"] == [LIN, SYS]


async def test_a_question_that_leaves_one_kp_out_is_sent_back_and_the_setter_tries_again(
    container, trio
):
    rig = Rig(container, [DRAFT, ONE, DRAFT_TWO, BOTH, HELLO])
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])

    assert (
        rig.engine.view(session_id)["item"]["stem"]
        == "直线 $y=2x+b$ 经过方程组 $x+y=4$、$x-y=0$ 的解对应的点，求横坐标。"
    )
    assert rig.roles() == ["出题员", "验题员", "出题员", "验题员", "教练"]
    # 打回的话说清楚了是哪一个没用上，要怎么改。
    again = text_of(rig.seen[2][-1])
    assert "不懂「二元一次方程组」这道题也做得出来" in again
    assert "每个知识点都要承担不可少的一步" in again
    # 验题员那一次的结论被改掉了，日志里记着原因；题库里只有第二道。
    entry = rig.log.entries[1]
    assert entry.status == REWRITTEN and entry.changes[0].rule == "new_question"
    assert "没有真正用上「二元一次方程组」" in entry.changes[0].note
    assert len(bank(container)) == 1


async def test_a_redraft_hears_every_earlier_complaint_not_only_the_last_one(container, trio):
    """这一稿缺甲、下一稿缺乙：第三稿要同时听到两条意见，别改好一处又坏另一处。"""
    only_system = verified("二元一次方程组")
    rig = Rig(container, [DRAFT, ONE, DRAFT_TWO, only_system, DRAFT, BOTH, HELLO])
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])

    again = text_of(rig.seen[4][-1])
    assert "不懂「二元一次方程组」、「一次函数的图象与性质」这道题也做得出来" in again
    assert rig.engine.view(session_id)["item"]["status"] == "ready"


async def test_a_combination_nobody_can_make_is_given_up_on_like_any_other_question(
    container, trio
):
    rig = Rig(container, [DRAFT, ONE, DRAFT, ONE, DRAFT, ONE])
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])

    view = rig.engine.view(session_id)
    assert view["item"] is None and bank(container) == []
    assert any(SETTER_GAVE_UP in turn["text"] for turn in view["turns"])


def test_a_name_the_verifier_abbreviates_still_counts_as_used():
    assert guards.unused_kps(
        ["一次函数", "二元一次方程组"], ["一次函数的图象与性质", "二元一次方程组", "三角形的面积"]
    ) == ["三角形的面积"]
    assert guards.unused_kps([], ["一元一次方程"]) == ["一元一次方程"]
    assert guards.unused_kps([" 一元一次方程 "], ["一元一次方程"]) == []


async def test_kps_that_cannot_be_combined_are_refused_without_leaving_a_session_behind(
    container, trio
):
    rig = Rig(container, [])
    with pytest.raises(EngineError, match="不在知识库"):
        await rig.engine.begin(student_id=trio, kp_ids=[LIN, "M8-99-99"])
    with pytest.raises(EngineError, match="先选一个知识点"):
        await rig.engine.begin(student_id=trio, kp_ids=["M8-99-99"])
    assert rig.engine.history(trio) == []


async def test_as_many_kps_as_you_like_across_subjects_too(container, trio):
    # 六个知识点，五个数学的带一个物理的：几个都不嫌多，跨科也行。
    picked = [LIN, LIGHT, SYS, APP, ANG, AREA]
    with container.db.session() as db:
        wanted = combos.names(db, picked)
    rig = Rig(container, [DRAFT, verified(*wanted), HELLO])
    session_id = await rig.engine.start(student_id=trio, kp_ids=picked)
    session = rig.engine.view(session_id)["session"]
    assert session["kp_ids"] == picked
    # 算第一个知识点那一科的；跨科的带着科名写进标题，多了只写头几个。
    assert session["subject"] == "math"
    assert "物理：" in session["title"] and "等 6 个知识点" in session["title"]
    # 出题员看到的知识点带着科名；组合题的上限一律到顶。
    asked = text_of(rig.provider.seen[0][1])
    assert "物理：" in asked and "一次函数的图象与性质" in asked
    assert "最高练到第" not in asked
    with container.db.session() as db:
        practice = get_session(db, session_id)
        assert rig.engine._tier_cap(db, practice) == 6


async def test_asking_for_one_kp_in_the_list_or_the_same_one_twice_is_just_practising_it(
    container, trio
):
    rig = Rig(container, [DRAFT, VERIFY, HELLO, DRAFT, VERIFY, HELLO])
    first = await rig.engine.start(student_id=trio, kp_ids=[LIN])
    second = await rig.engine.start(student_id=trio, kp_ids=[LIN, LIN])
    for session_id in (first, second):
        session = rig.engine.view(session_id)["session"]
        assert session["kp_ids"] == [LIN] and session["focus_kp_id"] == LIN
        assert session["title"] == ""


# ---------- 档位 ----------


async def test_the_combination_starts_where_the_weakest_kp_is_and_climbs_to_the_highest_ceiling(
    container, trio
):
    # 分数运算已经练到它的最高档（第 4 档），一次函数练到第 5 档：组合题从第 4 档起步。
    practised(container, trio, FRAC, (3, 4))
    practised(container, trio, LIN, (3, 4))
    rig = Rig(
        container,
        [
            DRAFT,
            SUMS,
            HELLO,
            CORRECT,
            NEXT,
            NEXT,
            DRAFT,
            SUMS,
            HELLO,
            CORRECT,
            NEXT,
            NEXT,
            DRAFT,
            SUMS,
            HELLO,
        ],
    )
    session_id = await rig.engine.start(student_id=trio, kp_ids=[FRAC, LIN])
    view = rig.engine.view(session_id)
    assert view["item"]["tier"] == 4
    # 独立做对了，下一题升到第 5 档：超过了分数运算自己的最高档。组合题的上限看要求最高的那一个。
    # 第 4 档以上独立做对了，教练想换题会被留住：孩子回顾一句才换（见 test_engine）。
    await rig.engine.submit(session_id, text="做完了")
    await rig.engine.say(session_id, "先通分，再消元")
    assert rig.engine.view(session_id)["item"]["tier"] == 5
    await rig.engine.submit(session_id, text="做完了")
    await rig.engine.say(session_id, "和上一题一样的路子")
    assert rig.engine.view(session_id)["item"]["tier"] == 6
    with container.db.session() as db:
        assert (
            rig.engine._tier_cap(
                db, create_session(db, student_id=trio, mode="coach", kp_ids=[FRAC, LIN])
            )
            == 6
        )


async def test_the_result_counts_for_every_kp_in_the_combination(container, trio):
    rig = Rig(
        container,
        [
            DRAFT,
            BOTH,
            HELLO,
            CORRECT,
            NEXT,
            DRAFT,
            BOTH,
            HELLO,
            CORRECT,
            NEXT,
            DRAFT,
            BOTH,
            HELLO,
            js({"what_practised": ["一次函数的图象与性质", "二元一次方程组"]}),
        ],
    )
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])
    await rig.engine.submit(session_id, text="做完了")
    await rig.engine.submit(session_id, text="做完了")
    await rig.engine.end(session_id)

    # 两道题都独立做对了：两个知识点各记两回，都升了一档；没参加组合的不动。
    for kp_id in (LIN, SYS):
        row = state(container, trio, kp_id)
        assert (row.attempts, row.correct) == (2, 2)
    assert [
        move["kp_id"] for move in rig.engine.view(session_id)["session"]["summary"]["moves"]
    ] == [
        LIN,
        SYS,
    ]
    assert state(container, trio, LIN).tier == 4 and state(container, trio, SYS).tier == 4
    # 只给这一个孩子建了知识点状态。
    with container.db.session() as db:
        assert len(db.scalars(select(StudentKpState)).all()) == 2


async def test_a_tier_change_in_a_combination_is_recorded_for_each_kp(container, trio):
    rig = Rig(container, [DRAFT, BOTH, HELLO, CORRECT, NEXT, DRAFT, BOTH, HELLO])
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])
    await rig.engine.submit(session_id, text="做完了")
    assert rig.engine.view(session_id)["item"]["tier"] == 4
    written = rows(container, trio)
    assert [(row.kp_id, row.from_tier, row.to_tier, row.decided_by) for row in written] == [
        (LIN, 3, 4, "code"),
        (SYS, 3, 4, "code"),
    ]
    assert {row.reason for row in written} == {"组合题里独立做对了第 3 档的题，下一题升一档"}


# ---------- 题库、备题 ----------


async def test_only_a_banked_question_that_uses_all_of_them_is_picked_for_a_combination(
    container, trio
):
    with container.db.session() as db:
        db.add_all(
            [
                Question(
                    subject="math",
                    kp_ids=[LIN],
                    difficulty_tier=3,
                    stem="只考一次函数",
                    final_answer="1",
                ),
                Question(
                    subject="math",
                    kp_ids=[LIN, SYS],
                    difficulty_tier=3,
                    stem="两个串在一起",
                    final_answer="2",
                ),
            ]
        )
        db.commit()
    rig = Rig(container, [HELLO])
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])
    # 不用再出题：题库里有一道两个知识点都挂着的。
    assert rig.roles() == ["教练"]
    assert rig.engine.view(session_id)["item"]["stem"] == "两个串在一起"


async def test_the_background_stocks_the_next_combination_question_on_the_same_kps(container, trio):
    rig = Rig(container, [DRAFT, BOTH, HELLO, DRAFT_TWO, BOTH, CORRECT, NEXT], stock=True)
    session_id = await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])
    await rig.engine.stock_wait(session_id)
    # 备的是难一档的题，还是这两个知识点。
    assert rig.roles() == ["出题员", "验题员", "教练", "出题员", "验题员"]
    assert "## 这是一道组合题" in text_of(rig.seen[3][-1])
    assert [(question.difficulty_tier, question.kp_ids) for question in bank(container)] == [
        (3, [LIN, SYS]),
        (4, [LIN, SYS]),
    ]
    # 做对了换题：用的就是备好的那道，不用再出。
    await rig.engine.submit(session_id, text="做完了")
    assert (
        rig.engine.view(session_id)["item"]["stem"]
        == "直线 $y=2x+b$ 经过方程组 $x+y=4$、$x-y=0$ 的解对应的点，求横坐标。"
    )


# ---------- 教练、计划 ----------


async def test_the_coach_is_told_it_is_a_combination_and_asked_not_to_break_it_down(
    container, trio
):
    rig = Rig(container, [DRAFT, BOTH, HELLO])
    await rig.engine.start(student_id=trio, kp_ids=[LIN, SYS])
    greet = text_of(rig.seen[2][-1])
    assert "## 这是一道组合题" in greet
    assert "要把「一次函数的图象与性质」「二元一次方程组」串起来才做得出" in greet
    assert "这几个知识点组合起来，最高练到第 6 档" in greet
    # 开场白只说要把它们串起来，不讲从哪一步下手。
    assert "是一道组合题。打个招呼" in greet and "不要讲该从哪一步下手" in greet


def test_a_combination_is_logged_on_the_day_as_its_own_entry_and_leaves_single_kp_lines_alone(
    container, trio
):
    with container.db.session() as db:
        student = db.get(Student, trio)
        db.add(
            DailyPlan(
                student_id=trio,
                day=dates.today().isoformat(),
                entries=[
                    {
                        "kind": "practice",
                        "kp_id": LIN,
                        "title": "练一次函数的图象与性质",
                        "minutes": 10,
                        "done": False,
                        "session_ids": [],
                        "subject": "math",
                    }
                ],
                minutes=10,
            )
        )
        db.commit()
        first = create_session(
            db, student_id=trio, mode="coach", kp_ids=[LIN, SYS], title=combos.title(db, [LIN, SYS])
        )
        first.status, first.ended_at, first.elapsed_seconds = (
            SessionStatus.ENDED,
            dates.now_utc(),
            720,
        )
        second = create_session(
            db,
            student_id=trio,
            mode="coach",
            kp_ids=[ANG, AREA],
            title=combos.title(db, [ANG, AREA]),
        )
        second.status, second.ended_at, second.elapsed_seconds = (
            SessionStatus.ENDED,
            dates.now_utc(),
            300,
        )
        db.commit()
        plan = planning.settle_session(db, first)
        planning.settle_session(db, second)
        assert student is not None
    assert [
        (entry["kind"], entry["kp_id"], entry.get("kp_ids"), entry["done"])
        for entry in plan.entries
    ] == [
        ("practice", LIN, None, False),  # 组合里有一次函数，也不算把“单练它”那条做了
        ("practice", "", [LIN, SYS], True),
        ("practice", "", [ANG, AREA], True),  # 同一天做的另一组，各记各的
    ]
    combo = plan.entries[1]
    assert combo["title"] == "组合题：一次函数的图象与性质、二元一次方程组"
    assert (combo["reason"], combo["unplanned"], combo["minutes"]) == ("自己搭的组合题", True, 12)


def test_the_weekly_plan_names_a_combination_by_its_title(container, trio):
    with container.db.session() as db:
        said = weekly._session_text(
            db,
            {
                "kind": "practice",
                "title": "组合题：二元一次方程组、列方程组解应用题",
                "kp_id": "",
                "kp_ids": [SYS, APP],
                "minutes": 12,
                "reason": "自己搭的组合题",
            },
        )
    assert said == "组合题：二元一次方程组、列方程组解应用题，12 分钟：自己搭的组合题"


def test_focus_kps_reads_a_single_kp_or_a_combination(container, trio):
    with container.db.session() as db:
        single = create_session(db, student_id=trio, mode="coach", focus_kp_id=LIN)
        combo = create_session(db, student_id=trio, mode="coach", kp_ids=[LIN, SYS])
        helping = create_session(db, student_id=trio, mode="photo")
    assert focus_kps(single) == [LIN]
    assert focus_kps(combo) == [LIN, SYS]
    assert focus_kps(helping) == []


# ---------- 推荐组合 ----------


def test_combinations_are_suggested_from_prerequisites_and_neighbours(container, trio):
    with container.db.session() as db:
        student = db.get(Student, trio)
        before = combos.suggest(db, student, "math")
    # 没标学校讲到哪：按本年级的往后找，课本上靠后的章在前。
    assert [row["kp_ids"] for row in before] == [[ANG, AREA], [FRAC, SYS, LIN], [SYS, APP]]
    assert before[0]["reason"] == "同一章里的：「三角形的内角和」和「三角形的面积」常放在一道题里考"
    assert before[0]["names"] == ["三角形的内角和", "三角形的面积"]
    assert before[1]["reason"] == (
        "「一次函数的图象与性质」要先会「分数运算」和「二元一次方程组」：把它串在一道题里用"
    )
    assert before[2]["reason"] == "「列方程组解应用题」要先会「二元一次方程组」：把它串在一道题里用"


def test_suggestions_follow_what_the_school_has_reached_and_what_the_child_has_practised(
    container, trio
):
    with container.db.session() as db:
        student = db.get(Student, trio)
        progress.set_progress(
            db, student, states={"第 1 章 方程": "taught", "第 3 章 几何": "current"}
        )
    # 学校才讲到第 3 章：一次函数那一章还没学，不推荐它。
    with container.db.session() as db:
        student = db.get(Student, trio)
        assert [row["kp_ids"] for row in combos.suggest(db, student, "math")] == [
            [ANG, AREA],
            [SYS, APP],
        ]
    # 他练过方程组那一组里的两个：这一组排到前面去。
    practised(container, trio, SYS, (3,))
    practised(container, trio, APP, (3,))
    with container.db.session() as db:
        student = db.get(Student, trio)
        assert [row["kp_ids"] for row in combos.suggest(db, student, "math")] == [
            [SYS, APP],
            [ANG, AREA],
        ]


# ---------- 接口 ----------


@pytest.fixture
def application(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


async def test_a_combination_starts_over_http(application):
    child = application.child("陈舟", grade=8)
    tree = application.client.get("/api/kb/tree", params={"subject": "math"}).json()
    grade = next(item for item in tree if item["grade"] == 8)
    first, second = [point for chapter in grade["chapters"] for point in chapter["points"]][:2]
    application.script(
        DRAFT,
        js({"verdict": "pass", "final_answer": "x=2", "kp_used": [first["name"], second["name"]]}),
        HELLO,
    )
    response = application.client.post(
        "/api/sessions", json={"student_id": child["id"], "kp_ids": [first["id"], second["id"]]}
    )
    assert response.status_code == 202, response.text
    view = application.view(response.json()["session"]["id"])
    assert view["session"]["kp_ids"] == [first["id"], second["id"]]
    assert view["item"]["kp_names"] == [first["name"], second["name"]]
    # 推荐的组合：不问模型，只有知识点的名字和理由。
    suggested = application.client.get(f"/api/students/{child['id']}/combos").json()
    assert suggested and all({"kp_ids", "names", "reason"} <= set(row) for row in suggested)


async def test_kps_that_cannot_be_combined_are_refused_over_http(application):
    child = application.child("陈溪", grade=8)
    response = application.client.post(
        "/api/sessions",
        # 真实知识库里的四个：三个二次根式的，带一个一元二次方程的。
        json={"student_id": child["id"], "kp_ids": ["M8-0101", "M8-0102", "M8-0103", "M8-0201"]},
    )
    # 几个都不嫌多：四个知识点的组合题照样开。
    assert response.status_code == 202, response.text
    response = application.client.post(
        "/api/sessions", json={"student_id": child["id"], "kp_ids": ["M8-0101", "M8-9999"]}
    )
    assert response.status_code == 409 and "不在知识库" in response.json()["detail"]


# ---------- 出题员看到的话 ----------


def test_the_setter_is_told_to_change_the_setup_and_to_keep_the_answer_clean():
    pack = load_subject_pack("math")
    joined = draft_request(
        pack,
        knowledge_point="甲；乙",
        grade_label="八年级（初二）",
        tier=3,
        combination=True,
        avoid=["上一道题"],
    )
    said = text_of(joined.messages[-1])
    assert "## 这是一道组合题" in said
    # 真实模型试出来的两处：同一个组合连着出的题是同一个图，只改了数字；把“考查了什么”写进了答案栏。
    assert "只改数字不算换" in said
    assert "final_answer 只写最终答案" in said
    alone = draft_request(
        pack,
        knowledge_point="甲",
        grade_label="八年级（初二）",
        tier=3,
        avoid=["上一道题"],
    )
    plain = text_of(alone.messages[-1])
    assert "组合题" not in plain and "只改数字不算换" not in plain


def test_a_name_the_verifier_splits_in_two_still_counts_as_one():
    # 真实模型里验题员把“三角形、梯形的中位线”写成了“三角形”“梯形的中位线”两项。
    assert (
        guards.unused_kps(
            ["特殊的平行四边形", "三角形", "梯形的中位线", "勾股定理"],
            ["特殊的平行四边形", "三角形、梯形的中位线", "勾股定理"],
        )
        == []
    )
    # 这一个知识点讲了两样，用上其中一样就是用上了它。
    assert guards.unused_kps(["三角形中位线"], ["三角形、梯形的中位线"]) == []
    assert guards.unused_kps(["勾股定理"], ["三角形、梯形的中位线", "勾股定理"]) == [
        "三角形、梯形的中位线"
    ]
