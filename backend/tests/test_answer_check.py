# 作者: Niles Yang，商用必究
"""出题员和验题员的答案写法不同、程序比不出一致时，请核对员再看一遍。

它说“是同一个答案”还得过一关：它抄下来的结论得盖住两边的答案。过了，这道题才算对上；
没回话、说对不上、漏看了，都照旧算对不上。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import select

from app.agents.schemas import AnswerCheck, DraftQuestion, Verification
from app.db.models import DecisionRow, KnowledgePoint, KpGradeRequirement, Question, Student
from app.harness import pipelines
from app.harness.guards import check_answer_judge, check_new_question
from app.harness.invoke import ACCEPTED, FAILED, REWRITTEN, InMemoryDecisionLog, Runtime
from app.harness.sessions import Engine
from app.harness.text import answers_agree, literally_same, uncovered
from app.llm.scripted import ScriptedProvider
from app.llm.types import LLMError
from tests.test_engine import DRAFT, HELLO, VERIFY, js, no_wait, text_of

# 物理真实跑出来的一类：数一样，回答是非的那一问两边措辞不同。程序照写法比，比不出一致。
# （要“说明理由”的小问本来就跳过不比，所以这里不写这四个字。）
STEM = (
    "用高速摄像机拍摄蜜蜂飞行：蜜蜂翅膀在 2 s 内完成 60 次完整振动，发出的嗡嗡声的频率"
    "等于翅膀振动的频率。（1）求蜜蜂翅膀的实际振动频率；"
    "（2）小明说：“蚊子发出的声音更尖，是因为它的翅膀振动幅度更大。”这句话对吗？"
)
MINE = r"(1) 蜜蜂 300 Hz；(2) 不对，声音更尖是因为频率更高、音调更高，与翅膀振幅无关"
THEIRS = r"(1) 蜜蜂 \(300\ \text{Hz}\)；(2) 不对，音调由频率决定，振幅影响响度"
MINE_SAID = ["蜜蜂 300 Hz", "不对，声音更尖是因为频率更高、音调更高，与翅膀振幅无关"]
THEIRS_SAID = ["蜜蜂 300 Hz", "不对，音调由频率决定，振幅影响响度"]
JUDGE = "核对员"


def draft() -> str:
    return js(
        {
            "stem": STEM,
            "solution_steps": ["60 次 ÷ 2 s = 30 Hz？不对，回放是慢动作", "实际每秒 300 次"],
            "final_answer": MINE,
        }
    )


def verified() -> str:
    return js({"verdict": "pass", "solution_steps": ["同上"], "final_answer": THEIRS})


def judged(
    same: bool, *, mine=MINE_SAID, theirs=THEIRS_SAID, reason: str = "数一样，理由的措辞不同"
) -> str:
    return js({"same": same, "reason": reason, "mine": mine, "theirs": theirs})


@pytest.fixture
def learner(container):
    with container.db.session() as db:
        student = Student(name="陈舟", nickname="小舟", grade=8)
        db.add_all(
            [
                student,
                KnowledgePoint(id="M6-05", grade=8, name="声音的特性", position=1),
                KpGradeRequirement(kp_id="M6-05", grade=8, requirement="掌握", tier_cap=6),
            ]
        )
        db.commit()
        return student.id


def rig(container, replies: list[str], errors: list | None = None) -> Engine:
    """一台请得到核对员的引擎。剧本和回放用的那台默认不请。"""
    return Engine(
        Runtime(
            provider=ScriptedProvider(replies, errors=errors),
            db=container.db.session_factory,
            log=InMemoryDecisionLog(),
            data_dir=Path(container.settings.data_dir),
            sleep=no_wait,
            judge_answers=True,
        )
    )


def roles(engine: Engine) -> list[str]:
    return [entry.role for entry in engine.runtime.log.entries]


def rules(engine: Engine) -> list[list[str]]:
    return [
        [change.rule for change in entry.changes] if entry.changes else []
        for entry in engine.runtime.log.entries
    ]


# ---------- 程序比不出一致的这一对 ----------


def test_the_pair_used_here_really_is_one_the_program_cannot_match():
    assert not answers_agree(MINE, THEIRS)


# ---------- 它抄的结论盖没盖住整个答案 ----------


@pytest.mark.parametrize(
    ("answer", "quotes", "said"),
    [
        (MINE, MINE_SAID, ""),
        # 抄的和原文排版不同，照样认。
        (r"\(2.67\times10^{3}\,\text{kg/m}^3\)", ["2.67×10³ kg/m³"], ""),
        (r"\(\frac{1}{2}\) 米", ["1/2 米"], ""),
        ("不能，方向水平向左", ["不能", "方向水平向左"], ""),
        # 抄了一条答案里没有的。
        ("600 Pa", ["600 Pa", "200 件"], "有一条“200件”不在答案里"),
        # 漏了一问、漏了一个数、漏了半句话。
        (r"(1) 600 Pa；(2) 200 件", [r"(1) 600 Pa"], "没抄到第 (2) 问"),
        ("蜜蜂 300 Hz，蚊子 500 Hz", ["蜜蜂 300 Hz"], "漏了数"),
        ("不能，方向水平向左", ["不能"], "漏了话"),
        ("甲的速度为 5 m/s", ["速度为 5 m/s"], "漏了话"),
        # 一条也没抄。
        ("600 Pa", [], "是空的"),
        ("600 Pa", ["(1)"], "是空的"),
    ],
)
def test_quotes_have_to_cover_the_whole_answer(answer, quotes, said):
    assert uncovered(answer, quotes) == said


# ---------- 它的判断能不能用 ----------


def test_a_judgement_of_different_is_taken_as_it_is():
    proposal = AnswerCheck(same=False, reason="第 (2) 问说的不是一回事")
    assert check_answer_judge(proposal, mine=MINE, theirs=THEIRS) == (False, [])


def test_a_judgement_of_same_that_covers_both_answers_confirms_the_answers():
    proposal = AnswerCheck(same=True, reason="措辞不同", mine=MINE_SAID, theirs=THEIRS_SAID)
    assert check_answer_judge(proposal, mine=MINE, theirs=THEIRS) == (True, [])


def test_a_judgement_of_same_that_skipped_part_of_an_answer_is_not_adopted():
    proposal = AnswerCheck(
        same=True, reason="数都一样", mine=MINE_SAID, theirs=["蜜蜂 300 Hz", "不对，音调由频率决定"]
    )
    settled, changes = check_answer_judge(proposal, mine=MINE, theirs=THEIRS)
    assert not settled
    assert [change.rule for change in changes] == ["answer_check_incomplete"]
    assert "验题员" in changes[0].note and "漏了第 (2) 问里的话" in changes[0].note
    # 只漏了出题员那一侧的，也一样不采纳。
    proposal = AnswerCheck(same=True, reason="数都一样", mine=["蜜蜂 300 Hz"], theirs=THEIRS_SAID)
    settled, changes = check_answer_judge(proposal, mine=MINE, theirs=THEIRS)
    assert not settled and "出题员" in changes[0].note


# ---------- 放进出题的流程里 ----------


async def test_when_the_judge_says_same_and_covers_everything_the_question_is_kept(
    container, learner
):
    engine = rig(container, [draft(), verified(), judged(True), HELLO])
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    item = engine.view(practice_id)["item"]
    assert item["status"] == "ready" and item["stem"] == STEM
    assert roles(engine) == ["出题员", "验题员", JUDGE, "教练"]
    # 三行都记着：这道题的答案不是程序比出来的，是核对员判的。
    assert rules(engine) == [["answers_same"], ["answers_same"], ["answers_same"], []]
    assert "措辞不同" in engine.runtime.log.entries[2].changes[0].note
    with container.db.session() as db:
        assert len(db.scalars(select(Question)).all()) == 1
    # 给它看的是题目和两边的答案，原样。
    sent = text_of(engine.runtime.provider.seen[2][-1])
    assert sent.startswith(f"## 题目\n\n{STEM}\n\n## 出题员的最终答案\n\n{MINE}\n\n")
    assert f"## 验题员的最终答案\n\n{THEIRS}" in sent


async def test_when_the_judge_says_different_the_question_is_still_set_again(container, learner):
    engine = rig(
        container,
        [
            draft(),
            verified(),
            judged(False, reason="第 (2) 问说的不是一回事"),
            DRAFT,
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert roles(engine) == ["出题员", "验题员", JUDGE, "出题员", "验题员", "教练"]
    # 核对员判对不上，它的判断原样采纳；头两行照旧记着被打回。
    assert rules(engine) == [["new_question"], ["new_question"], [], [], [], []]


async def test_when_the_judge_says_same_but_skipped_part_of_an_answer_it_is_not_adopted(
    container, learner
):
    engine = rig(
        container,
        [
            draft(),
            verified(),
            judged(True, mine=MINE_SAID, theirs=["蜜蜂 300 Hz", "不对，音调由频率决定"]),
            DRAFT,
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    entry = engine.runtime.log.entries[2]
    assert entry.role == JUDGE and entry.status == REWRITTEN
    assert [change.rule for change in entry.changes] == ["answer_check_incomplete"]
    assert rules(engine) == [
        ["new_question"],
        ["new_question"],
        ["answer_check_incomplete"],
        [],
        [],
        [],
    ]
    with container.db.session() as db:
        assert len(db.scalars(select(Question)).all()) == 1


async def test_when_the_judge_does_not_answer_the_question_is_still_set_again(container, learner):
    engine = rig(
        container,
        [draft(), verified(), "", DRAFT, VERIFY, HELLO],
        errors=[None, None, LLMError("接口不通"), None, None, None],
    )
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    # 核对员没回上来也记一行（失败的），这道题照旧打回重出。
    assert roles(engine) == ["出题员", "验题员", JUDGE, "出题员", "验题员", "教练"]
    assert engine.runtime.log.entries[2].status == FAILED


async def test_the_judge_is_only_asked_when_the_answers_are_what_is_wrong(container, learner):
    too_easy = js({"verdict": "pass", "final_answer": THEIRS, "difficulty_match": "too_easy"})
    engine = rig(container, [draft(), too_easy, DRAFT, VERIFY, HELLO])
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    # 难度不符的，题本来就出得不对，不劳核对员。
    assert roles(engine) == ["出题员", "验题员", "出题员", "验题员", "教练"]


async def test_the_judge_can_be_switched_off(container, learner):
    engine = rig(container, [draft(), verified(), DRAFT, VERIFY, HELLO])
    engine.runtime = replace(engine.runtime, judge_answers=False)
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert roles(engine) == ["出题员", "验题员", "出题员", "验题员", "教练"]
    assert rules(engine)[:2] == [["new_question"], ["new_question"]]
    assert all(entry.status == ACCEPTED for entry in engine.runtime.log.entries[2:])


# ---------- 规则算“对上”、可两边不是一字不差的：也归核对员判 ----------

# 规则说“一边写了单位、一边没写不算不同”，所以这一对规则算对上；可两边不是一字不差。
PLAIN_STEM = "一个正方形的边长为 \\(2.5\\ \\mathrm{m}\\)，求它的周长。"
DRAFT_METRES = js({"stem": PLAIN_STEM, "solution_steps": ["4 × 2.5 = 10"], "final_answer": "10 米"})
VERIFY_BARE = js({"verdict": "pass", "solution_steps": ["4 × 2.5 = 10"], "final_answer": "10"})


def test_the_rules_pair_here_is_matched_by_the_rules_but_not_literally():
    assert answers_agree("10 米", "10") and not literally_same("10 米", "10")
    verdict = check_new_question(
        DraftQuestion(stem=PLAIN_STEM, solution_steps=["4 × 2.5 = 10"], final_answer="10 米"),
        Verification(verdict="pass", final_answer="10"),
    )
    assert verdict.accepted and verdict.by_rules


async def test_when_the_rules_match_and_the_judge_agrees_the_question_is_kept(container, learner):
    said = js({"same": True, "reason": "只是出题员多写了单位", "mine": ["10 米"], "theirs": ["10"]})
    engine = rig(container, [DRAFT_METRES, VERIFY_BARE, said, HELLO])
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert roles(engine) == ["出题员", "验题员", JUDGE, "教练"]
    assert rules(engine) == [["answers_same"], ["answers_same"], ["answers_same"], []]


async def test_when_the_rules_match_but_the_judge_disagrees_the_question_is_set_again(
    container, learner
):
    said = js(
        {
            "same": False,
            "reason": "题目问的是厘米，出题员写成了米",
            "mine": ["10 米"],
            "theirs": ["10"],
        }
    )
    engine = rig(container, [DRAFT_METRES, VERIFY_BARE, said, DRAFT, VERIFY, HELLO])
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert engine.view(practice_id)["item"]["stem"] != PLAIN_STEM
    assert roles(engine) == ["出题员", "验题员", JUDGE, "出题员", "验题员", "教练"]
    assert rules(engine) == [["new_question"], ["new_question"], [], [], [], []]
    assert "不是一回事" in engine.runtime.log.entries[0].changes[0].note
    # 第二轮两边的答案一字不差（$x=2$ 和 x=2），不劳核对员。
    with container.db.session() as db:
        assert len(db.scalars(select(Question)).all()) == 1


async def test_when_the_judge_says_same_without_covering_everything_the_rules_still_stand(
    container, learner
):
    # 规则算对上的那一对：核对员也说相同、可它没抄全。两个都说相同，照规则的来，不为抄漏了打回。
    sloppy = js({"same": True, "reason": "数都一样", "mine": ["10 米"], "theirs": []})
    engine = rig(container, [DRAFT_METRES, VERIFY_BARE, sloppy, HELLO])
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert roles(engine) == ["出题员", "验题员", JUDGE, "教练"]
    assert rules(engine) == [[], [], ["answer_check_incomplete"], []]


async def test_when_the_judge_stays_silent_the_rules_still_stand(container, learner):
    engine = rig(
        container,
        [DRAFT_METRES, VERIFY_BARE, "", HELLO],
        errors=[None, None, LLMError("接口不通"), None],
    )
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert engine.view(practice_id)["item"]["stem"] == PLAIN_STEM


async def test_answers_that_are_identical_apart_from_layout_never_reach_the_judge(
    container, learner
):
    assert literally_same("$x=2$", "x=2")
    engine = rig(container, [DRAFT, VERIFY, HELLO])
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    assert roles(engine) == ["出题员", "验题员", "教练"]


async def test_the_engine_the_application_builds_asks_the_judge_by_default(container, learner):
    """平时用的是 container 装出来的引擎：接了模型（这里换成剧本）就请核对员。"""
    container.llm = ScriptedProvider([draft(), verified(), judged(True), HELLO])
    # 测试的配置里没有密钥，算“没接模型”；这里当成接了剧本模型。
    resolved = container.resolve_llm()
    container.resolve_llm = lambda: replace(resolved, mode="openai")  # type: ignore[method-assign]
    container.draft_lanes = 1  # 剧本按调用的先后对号，第一稿多出一份就对不上了
    engine = container.get_engine()
    practice_id = await engine.start(student_id=learner, kp_id="M6-05")

    assert engine.view(practice_id)["item"]["status"] == "ready"
    with container.db.session() as db:
        rows = db.scalars(select(DecisionRow).order_by(DecisionRow.id)).all()
    assert [row.role for row in rows] == ["出题员", "验题员", JUDGE, "教练"]


async def test_when_the_rules_match_a_long_answer_the_judge_is_not_kept_waiting(container, learner):
    """规则算对上的长答案不再请核对员：它对长答案要想一分多钟，孩子白等。规则比不出一致的再长也请。"""
    long_stem = "求金属块的 (1) 底面积；(2) 密度；(3) 质量；(4) 体积。"
    long_answer = "(1) 底面积为 20 cm²；(2) 密度为 2.7 g/cm³；(3) 质量为 54 g；(4) 体积为 20 cm³"
    long_draft = js(
        {"stem": long_stem, "solution_steps": ["一步一步算"], "final_answer": long_answer}
    )
    long_verify = js(
        {"verdict": "pass", "final_answer": "(1) 20 cm²；(2) 2.7 g/cm³；(3) 54 g；(4) 20 cm³"}
    )
    # 规则算对上（量的名字不比），可两边不是一字不差：答案短的时候是要请核对员的。
    assert check_new_question(
        DraftQuestion(stem=long_stem, solution_steps=["一步一步算"], final_answer=long_answer),
        Verification(
            verdict="pass", final_answer="(1) 20 cm²；(2) 2.7 g/cm³；(3) 54 g；(4) 20 cm³"
        ),
    ).by_rules
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(pipelines, "SECOND_OPINION_UNTIL", 20)
        engine = rig(container, [long_draft, long_verify, HELLO])
        await engine.start(student_id=learner, kp_id="M6-05")
        assert roles(engine) == ["出题员", "验题员", "教练"]
