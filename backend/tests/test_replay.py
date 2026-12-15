# 作者: Niles Yang，商用必究
"""回放真实模型的输出：模型照原样说话时，引擎也得照原样走完，把关结果一道都不差。

样本在 tests/replay/，由 `uv run python -m app.cli export-replay` 从一次真实练习里导出：
只有模型说过的话和学生交的作答，没有密钥，也没有孩子的档案。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.db.models import Student
from app.kb import loader
from app.llm.types import LLMError
from tests.test_engine import Rig

REPLAYS = Path(__file__).parent / "replay"


def tape(name: str) -> dict:
    return json.loads((REPLAYS / f"{name}.json").read_text(encoding="utf-8"))


def player(recording: dict) -> tuple[list[str], list[LLMError | None]]:
    """样本变成剧本：成功的调用照原样回话，失败的抛同一个错。"""
    calls = recording["calls"]
    replies: list[str] = []
    for call in calls:
        replies.append(call["reply"])
        if "salvaged" in call["rules"]:
            # 这一次模型先说了一段话，被要求重写，后两次回的是空的。样本里只留了那段话。
            replies += ["", ""]
    errors = [LLMError("回放：这一次模型没有回话") if call["failed"] else None for call in calls]
    # 一次决策可能对应好几次接口调用，错误按决策对号，所以补齐。
    errors += [None] * (len(replies) - len(errors))
    return replies, errors


def held_for_a_look_back(view: dict) -> bool:
    """系统刚摆出“回顾一下再走”那一句：这道题被留下了。"""
    last = view["turns"][-1] if view["turns"] else {}
    return bool((last.get("meta") or {}).get("reflect"))


@pytest.mark.parametrize("name", ["factoring_grade7", "coach_after_praise"])
async def test_a_session_recorded_from_the_real_model_replays_end_to_end(container, name):
    recording = tape(name)
    replies, errors = player(recording)
    with container.db.session() as db:
        loader.sync(db, loader.read())
        student = Student(name="回放", nickname="小试", grade=recording["grade"])
        db.add(student)
        db.commit()
        student_id = student.id
    rig = Rig(container, replies, errors=errors, stock=True)
    if any(call["role"] == "核对员" for call in recording["calls"]):
        # 录的时候请过核对员：回放也照原样请，剧本才对得上号。
        rig.engine.runtime = replace(rig.engine.runtime, judge_answers=True)
    practice_id = await rig.engine.start(
        student_id=student_id,
        kp_id=recording["kp_id"],
        kp_ids=recording.get("kp_ids") or None,
    )

    # 最后一道题可能刚摆出来就结束了，没有作答，不用回放。
    worked = [recorded for recorded in recording["items"] if recorded["submissions"]]
    for recorded in worked:
        view = rig.engine.view(practice_id)
        item = view["item"]
        assert item is not None and item["status"] == "ready", "录下来的题没有摆出来"
        assert item["tier"] == recorded["tier"]
        # 学生做题的这段时间，后台在备下一档的题。录的时候也是等它备完才交卷的。
        await rig.engine.stock_wait(practice_id)
        for text in recorded["submissions"]:
            await rig.engine.submit(practice_id, text=text)
        view = rig.engine.view(practice_id)
        if recorded["tier"] >= 6 and recorded["solved"]:
            break  # 录的时候做到第 6 档做对就收了
        if held_for_a_look_back(view):
            # 独立做出了第 4 档以上的题，教练夸一句就想换题：题被留下了，请他回顾一句
            # （见 guards 的 reflect_hold）。录的时候还没有这一步，回放里的学生点“换一题”走。
            await rig.engine.next_question(practice_id)
        elif view["item"] is not None and view["item"]["id"] == item["id"]:
            await rig.engine.next_question(practice_id, direction="harder")

    await rig.engine.stock_wait(practice_id)
    await rig.engine.end(practice_id, reason="student")

    view = rig.engine.view(practice_id)
    recorded_calls = recording["calls"]
    assert [entry.role for entry in rig.log.entries] == [call["role"] for call in recorded_calls]
    # 模型说的话一模一样，关卡放行、改写和抢救的结论、动了哪几条规则，也应该一模一样。
    assert [entry.status for entry in rig.log.entries] == [
        call["status"] for call in recorded_calls
    ]
    assert [
        entry.changes and [change.rule for change in entry.changes] for entry in rig.log.entries
    ] == [call["rules"] for call in recorded_calls]
    assert view["session"]["summary"] == recording["expect"]["summary"]
