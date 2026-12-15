# 作者: Niles Yang，商用必究
"""错题本、到期复习和今天先练什么。模型按剧本来。

复习会话：出题员照着做错的题出变式，验题员独立解，孩子做完了按表现算过关没过关，记进复习计划。
选题由代码按记录排，不问模型。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app import dates
from app.db.models import (
    KnowledgePoint,
    KpGradeRequirement,
    MemoryItem,
    Mistake,
    PracticeSession,
    Question,
    Report,
    Review,
    SessionItem,
    Student,
    StudentKpState,
)
from app.harness import memory, mistakes, pipelines, planning, progress, student_model
from app.harness.invoke import REWRITTEN
from app.harness.sessions import EngineError
from app.harness.store import create_session
from app.harness.student_model import Attempt
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack
from tests.test_api_practice import HELLO, KEEP_GOING, SUMMARY, App
from tests.test_engine import CORRECT, NEXT, Rig, grading_json, js, text_of

KP = "M6-01"
ORIGINAL = "解方程 $3x+1=7$"
SOLUTION = ["移项，得 $3x=6$", "两边同除以 3，得 $x=2$"]
VARIANT = js(
    {
        "stem": "解方程 $5x-2=8$",
        "solution_steps": ["移项，得 $5x=10$", "两边同除以 5，得 $x=2$"],
        "final_answer": "$x=2$",
        "key_idea": "先移项",
    }
)
VARIANT2 = js(
    {
        "stem": "解方程 $2x+3=11$",
        "solution_steps": ["移项，得 $2x=8$", "两边同除以 2，得 $x=4$"],
        "final_answer": "$x=4$",
        "key_idea": "先移项",
    }
)


def verify(answer: str = "x=2") -> str:
    return js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["移项", "系数化为 1"],
            "final_answer": answer,
            "key_idea": "先移项",
        }
    )


def hint(level: int) -> str:
    return js({"reply": f"第 {level} 级提示。", "next_action": "give_hint", "hint_level": level})


@pytest.fixture
def children(container):
    """两个六年级的孩子，各练各的。本年级两个知识点。"""
    with container.db.session() as db:
        elder, younger = (
            Student(name="陈舟", nickname="小舟", grade=6),
            Student(name="陈溪", nickname="小溪", grade=6),
        )
        db.add_all(
            [
                elder,
                younger,
                KnowledgePoint(id=KP, grade=6, name="一元一次方程", position=1),
                KnowledgePoint(id="M6-02", grade=6, name="分数运算", position=2),
                KpGradeRequirement(kp_id=KP, grade=6, requirement="掌握", tier_cap=4),
            ]
        )
        db.commit()
        return elder.id, younger.id


def today() -> str:
    return dates.today().isoformat()


def in_days(count: int) -> str:
    return dates.add_days(dates.today(), count).isoformat()


def mistake_due(container, student_id: int, number: int = 1, **fields) -> int:
    """一道今天到期该复习的错题：昨天记下的，第一次复习就是今天。"""
    values = {
        "source": "session_item",
        "source_id": 1000 + number * 10 + student_id,
        "origin": f"练习第 {number} 题",
        "stem": ORIGINAL,
        "kp_ids": [KP],
        "tier": 3,
        # 概念不清：没学会一类的，走五轮复习（运算失误是手误一类的，只排两轮，见下面的那一段）。
        "error_type": "concept",
        "first_error_step": 2,
        "student_answer": "x=5",
        "solution_steps": SOLUTION,
        "final_answer": "$x=2$",
        "today": dates.add_days(dates.today(), -1),
    }
    with container.db.session() as db:
        mistake = mistakes.add(db, student_id=student_id, **{**values, **fields})
        db.commit()
        return mistake.id


def reviews_of(container, mistake_id: int) -> list[Review]:
    with container.db.session() as db:
        return list(
            db.scalars(
                select(Review)
                .where(Review.mistake_id == mistake_id)
                .order_by(Review.cycle, Review.sequence)
            ).all()
        )


def notes(view: dict) -> list[str]:
    return [turn["text"] for turn in view["turns"] if turn["kind"] == "note"]


# ---------- 复习会话 ----------


async def test_a_review_session_gives_the_child_a_variant_of_the_mistake(container, children):
    elder, _ = children
    mistake_id = mistake_due(container, elder)
    rig = Rig(container, [VARIANT, verify(), HELLO])
    practice_id = await rig.engine.start(student_id=elder, review=True)

    view = rig.engine.view(practice_id)
    assert (view["session"]["mode"], view["session"]["title"]) == ("review", "错题复习")
    assert view["session"]["reviews"] == {"index": 1, "left": 0}
    item = view["item"]
    assert item["status"] == "ready" and item["source"] == "review"
    # 这道错因是概念不清（没学会一类的）：第一轮的变式先退一档拆解（见 mistakes.tier_of）。
    assert (item["stem"], item["tier"], item["kp_names"]) == (
        "解方程 $5x-2=8$",
        2,
        ["一元一次方程"],
    )
    assert item["review"] == {
        "mistake_id": mistake_id,
        "origin": "练习第 1 题",
        "cycle": 1,
        "sequence": 1,
        "passed": None,
    }
    assert rig.engine.history(elder)[0]["title"] == "错题复习"
    assert notes(view)[:2] == [
        "今天有 1 道错题到期，一道一道来。",
        "错题复习：这道题是你在「练习第 1 题」做错的题的变式题，换了个样子再做一遍。先自己做。",
    ]
    # 出题员照着原题出变式，看不到学生当时的作答；验题员只看到变式题，看不到出题员的解答。
    setter = text_of(rig.seen[0][-1])
    assert "## 出一道变式题" in setter and ORIGINAL in setter and "x=5" not in setter
    assert "解方程 $5x-2=8$" in text_of(rig.seen[1][-1]) and ORIGINAL not in text_of(
        rig.seen[1][-1]
    )
    # 教练知道这是复习：看得到原题和当时的错因，开场白按复习来说。
    coach = text_of(rig.seen[2][-1])
    assert "## 这是一道错题复习" in coach and ORIGINAL in coach
    assert "当时的错因：概念不清，第 2 步出错。" in coach and "他当时的作答：x=5" in coach
    assert "这是一次错题复习的第一次说话" in coach
    assert rig.roles() == ["出题员", "验题员", "教练"]
    with container.db.session() as db:
        question = db.scalars(select(Question)).one()
        assert question.stem == "解方程 $5x-2=8$" and question.origin == "错题变式：练习第 1 题"
        assert reviews_of(container, mistake_id)[0].question_id == question.id


async def test_without_any_due_review_no_session_is_opened(container, children):
    elder, _ = children
    rig = Rig(container, [])
    with pytest.raises(EngineError, match="今天没有到期的错题复习"):
        await rig.engine.start(student_id=elder, review=True)
    # 另一个孩子的错题不算他的。
    mistake_due(container, children[1])
    with pytest.raises(EngineError, match="今天没有到期的错题复习"):
        await rig.engine.start(student_id=elder, review=True)
    with container.db.session() as db:
        assert db.scalars(select(PracticeSession)).all() == []
    assert rig.seen == []


async def test_doing_the_variant_alone_passes_the_review_and_schedules_the_next_one(
    container, children
):
    elder, _ = children
    mistake_id = mistake_due(container, elder)
    rig = Rig(container, [VARIANT, verify(), HELLO, CORRECT, NEXT, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, review=True)
    await rig.engine.submit(practice_id, text="5x=10\nx=2")

    view = rig.engine.view(practice_id)
    assert view["item"]["review"]["passed"] is True
    # 批改完先告诉学生这一次算不算过关；教练说换下一道，到期的没有了，这次复习自己收工。
    assert "这次复习算过关，下一次 2 天后。" in notes(view)
    # 批改之后请教练换下一道，别在一道复习题上接着追问。
    after = text_of(rig.seen[4][-1])
    assert "这道复习题做完了" in after.split("## 默认下一步")[1]
    assert "不要接着追问把这道题展开" in after
    session = view["session"]
    assert (session["status"], session["end_reason"]) == ("ended", "reviews_done")
    assert notes(view)[-2:] == ["到期的错题今天都复习过了。", "今天的复习到这里，辛苦了。"]
    assert session["summary"]["stats"]["reviews"] == {"passed": 1, "failed": 0}
    first, second, *rest = reviews_of(container, mistake_id)
    assert (first.status, first.result) == ("done", "correct")
    assert first.session_item_id == view["item"]["id"]
    # 过了一次，后面几次从今天起往后排：下一次两天后，再下一次六天后。
    assert (second.status, second.due_day) == ("pending", in_days(2))
    assert [row.due_day for row in rest] == [in_days(6), in_days(14), in_days(29)]
    with container.db.session() as db:
        mistake = db.get(Mistake, mistake_id)
        assert (mistake.status, mistake.times_reviewed, mistake.times_correct) == ("open", 1, 1)
        # 这次作答照常记进学生模型。
        state = db.scalars(select(StudentKpState)).one()
        assert (state.attempts, state.correct) == (1, 1)
    # 记忆管理员知道这是一次复习，数字是系统算的。
    assert rig.roles()[-1] == "记忆管理员"
    transcript = text_of(rig.seen[-1][-1])
    assert "这是一次错题复习：交了 1 道，过关 1 道，没过关 0 道。" in transcript
    assert "练习第 1 题 的错题变式" in transcript


async def test_failing_the_variant_starts_the_cycle_again_from_tomorrow(container, children):
    elder, _ = children
    mistake_id = mistake_due(container, elder)
    rig = Rig(container, [VARIANT, verify(), HELLO, grading_json(), KEEP_GOING, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, review=True)
    await rig.engine.submit(practice_id, text="3x=5\nx=5/3")

    view = rig.engine.view(practice_id)
    assert view["item"]["review"]["passed"] is False
    assert "这次复习还不算过关（还没做出来），明天换个样子再来一遍。" in notes(view)
    # 教练也知道系统的判定，照着说，不会说成“过关”。
    after = text_of(rig.seen[4][-1])
    assert "系统已经判定：这次复习还不算过关（还没做出来）" in after
    # 学生接着练了一会儿，然后自己结束：交过的那道按没过关记。
    await rig.engine.say(practice_id, "我再想想")
    await rig.engine.end(practice_id)
    assert rig.engine.view(practice_id)["session"]["summary"]["stats"]["reviews"] == {
        "passed": 0,
        "failed": 1,
    }
    reviews = reviews_of(container, mistake_id)
    assert [(row.cycle, row.sequence, row.status) for row in reviews[:5]] == [
        (1, number, "skipped") for number in range(1, 6)
    ]
    fresh = reviews[5:]
    assert len(fresh) == 5 and all(row.status == "pending" for row in fresh)
    # 重做记录里只有真做过的那一次；跟着作废的四次不算。
    with container.db.session() as db:
        record = mistakes.entry(db, db.get(Mistake, mistake_id), load_subject_pack("math"))[
            "history"
        ]
    assert [(row["cycle"], row["sequence"], row["passed"]) for row in record] == [(1, 1, False)]
    assert [row.due_day for row in fresh] == [
        in_days(1),
        in_days(3),
        in_days(7),
        in_days(15),
        in_days(30),
    ]


@pytest.mark.parametrize(
    ("script", "action", "why"),
    [
        ([hint(2), hint(2)], "hints", "要了提示"),
        ([js({"reply": "我们来看解答。", "next_action": "explain"})], "solution", "看了解答"),
    ],
)
async def test_a_variant_done_with_more_than_a_nudge_does_not_pass(
    container, children, script, action, why
):
    elder, _ = children
    mistake_id = mistake_due(container, elder)
    rig = Rig(container, [VARIANT, verify(), HELLO, *script, CORRECT, NEXT, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, review=True)
    if action == "hints":
        await rig.engine.hint(practice_id, 2)
        await rig.engine.hint(practice_id, 2)
    else:
        await rig.engine.view_solution(practice_id)
    await rig.engine.submit(practice_id, text="5x=10\nx=2")

    view = rig.engine.view(practice_id)
    assert view["item"]["grading"]["final_correct"] is True  # 题是做对了
    assert f"这次复习还不算过关（{why}），明天换个样子再来一遍。" in notes(view)
    assert view["session"]["status"] == "ended"
    assert reviews_of(container, mistake_id)[0].status == "skipped"


async def test_a_variant_done_after_the_first_hint_only_still_passes(container, children):
    elder, _ = children
    mistake_id = mistake_due(container, elder)
    rig = Rig(container, [VARIANT, verify(), HELLO, hint(1), CORRECT, NEXT, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, review=True)
    await rig.engine.hint(practice_id, 1)
    await rig.engine.submit(practice_id, text="5x=10\nx=2")
    assert "这次复习算过关，下一次 2 天后。" in notes(rig.engine.view(practice_id))
    assert reviews_of(container, mistake_id)[0].status == "done"


async def test_skipping_a_review_leaves_it_due_for_next_time(container, children):
    elder, _ = children
    first, second = mistake_due(container, elder, 1), mistake_due(container, elder, 2)
    rig = Rig(container, [VARIANT, verify(), HELLO, VARIANT2, verify("x=4"), HELLO, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, review=True)

    await rig.engine.next_question(practice_id)  # 第一道没做就跳过
    view = rig.engine.view(practice_id)
    assert view["item"]["position"] == 2 and view["item"]["stem"] == "解方程 $2x+3=11$"
    assert view["session"]["reviews"] == {"index": 2, "left": 0}
    await rig.engine.next_question(practice_id)  # 第二道也没做：到期的都过了一遍，收工
    view = rig.engine.view(practice_id)
    assert view["session"]["end_reason"] == "reviews_done"
    assert "reviews" not in view["session"]["summary"]["stats"]
    for mistake_id in (first, second):
        assert [row.status for row in reviews_of(container, mistake_id)] == ["pending"] * 5


async def test_a_review_session_stops_at_five_and_leaves_the_rest_for_next_time(
    container, children
):
    elder, _ = children
    for number in range(1, 7):
        mistake_due(container, elder, number)
    rig = Rig(container, [*([VARIANT, verify(), HELLO] * 5), SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, review=True)
    assert rig.engine.view(practice_id)["turns"][0]["text"] == (
        "今天有 6 道错题到期，这一次先做 5 道，剩下的回头再练。"
    )
    for _ in range(5):
        await rig.engine.next_question(practice_id)

    assert rig.engine.view(practice_id)["session"]["end_reason"] == "reviews_done"
    assert len(rig.seen) == 16
    with container.db.session() as db:
        assert len(db.scalars(select(SessionItem)).all()) == 5
        assert len(mistakes.due(db, elder)) == 6  # 一道都没做，全都还到期


async def test_a_review_whose_question_failed_to_prepare_is_tried_again(container, children):
    elder, _ = children
    mistake_due(container, elder)
    rig = Rig(container, [VARIANT, verify(), HELLO, VARIANT, verify(), HELLO])
    practice_id = await rig.engine.start(student_id=elder, review=True)
    with container.db.session() as db:
        # 出题中途应用关了：这道题作废，孩子看到的是“没有题”。
        db.scalars(select(SessionItem)).one().status = "void"
        db.commit()
    assert rig.engine.view(practice_id)["item"] is None

    await rig.engine.next_question(practice_id)
    view = rig.engine.view(practice_id)
    assert view["item"]["position"] == 2 and view["item"]["status"] == "ready"
    # 作废的那道不算做过：同一道错题重来，而不是跳到下一道。
    assert view["item"]["review"]["sequence"] == 1


async def test_when_setter_and_verifier_never_agree_the_child_redoes_the_original(
    container, children
):
    elder, _ = children
    mistake_due(container, elder, 1)
    unsolved = mistake_due(container, elder, 2, solution_steps=[], final_answer="")
    rig = Rig(container, [VARIANT, verify("x=9"), VARIANT2, verify("x=9"), HELLO, HELLO])
    practice_id = await rig.engine.start(student_id=elder, review=True)

    view = rig.engine.view(practice_id)
    item = view["item"]
    assert item["stem"] == ORIGINAL and item["solution_ready"] is True
    assert item["review"]["passed"] is None
    assert (
        notes(view)[1] == "错题复习：这道题你在「练习第 1 题」做错过，这次原题再做一遍。先自己做。"
    )
    assert rig.roles() == ["出题员", "验题员"] * 2 + ["教练"]
    with container.db.session() as db:
        assert db.scalars(select(Question)).all() == []  # 对不上的题不进题库
        # 参考解答就是原题当初那份。
        assert db.scalars(select(SessionItem)).one().solution_steps == SOLUTION

    await rig.engine.next_question(practice_id)
    item = rig.engine.view(practice_id)["item"]
    # 原题当初没能解出来：没有参考解答，照样可以做，和解题辅导里一样。
    assert item["stem"] == ORIGINAL and item["solution_ready"] is False
    assert item["review"]["mistake_id"] == unsolved


async def test_a_variant_identical_to_the_original_is_sent_back(container, children):
    elder, _ = children
    mistake_due(container, elder)
    same = js(
        {
            "stem": "解方程 $3x + 1 = 7$。",
            "solution_steps": SOLUTION,
            "final_answer": "$x=2$",
            "key_idea": "先移项",
        }
    )
    rig = Rig(container, [same, verify(), VARIANT, verify(), HELLO])
    practice_id = await rig.engine.start(student_id=elder, review=True)

    assert rig.engine.view(practice_id)["item"]["stem"] == "解方程 $5x-2=8$"
    assert "上一道题被打回了：这道题和原题一模一样，不算变式题。" in text_of(rig.seen[2][-1])
    assert rig.log.entries[0].status == REWRITTEN


async def test_the_next_variant_is_made_in_the_background_while_the_child_works(
    container, children
):
    elder, _ = children
    mistake_due(container, elder, 1)
    mistake_due(container, elder, 2)
    rig = Rig(
        container,
        [VARIANT, verify(), HELLO, VARIANT2, verify("x=4"), CORRECT, NEXT, SUMMARY],
        stock=True,
    )
    practice_id = await rig.engine.start(student_id=elder, review=True)
    # 第一道题出好了，学生还在做：后台已经在备第二道的变式。
    await rig.engine.stock_wait(practice_id)
    assert rig.roles()[:5] == ["出题员", "验题员", "教练", "出题员", "验题员"]

    await rig.engine.submit(practice_id, text="5x=10\nx=2")
    view = rig.engine.view(practice_id)
    assert view["item"]["position"] == 2 and view["item"]["stem"] == "解方程 $2x+3=11$"
    # 第二道是现成的：没有再找出题员和验题员。
    # 第二道的开场白照常请教练说一句。
    assert rig.roles() == ["出题员", "验题员", "教练", "出题员", "验题员", "批改员", "教练", "教练"]


# ---------- 排期 ----------


def test_however_long_the_child_stayed_away_only_the_next_review_is_due(container, children):
    elder, _ = children
    with container.db.session() as db:
        mistake = mistakes.add(
            db,
            student_id=elder,
            source="paper_item",
            source_id=1,
            origin="卷子《期中卷》第 5 题",
            stem="解方程",
            today=dates.add_days(dates.today(), -20),
        )
        db.commit()
        mistake_id = mistake.id
    # 二十天没复习：第一、二、三次都过了日子，也不能连做三道同一道错题的变式。
    with container.db.session() as db:
        due = mistakes.due(db, elder)
        assert [review.sequence for review in due] == [1]
        assert mistakes.upcoming(db, elder) == []
        # 做过来之：后面的几次从今天起往后排，间隔照旧，不挤到一起。
        mistakes.settle(db, due[0], correct=True)
        db.commit()
        rest = reviews_of(container, mistake_id)[1:]
    assert [row.due_day for row in rest] == [in_days(2), in_days(6), in_days(14), in_days(29)]


def test_a_relapse_is_remembered_and_mastery_puts_the_old_notes_away(container, children):
    """隔了几天再做又没做出来：记一条观察，下次教这个知识点时教练知道这道坎还在。
    五轮都过了：挂着它的旧观察收起来，教练不用再反复提醒；不挂它的不动。"""
    elder, _ = children
    with container.db.session() as db:
        old = memory.add(
            db, student_id=elder, kind="observation", text="解方程时移项忘变号", kp_ids=[KP]
        )
        loose = memory.add(db, student_id=elder, kind="observation", text="喜欢先说思路再动笔")
        mistake = mistakes.add(
            db,
            student_id=elder,
            source="paper_item",
            source_id=7,
            origin="卷子《期中卷》第 5 题",
            stem="解方程 $3x+1=7$",
            kp_ids=[KP],
            error_type="concept",
        )
        mistake_id = mistake.id
        name = kb.kp_name(db, KP)
        why = load_subject_pack("math").error_type_name("concept")
        # 第二次复习（隔三天）没过。
        second = db.scalar(
            select(Review).where(Review.mistake_id == mistake_id, Review.sequence == 2)
        )
        mistakes.settle(db, second, correct=False)
        db.commit()
        notes = memory.visible(db, student_id=elder, kinds=["observation"])
        assert notes[0].text == f"{name}的错题隔了 2 天重做又没做出来，还是错在{why}"
        assert notes[0].kp_ids == [KP] and notes[0].subject == "math"
        # 另起一轮，五次都过：掌握。
        again = db.scalars(
            select(Review)
            .where(Review.mistake_id == mistake_id, Review.status == "pending")
            .order_by(Review.sequence)
        ).all()
        assert [row.sequence for row in again] == [1, 2, 3, 4, 5]
        for row in again:
            mistakes.settle(db, row, correct=True)
        db.commit()
        assert db.get(Mistake, mistake_id).status == "mastered"
        assert db.get(MemoryItem, old.id).hidden_why == mistakes.OVERCOME_WHY
        assert db.get(MemoryItem, loose.id).hidden_at is None


def test_a_mistake_recorded_in_help_keeps_the_note_about_its_figure(container, children):
    """带图的题进错题本时，图的说法跟题干记在一起：以后照着它出变式要用。"""
    elder, _ = children
    with container.db.session() as db:
        session = create_session(db, student_id=elder, mode="photo")
        db.add(
            SessionItem(
                student_id=elder,
                session_id=session.id,
                position=1,
                source="photo",
                stem="如图，求 $x$ 的值。",
                figure_note="一个直角三角形，两条直角边是 3 和 4",
                status="graded",
                grading={"result": {"final_correct": False, "steps": []}, "score": 0.0},
            )
        )
        db.commit()
        assert pipelines._record_mistakes(db, session) == 1
        db.commit()
        mistake = db.scalars(select(Mistake)).one()
        assert mistake.stem == (
            "如图，求 $x$ 的值。\n（题目配图：一个直角三角形，两条直角边是 3 和 4）"
        )


# ---------- 今天先练什么 ----------


A1, A2, B1, C1 = "M7-0101", "M7-0102", "M7-0201", "M7-0301"
EARLIER = "M6-0101"
CH1, CH2, CH3 = "第 1 章 一元一次方程", "第 2 章 分数运算", "第 3 章 比和比例"


@pytest.fixture
def house(container):
    """七年级的孩子。本年级三章，六年级还有一章学过的。"""
    with container.db.session() as db:
        student = Student(name="陈舟", grade=7, selected_subjects=["math"])
        db.add_all(
            [
                student,
                KnowledgePoint(id=EARLIER, grade=6, name="整数和整除", chapter="第 6 章 数"),
                KnowledgePoint(id=A1, grade=7, name="一元一次方程", chapter=CH1, position=1),
                KnowledgePoint(id=A2, grade=7, name="一元一次方程的应用", chapter=CH1, position=2),
                KnowledgePoint(id=B1, grade=7, name="分数运算", chapter=CH2, position=1),
                KnowledgePoint(id=C1, grade=7, name="比和比例", chapter=CH3, position=1),
                KpGradeRequirement(kp_id=A1, grade=7, requirement="掌握", tier_cap=6),
            ]
        )
        db.commit()
        return student.id


def practice(db, student_id: int, kp_id: str, scores: list[float], tiers: int = 3) -> None:
    """这个孩子在某个知识点上练过几题：每题的得分，和第几档（默认都是第 3 档）。"""
    tier_list = [tiers] * len(scores) if isinstance(tiers, int) else tiers
    attempts = [
        Attempt(kp_ids=(kp_id,), tier=tier, score=score)
        for tier, score in zip(tier_list, scores, strict=True)
    ]
    student_model.apply_session(db, student_id=student_id, attempts=attempts)


def today_plan(container, student_id: int, minutes: int = 60) -> dict:
    """今天的建议。时间默认放宽到一小时，看的是排序；够不够时间另有测试。"""
    with container.db.session() as db:
        return planning.plan(db, db.get(Student, student_id), minutes=minutes)


def outline(plan: dict) -> list[tuple]:
    return [
        (entry["kind"], entry.get("kp_id", ""), entry.get("tier", 0)) for entry in plan["entries"]
    ]


def test_nothing_is_suggested_before_the_parent_says_how_far_school_has_got(container, house):
    plan = today_plan(container, house)
    assert plan["entries"] == [] and plan["due_reviews"] == 0
    assert "学校讲到哪了" in plan["note"]
    # 说过了讲到哪了：正在学的那一章排在最前面，然后是学过但还没练过的，讲得越近越靠前。
    with container.db.session() as db:
        progress.set_progress(db, db.get(Student, house), states={CH1: "taught", CH2: "current"})
    plan = today_plan(container, house)
    assert [kp_id for _, kp_id, _ in outline(plan)] == [B1, A2, A1, EARLIER]
    assert plan["entries"][0]["reason"] == "正在学这一章，还没练过：先做一题，看看从第几档合适"
    assert plan["entries"][1]["reason"] == "学过了，还没练过：先做一题，看看从第几档合适"
    assert plan["note"] == ""


def test_the_day_starts_with_due_reviews_then_what_matters_most(container, house):
    with container.db.session() as db:
        student = db.get(Student, house)
        progress.set_progress(db, student, states={CH1: "taught", CH2: "current"})
        db.add(
            Report(
                student_id=house,
                kind="baseline",
                title="起点报告",
                conclusions=[
                    {"kp_id": A1, "status": "shaky", "focus": True, "evidence": []},
                    {"kp_id": C1, "status": "mastered", "focus": False, "evidence": []},
                ],
            )
        )
        db.commit()
        # 第 3 章没讲：不推。
        practice(db, house, A1, [0.0])
        practice(db, house, A2, [1.0, 1.0, 0.0])
        practice(db, house, EARLIER, [1.0])
        mistakes.add(
            db,
            student_id=house,
            source="paper_item",
            source_id=1,
            origin="卷子《期中卷》第 5 题",
            stem="解方程",
            kp_ids=[A2],
            today=dates.add_days(dates.today(), -1),
        )
        db.commit()
    plan = today_plan(container, house)

    # 到期的复习排第一；然后是报告点名还不稳的、正在学的那一章、上次没做出来的、练得少的。
    assert outline(plan) == [
        ("review", "", 0),
        ("practice", A1, 3),
        ("practice", B1, 3),
        ("practice", A2, 4),
    ]
    review = plan["entries"][0]
    assert (review["count"], review["minutes"], review["kp_ids"]) == (1, 4, [A2])
    assert review["title"] == "复习 1 道到期的错题"
    assert review["reason"] == "到期了：一元一次方程的应用以前做错过，换个样子再做一遍"
    # 几道错题考了不同的知识点：只说第一个，再说一共几个（名字里常带顿号，连着念会混）。
    assert plan["entries"][1]["reason"] == "上一份报告说这里还不稳"
    assert plan["entries"][3]["reason"] == "学过了，上次在这里没做出来"
    assert (plan["minutes"], plan["estimated"], plan["due_reviews"]) == (60, 34, 1)
    assert plan["note"] == ""


def test_a_focused_topic_that_has_been_practised_well_drops_off_the_plan(container, house):
    with container.db.session() as db:
        progress.set_progress(db, db.get(Student, house), states={CH1: "taught", CH2: "current"})
        db.add_all(
            [
                Report(
                    student_id=house,
                    kind="exam",
                    title="考后复盘",
                    conclusions=[{"kp_id": A1, "status": "missing", "focus": True, "evidence": []}],
                ),
                Report(
                    student_id=house,
                    kind="exam",
                    title="很久以前的复盘",
                    created_at=utcnow() - timedelta(days=40),
                    conclusions=[{"kp_id": A2, "status": "shaky", "focus": True, "evidence": []}],
                ),
            ]
        )
        db.commit()
        practice(db, house, A1, [1.0, 1.0])  # 报告之后连着做对两回
    plan = today_plan(container, house)
    # 补上了的重点和太旧的报告都不再点名：A1、A2 都不在最前面。
    assert [kp_id for kind, kp_id, _ in outline(plan) if kind == "practice"][:1] == [B1]


def test_difficulty_comes_from_the_student_model_and_the_ceiling(container, house):
    with container.db.session() as db:
        progress.set_progress(db, db.get(Student, house), states={CH1: "current"})
        practice(db, house, A1, [1.0, 1.0], tiers=[3, 4])  # 第 4 档也独立做对过：接着从第 4 档练
        db.add(KpGradeRequirement(kp_id=A2, grade=7, requirement="理解", tier_cap=2))
        db.commit()
    plan = today_plan(container, house)
    # A1 按学生模型从第 4 档练；A2 这个年级最高只到第 2 档，就压在第 2 档。
    assert outline(plan)[:2] == [("practice", A1, 4), ("practice", A2, 2)]


def test_a_short_day_leaves_only_what_fits(container, house):
    with container.db.session() as db:
        progress.set_progress(db, db.get(Student, house), states={CH1: "taught", CH2: "current"})
        mistakes.add(
            db,
            student_id=house,
            source="paper_item",
            source_id=1,
            origin="卷子《期中卷》第 5 题",
            stem="解方程",
            kp_ids=[A1],
            today=dates.add_days(dates.today(), -1),
        )
        db.commit()
    # 不说有多少时间：按这个学段一次练习的上限算。七年级是 20 分钟，只排得下复习和一个知识点。
    with container.db.session() as db:
        default = planning.plan(db, db.get(Student, house))
    assert outline(default) == [("review", "", 0), ("practice", B1, 3)]
    assert (default["minutes"], default["estimated"]) == (20, 14)
    squeezed = today_plan(container, house, minutes=3)
    assert outline(squeezed) == [("review", "", 0)]  # 再紧也留一件


# ---------- 接口 ----------


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


REAL_KP = "M6-0302"  # 真实知识库里的“一元一次方程及其解法”


def record(app: App, student_id: int, number: int = 1, *, ago: int = 1) -> int:
    """记一道卷子上的错题。ago 是几天前错的：1 的话，第一次复习正好今天到期。"""
    with app.container.db.session_factory() as db:
        mistake = mistakes.add(
            db,
            student_id=student_id,
            source="paper_item",
            source_id=number,
            origin=f"卷子《期中卷》第 {number} 题",
            stem="解方程 $3x+1=7$",
            kp_ids=[REAL_KP],
            tier=3,
            error_type="concept",
            first_error_step=2,
            student_answer="x=5",
            solution_steps=SOLUTION,
            final_answer="$x=2$",
            today=dates.add_days(dates.today(), -ago),
        )
        db.commit()
        return mistake.id


def book(app: App, student_id: int, status: str = "open") -> dict:
    response = app.client.get("/api/mistakes", params={"student_id": student_id, "status": status})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_mistake_book_shows_each_review_and_lets_the_parent_retire_and_restore(app: App):
    child = app.child()
    other = app.child("陈溪")
    first = record(app, child["id"], 1)
    second = record(app, child["id"], 2)
    with app.container.db.session_factory() as db:
        first_review = db.scalar(
            select(Review).where(Review.mistake_id == first, Review.sequence == 1)
        ).id
    record(app, other["id"], 3)
    record(app, child["id"], 4, ago=0)  # 今天刚错的：明天才第一次复习

    page = book(app, child["id"])
    assert page["counts"] == {"open": 3, "due": 2, "mastered": 0, "retired": 0}
    assert page["upcoming"] == [{"due_day": in_days(1), "count": 1}]
    assert [row["id"] for row in page["rows"]] == [4, second, first]  # 新记的在前
    row = page["rows"][-1]
    assert (row["status"], row["status_word"], row["origin"]) == (
        "open",
        "在复习",
        "卷子《期中卷》第 1 题",
    )
    assert (row["kp_names"], row["tier_name"], row["error_name"]) == (
        ["一元一次方程及其解法"],
        "综合应用",
        "概念不清",
    )
    assert (row["student_answer"], row["first_error_step"]) == ("x=5", 2)
    assert (row["solution_steps"], row["final_answer"]) == (SOLUTION, "$x=2$")
    assert [step["interval_days"] for step in row["schedule"]] == [1, 3, 7, 15, 30]
    assert row["next"] == {"id": first_review, "sequence": 1, "due_day": today(), "overdue": True}
    assert row["created_at"].endswith("Z") and row["history"] == []

    # 家长觉得这道不值得再复习：收起来。记录留着。
    retired = app.client.post(
        f"/api/mistakes/{first}/retire", json={"reason": "读错了，不是这道题"}
    )
    assert retired.status_code == 200, retired.text
    assert (retired.json()["status"], retired.json()["note"]) == ("retired", "读错了，不是这道题")
    assert book(app, child["id"])["counts"] == {"open": 2, "due": 1, "mastered": 0, "retired": 1}
    assert [row["id"] for row in book(app, child["id"], "retired")["rows"]] == [first]
    # 另一个孩子的错题本不受影响。
    assert book(app, other["id"])["counts"]["open"] == 1

    # 想起来了，放回复习：从下一次接着排，明天先做一次。
    restored = app.client.post(f"/api/mistakes/{first}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "open" and restored.json()["note"] == ""
    assert restored.json()["next"] == {
        "id": first_review,
        "sequence": 1,
        "due_day": in_days(1),
        "overdue": False,
    }
    assert book(app, child["id"])["counts"]["retired"] == 0

    assert app.client.post(f"/api/mistakes/{first}/restore").status_code == 409  # 没收起
    assert app.client.post("/api/mistakes/9999/retire", json={"reason": ""}).status_code == 404
    assert app.client.post("/api/mistakes/9999/restore").status_code == 404
    refused = app.client.get("/api/mistakes", params={"student_id": child["id"], "status": "x"})
    assert refused.status_code == 422
    assert app.client.get("/api/mistakes", params={"student_id": 9999}).status_code == 404


def test_a_review_is_started_over_http_like_any_other_practice(app: App):
    child = app.child()
    record(app, child["id"])
    app.script(VARIANT, verify(), HELLO)
    response = app.client.post("/api/sessions", json={"student_id": child["id"], "review": True})
    assert response.status_code == 202, response.text
    view = response.json()
    assert (view["session"]["mode"], view["session"]["title"]) == ("review", "错题复习")
    assert (view["item"]["stem"], view["item"]["source"]) == ("解方程 $5x-2=8$", "review")
    assert view["item"]["review"]["sequence"] == 1 and view["item"]["review"]["passed"] is None
    assert view["session"]["reviews"] == {"index": 1, "left": 0}

    # 没有到期的错题就开不了，话里说清楚。
    fresh = app.child("陈溪")
    refused = app.client.post("/api/sessions", json={"student_id": fresh["id"], "review": True})
    assert refused.status_code == 409 and "今天没有到期的错题复习" in refused.json()["detail"]


def test_todays_suggestions_come_over_http(app: App):
    child = app.child()
    record(app, child["id"])
    response = app.client.get(f"/api/students/{child['id']}/today")
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["day"] == today() and plan["due_reviews"] == 1
    assert plan["entries"][0]["kind"] == "review" and plan["entries"][0]["count"] == 1
    assert "学校讲到哪了" in plan["note"] and plan["needs_progress"] is True
    assert app.client.get("/api/students/9999/today").status_code == 404


# ---------- 按错因分流：手误的轻量复核，没学会的专项拆解 ----------


def test_a_slip_gets_two_light_reviews_and_a_real_gap_gets_five(container, children):
    elder, _ = children
    with container.db.session() as db:
        slip = mistakes.add(
            db,
            student_id=elder,
            source="session_item",
            source_id=1,
            origin="练习第 1 题",
            stem=ORIGINAL,
            kp_ids=[KP],
            error_type="operation",
            tier=3,
        )
        gap = mistakes.add(
            db,
            student_id=elder,
            source="session_item",
            source_id=2,
            origin="练习第 2 题",
            stem=ORIGINAL,
            kp_ids=[KP],
            error_type="concept",
            tier=3,
        )
        # 没写错因的按没学会算：宁可多排几轮。
        blank = mistakes.add(
            db,
            student_id=elder,
            source="session_item",
            source_id=3,
            origin="练习第 3 题",
            stem=ORIGINAL,
            kp_ids=[KP],
            tier=3,
        )
        assert (slip.lane, gap.lane, blank.lane) == ("slip", "gap", "gap")
        assert [row.due_day for row in mistakes.pending_of(db, slip.id)] == [
            in_days(1),
            in_days(10),
        ]
        assert [row.interval_days for row in mistakes.pending_of(db, gap.id)] == [1, 3, 7, 15, 30]
        # 没学会一类的第一轮先退一档拆解，后面回到原来的档位；手误的照原档位，要验的是细心。
        assert (mistakes.tier_of(slip, 1), mistakes.tier_of(gap, 1), mistakes.tier_of(gap, 2)) == (
            3,
            2,
            3,
        )
        assert mistakes.entry(db, slip, load_subject_pack("math"))["lane_word"] == "轻量复核"
        assert mistakes.entry(db, gap, load_subject_pack("math"))["lane_word"] == "专项拆解"
    # 历史课没有“手误”一类的错因：同一句话在历史里也算没学会。
    assert mistakes.lane_of("operation", "history") == "gap"


async def test_a_gap_is_restructured_one_tier_down_and_a_slip_just_changes_the_numbers(
    container, children
):
    elder, younger = children
    mistake_due(container, elder, error_type="concept")
    mistake_due(container, younger, error_type="operation")  # 运算失误：手误
    rig = Rig(container, [VARIANT, verify(), HELLO])
    session_id = await rig.engine.start(student_id=elder, review=True)
    assert rig.engine.view(session_id)["item"]["tier"] == 2  # 先退一档
    setter = text_of(rig.seen[0][-1])
    assert "换一个情境外壳" in setter and "只换数字、只换名字不算换外壳" in setter

    rig = Rig(container, [VARIANT, verify(), HELLO])
    session_id = await rig.engine.start(student_id=younger, review=True)
    assert rig.engine.view(session_id)["item"]["tier"] == 3
    setter = text_of(rig.seen[0][-1])
    assert "换个数值或者换个说法" in setter and "换一个情境外壳" not in setter
