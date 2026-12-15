# 作者: Niles Yang，商用必究
"""孩子正等着的那道题，可以让出题员同时出几份、各验各的，哪一份先验过就用哪一份
（TUTOR_DRAFT_LANES，默认 1，只出一份）。

真实模型量出来的：一轮要 35 到 40 秒，十回里有一两回第一稿被打回，
还有一回出题员想到两三万 token、单次就是一分多钟。
两份同时出，一份慢、一份被打回，都不用孩子多等一轮；可每道题要多花一半 token。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import Settings
from app.db.models import KnowledgePoint, KpGradeRequirement, Question, Student
from app.harness import pipelines
from app.harness.invoke import InMemoryDecisionLog, Runtime
from app.llm.scripted import ScriptedProvider
from app.llm.types import ChatResult, Usage
from tests.test_drawing_flow import DRAWN, FIGURED, FIXED, MISMATCHED
from tests.test_engine import HARD_DRAFT, HARD_VERIFY, HELLO, Rig, js, no_wait, text_of

FAST_STEM = "解方程 $5x=10$。"
SLOW = js(
    {"stem": "解方程 $3x+1=7$", "solution_steps": ["移项", "同除以 3"], "final_answer": "$x=2$"}
)
FAST = js({"stem": FAST_STEM, "solution_steps": ["两边同除以 5"], "final_answer": "$x=2$"})
THIRD = js(
    {"stem": "解方程 $2x-1=9$", "solution_steps": ["移项", "同除以 2"], "final_answer": "$x=5$"}
)
PASSED = js({"verdict": "pass", "reasons": [], "solution_steps": ["略"], "final_answer": "x=2"})
PASSED_FIVE = js(
    {"verdict": "pass", "reasons": [], "solution_steps": ["略"], "final_answer": "x=5"}
)


def rejected(why: str) -> str:
    return js({"verdict": "fail", "reasons": [why], "solution_steps": ["略"], "final_answer": ""})


class Delayed(ScriptedProvider):
    """第几次调用回话前要等多久（None 是一直不回），像有的那份出得慢。

    剧本在调用发出去的时候就对号：两份同时出，谁先回话不改变谁拿到哪一句。记下每次调用的温度。
    """

    def __init__(self, replies: list[str], delays: list[float | None]) -> None:
        super().__init__(replies)
        self.delays = delays
        self.heats: list[float | None] = []
        self.cancelled = 0

    async def chat(self, messages, **options) -> ChatResult:
        index = len(self.seen)
        self.seen.append(messages)
        self.heats.append(options.get("temperature"))
        delay = self.delays[min(index, len(self.delays) - 1)]
        try:
            if delay is not None:
                await asyncio.sleep(delay)
            else:
                await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        reply = self.replies[min(index, len(self.replies) - 1)]
        return ChatResult(
            content=reply, usage=Usage(input_tokens=10, output_tokens=5), model="scripted"
        )


@pytest.fixture
def learner(container):
    with container.db.session() as db:
        student = Student(name="陈舟", nickname="小舟", grade=6)
        db.add_all(
            [
                student,
                KnowledgePoint(id="M6-01", grade=6, name="一元一次方程", position=1),
                KpGradeRequirement(kp_id="M6-01", grade=6, requirement="掌握", tier_cap=6),
            ]
        )
        db.commit()
        return student.id


def rig(container, model, *, lanes: int = 2, stock: bool = False) -> Rig:
    return Rig(
        container,
        [],
        provider=model,
        stock=stock,
        runtime=replace(
            Runtime(
                provider=model,
                db=container.db.session_factory,
                log=InMemoryDecisionLog(),
                data_dir=Path(container.settings.data_dir),
                sleep=no_wait,
                judge_answers=False,
            ),
            draft_lanes=lanes,
        ),
    )


def stems(container) -> list[str]:
    with container.db.session() as db:
        return [question.stem for question in db.scalars(select(Question).order_by(Question.id))]


async def test_the_first_draft_to_pass_is_the_one_the_child_gets(container, learner):
    """第一份出得慢：第二份先验过就用第二份，慢的那份回来就记成作废，不进题库。"""
    model = Delayed([SLOW, FAST, PASSED, HELLO], delays=[0.3, 0, 0])
    engine = rig(container, model).engine
    practice_id = await engine.start(student_id=learner, kp_id="M6-01")

    view = engine.view(practice_id)
    assert view["item"]["status"] == "ready" and view["item"]["stem"] == FAST_STEM
    assert view["busy"] is False
    # 同时出的第二份温度调高，两份才不一样；验题员和教练照常。
    assert model.heats == [0.0, pipelines.LANE_TEMPERATURE, 0.0, 0.6]
    assert [entry.role for entry in engine.runtime.log.entries[:3]] == ["出题员", "验题员", "教练"]
    await pipelines.settle()  # 慢的那份这时候才回来
    loser = engine.runtime.log.entries[-1]
    assert loser.role == "出题员" and loser.status == "rewritten"
    assert [change.rule for change in loser.changes] == ["superseded"]
    # 它回来发现已经输了，没再叫验题员。
    assert model.heats == [0.0, pipelines.LANE_TEMPERATURE, 0.0, 0.6]
    assert stems(container) == [FAST_STEM]


async def test_every_complaint_is_carried_into_the_next_drafts(container, learner):
    """两份都没过：两份的意见都带给下一轮，下一轮还是同时出两份。

    真实模型里最常见的白等：这一稿缺甲、下一稿缺乙，改好一处又坏另一处。
    """
    fourth = js({"stem": "解方程 $4x=20$", "solution_steps": ["略"], "final_answer": "$x=5$"})
    model = Delayed(
        [
            SLOW,
            FAST,
            rejected("题目有歧义：乙"),
            rejected("题目有歧义：甲"),
            THIRD,
            fourth,
            PASSED_FIVE,
            rejected("太简单了"),
            HELLO,
        ],
        delays=[0.3, 0, 0],
    )
    engine = rig(container, model).engine
    practice_id = await engine.start(student_id=learner, kp_id="M6-01")

    view = engine.view(practice_id)
    assert view["item"]["status"] == "ready" and view["item"]["stem"] == "解方程 $2x-1=9$"
    # 两轮都是两份同时出；第二轮里先验过的那一份胜出，另一份回来记成作废。
    assert model.heats == [0.0, 0.8, 0.0, 0.0, 0.0, 0.8, 0.0, 0.0, 0.6]
    for at in (4, 5):
        said = "\n".join(text_of(message) for message in model.seen[at])
        assert "题目有歧义：乙" in said and "题目有歧义：甲" in said
    assert "验题员打回了前面几道题" in "\n".join(text_of(m) for m in model.seen[4])
    await pipelines.settle()
    assert stems(container) == ["解方程 $2x-1=9$"]


async def test_one_lane_finishing_its_figure_does_not_erase_the_other_lanes_revision(
    container, learner
):
    """两份都要配图：第一份的图被验题员挑出毛病，第二份图画得慢、这时才画完。

    第二份画完图，不能把第一份“要照上一稿改”的那一稿清掉：下一轮第一份还是照上一稿改，
    不从头另画。（2026-12-15 之前两份共用一份状态，谁后画完谁清掉。）
    """
    passed = js({"verdict": "pass", "reasons": [], "solution_steps": ["略"], "final_answer": "x=2"})
    other = js({**json.loads(FIGURED), "final_answer": "$x=3$"})
    model = Delayed(
        # 第一轮：两份出题、第一份画图、第二份画图（慢 0.3 秒）、第一份核对（图有毛病）、
        # 第二份核对（答案不对）。
        [FIGURED, other, DRAWN, DRAWN, MISMATCHED, rejected("答案算错了")],
        delays=[0, 0, 0, 0.3, 0],
    )
    # 第二轮：第一份照上一稿改图、核对过了；第二份落选。
    model.replies += [FIGURED, other, FIXED, DRAWN, passed, passed, HELLO]
    engine = rig(container, model).engine
    practice_id = await engine.start(student_id=learner, kp_id="M6-01")

    view = engine.view(practice_id)
    stem = json.loads(FIGURED)["stem"]
    assert view["item"]["status"] == "ready"
    assert view["item"]["stem"].startswith(stem) and "question.svg" in view["item"]["stem"]
    # 只有第一份第二轮的画图员拿到了上一稿；第二份的还是从头画。
    said = ["\n".join(text_of(m) for m in messages) for messages in model.seen]
    assert [at for at, text in enumerate(said) if "## 上一稿的画法" in text] == [8]
    revised = [
        change.note
        for entry in engine.runtime.log.entries
        for change in entry.changes
        if change.rule == "figure_revised"
    ]
    assert revised == [
        "上一稿 8 样，原样留着 7 样，改了或新加了 0 样，去掉了 1 样；点 4 个改成 4 个"
    ]
    await pipelines.settle()
    with container.db.session() as db:
        drawn = db.scalars(select(Question)).one().figures["program"]["draw"]
        assert "tick" not in {element["what"] for element in drawn}  # 进题库的是改过的那张图


async def test_a_draft_still_waiting_when_the_other_wins_is_dropped_when_the_app_closes(
    container, learner
):
    """落选的那份一直不回话：应用关了就不等它了。"""
    model = Delayed([SLOW, FAST, PASSED, HELLO], delays=[None, 0, 0])
    engine = rig(container, model).engine
    practice_id = await engine.start(student_id=learner, kp_id="M6-01")
    assert engine.view(practice_id)["item"]["stem"] == FAST_STEM
    assert len(pipelines._winding_down) == 1 and model.cancelled == 0

    await engine.close()
    await asyncio.sleep(0)  # 收尾的回调排在这一步之后
    assert pipelines._winding_down == set() and model.cancelled == 1


async def test_stocking_in_the_background_still_drafts_only_one(container, learner):
    """后台备题没人干等：不多出一份，不多花 token。"""
    model = Delayed([SLOW, FAST, PASSED, HELLO, HARD_DRAFT, HARD_VERIFY], delays=[0.3, 0])
    engine = rig(container, model, stock=True).engine
    practice_id = await engine.start(student_id=learner, kp_id="M6-01")

    await engine.stock_wait(practice_id)
    await pipelines.settle()
    # 头四次是孩子等的这道题（两份里第二份先过），后两次是后台备下一档：只出一份。
    assert model.heats == [0.0, pipelines.LANE_TEMPERATURE, 0.0, 0.6, 0.0, 0.0]
    with container.db.session() as db:
        assert [question.difficulty_tier for question in db.scalars(select(Question))] == [3, 4]


async def test_the_application_drafts_in_parallel_only_when_a_model_is_connected(container):
    """没接模型（测试、回放用的模拟模型）只出一份：它的回话按先后对号。接了模型照设置的来。"""
    assert Settings().draft_lanes == 1  # 默认只出一份：多出一份多花一半 token，只快几秒
    assert container.get_engine().runtime.draft_lanes == 1
    container.draft_lanes = 2
    container.engine = None
    assert container.get_engine().runtime.draft_lanes == 1  # 模拟模型：设了也不出两份
    container.engine = None
    resolved = container.resolve_llm()
    container.resolve_llm = lambda: replace(resolved, mode="openai")  # type: ignore[method-assign]
    container.llm = ScriptedProvider([])
    assert container.get_engine().runtime.draft_lanes == 2
