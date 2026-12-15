# 作者: Niles Yang，商用必究
"""会话引擎：出题、说话、提示、交作业、确认、收尾，一条条走一遍。模型按剧本来。"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import select

from app.db.models import (
    ArtifactKind,
    KnowledgePoint,
    KpGradeRequirement,
    MemoryItem,
    PracticeSession,
    Question,
    SessionItem,
    Student,
    StudentKpState,
)
from app.harness import guards, memory
from app.harness.guards import COACH_FALLBACK_REPLY, SETTER_GAVE_UP, TRY_AGAIN
from app.harness.invoke import FALLBACK, REWRITTEN, InMemoryDecisionLog, Runtime
from app.harness.sessions import PAUSED_NOTE, Engine, EngineError
from app.harness.store import add_artifact
from app.llm.scripted import ScriptedProvider
from app.llm.types import ChatResult, LLMError, Usage


def js(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False)


DRAFT = js(
    {
        "stem": "解方程 $3x+1=7$",
        "solution_steps": ["移项，得 $3x=6$", "两边同除以 3，得 $x=2$"],
        "final_answer": "$x=2$",
    }
)
VERIFY = js(
    {
        "verdict": "pass",
        "reasons": [],
        "solution_steps": ["移项，得 $3x=6$", "系数化为 1，得 $x=2$"],
        "final_answer": "x=2",
    }
)
VERIFY_OTHER = js({"verdict": "pass", "final_answer": "x=-2"})
HELLO = js({"reply": "今天我们练一元一次方程。先自己试试。", "next_action": "continue_problem"})
KEEP_GOING = js({"reply": "第 1 步再检查一下。", "next_action": "continue_problem"})
NUDGE = js({"reply": "先看看已知的条件。", "next_action": "continue_problem"})
HINT = js({"reply": "先把含 x 的项移到一边。", "next_action": "give_hint", "hint_level": 2})
LEAK = js({"reply": "很简单，$x=2$。", "next_action": "continue_problem"})
SUMMARY = js(
    {
        "what_practised": ["一元一次方程"],
        "errors": [{"kp_id": "M6-01", "error_type": "operation"}],
        "effective_explanations": ["用天平讲移项，他一下就懂了"],
        "student_mood": "越做越顺。",
        "next_suggestion": "下次练带分数的方程。",
        "memory_notes": [{"text": "移项时容易忘变号", "kp_id": "M6-01"}, {"text": "喜欢足球"}],
    }
)


def grading_json(
    *,
    final_correct=False,
    first=2,
    error_type="operation",
    steps=(
        ("3×4=12", True, ""),
        ("12+2=15", False, "加法算错了"),
        ("15", False, "受第 2 步影响"),
    ),
) -> str:
    return js(
        {
            "final_correct": final_correct,
            "first_error_step": first,
            "error_type": error_type,
            "steps": [
                {"index": number, "student_text": text, "is_correct": ok, "issue": issue}
                for number, (text, ok, issue) in enumerate(steps, 1)
            ],
            "comment": "",
        }
    )


CORRECT = grading_json(
    final_correct=True, first=None, error_type="other", steps=(("3×4=12", True, ""),)
)


async def no_wait(seconds: float) -> None:
    return None


class Rig:
    """一台装好的引擎，加上剧本模型和内存日志。后台备题默认关着，要用得说一声。"""

    def __init__(
        self,
        container,
        replies: list[str],
        errors: list | None = None,
        *,
        stock: bool = False,
        provider: ScriptedProvider | None = None,
        runtime: Runtime | None = None,
    ) -> None:
        self.provider = provider or ScriptedProvider(replies, errors=errors)
        self.log = InMemoryDecisionLog()
        self.container = container
        self.engine = Engine(
            runtime
            or Runtime(
                provider=self.provider,
                db=container.db.session_factory,
                log=self.log,
                data_dir=Path(container.settings.data_dir),
                sleep=no_wait,
                judge_answers=False,
            ),
            stock_next=stock,
        )

    @property
    def seen(self):
        return self.provider.seen

    def roles(self) -> list[str]:
        return [entry.role for entry in self.log.entries]

    def photo(self, student_id: int, kind: ArtifactKind) -> int:
        path = Path("uploads") / f"{uuid4().hex}.png"
        full = Path(self.container.settings.data_dir) / path
        full.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (32, 32), "white").save(full)
        with self.container.db.session() as db:
            return add_artifact(
                db, kind=kind, student_id=student_id, path=str(path), media_type="image/png"
            ).id


@pytest.fixture
def children(container):
    with container.db.session() as db:
        elder, younger = (
            Student(name="陈舟", nickname="小舟", grade=6),
            Student(name="陈溪", nickname="小溪", grade=6),
        )
        db.add_all(
            [
                elder,
                younger,
                KnowledgePoint(id="M6-01", grade=6, name="一元一次方程", position=1),
                KnowledgePoint(id="M6-02", grade=6, name="分数运算", position=2),
                KpGradeRequirement(kp_id="M6-01", grade=6, requirement="掌握", tier_cap=4),
            ]
        )
        db.commit()
        return elder.id, younger.id


def text_of(message) -> str:
    content = message["content"]
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content if part.get("type") == "text")


# ---------- 出题 ----------


async def test_a_session_starts_with_a_question_both_roles_agree_on(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "active" and view["session"]["mode"] == "coach"
    assert view["busy"] is False
    item = view["item"]
    assert item["status"] == "ready" and item["stem"] == "解方程 $3x+1=7$"
    assert item["kp_names"] == ["一元一次方程"] and item["tier"] == 3  # 从综合应用起步
    # 参考解答不给界面：学生没点"看解答"。
    assert item["solution_steps"] == [] and item["final_answer"] == ""
    assert [turn["speaker"] for turn in view["turns"]] == ["coach"]
    assert view["turns"][0]["text"] == "今天我们练一元一次方程。先自己试试。"
    # 出题员和验题员对上了，题进了题库，以后可以给别人用。
    with container.db.session() as db:
        assert len(db.scalars(select(Question)).all()) == 1
    assert rig.roles() == ["出题员", "验题员", "教练"]
    assert all(entry.status == "accepted" for entry in rig.log.entries)


async def test_a_question_from_the_bank_is_reused_without_calling_the_roles_again(
    container, children
):
    elder, younger = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO])
    await rig.engine.start(student_id=elder, kp_id="M6-01")
    assert len(rig.seen) == 3

    second = Rig(container, [KEEP_GOING])
    other = await second.engine.start(student_id=younger, kp_id="M6-01")
    assert len(second.seen) == 1 and second.roles() == ["教练"]
    assert second.engine.view(other)["item"]["stem"] == "解方程 $3x+1=7$"


async def test_the_same_student_never_gets_the_same_bank_question_twice_in_a_row(
    container, children
):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    # 教练说换一题：题库里那道他刚做过，所以要出一道新的。
    await rig.engine.next_question(practice_id)
    assert len(rig.seen) == 6 and rig.roles()[3:] == ["出题员", "验题员", "教练"]


async def test_a_question_the_verifier_disagrees_with_never_reaches_the_child(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY_OTHER, DRAFT, VERIFY_OTHER, DRAFT, VERIFY_OTHER])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    view = rig.engine.view(practice_id)
    assert view["item"] is None  # 没有验证过的题可以出
    assert rig.roles() == ["出题员", "验题员"] * 3
    assert any(SETTER_GAVE_UP in turn["text"] for turn in view["turns"])
    with container.db.session() as db:
        assert db.scalars(select(Question)).all() == []
        assert db.scalars(select(SessionItem)).one().status == "void"
    assert all(entry.status == REWRITTEN for entry in rig.log.entries)


# ---------- 说话、提示、解答 ----------


async def test_talking_to_the_coach_gets_a_reply_and_the_coach_sees_the_child(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, KEEP_GOING])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.say(practice_id, "这一步我不太确定")

    turns = rig.engine.view(practice_id)["turns"]
    assert [(t["speaker"], t["text"]) for t in turns[1:]] == [
        ("student", "这一步我不太确定"),
        ("coach", "第 1 步再检查一下。"),
    ]
    sent = rig.seen[-1]
    assert "你是教练，六年级（预备班）学生小舟的数学教练" in sent[0]["content"]
    context = text_of(sent[-1])
    assert "## 学习卡" in context and "还了解得不多" in context
    assert "## 参考解答（只给你看，不要泄露）" in context
    assert "这一步我不太确定" not in context
    # 打过招呼的话和学生刚说的那句都在对话历史里，最后是这一轮的局面。
    assert [(m["role"], m["content"]) for m in sent[1:-1]] == [
        ("assistant", "今天我们练一元一次方程。先自己试试。"),
        ("user", "这一步我不太确定"),
    ]


async def test_once_the_child_has_solved_it_the_coach_may_talk_about_the_answer(
    container,
    children,
):
    """学生自己已经做对了，教练可以夸到点子上、追问他是怎么想的。这不算泄答案。"""
    elder, _ = children
    praise = js({"reply": "漂亮，$x=2$ 算得干净。还有别的解法吗？", "next_action": "next_problem"})
    rig = Rig(container, [DRAFT, VERIFY, HELLO, CORRECT, praise, DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12")

    said = [turn for turn in rig.engine.view(practice_id)["turns"] if turn["speaker"] == "coach"]
    assert said[1]["text"] == "漂亮，$x=2$ 算得干净。还有别的解法吗？"
    assert rig.engine.view(practice_id)["item"]["position"] == 2  # 也照常换题
    assert rig.log.entries[4].status == "accepted"


async def test_a_coach_that_gives_the_answer_is_cut_off_and_it_is_logged(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, LEAK])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.say(practice_id, "答案是多少")

    reply = rig.engine.view(practice_id)["turns"][-1]
    assert reply["speaker"] == "coach" and reply["text"] in TRY_AGAIN
    assert "$x=2$" not in reply["text"]
    entry = rig.log.entries[-1]
    assert entry.status == REWRITTEN and entry.changes[0].rule == "answer_leak"
    assert json.loads(entry.proposal)["reply"] == "很简单，$x=2$。"


async def test_hints_unlock_one_level_at_a_time(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, HINT, HINT, HINT])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    await rig.engine.hint(practice_id, 2)  # 想直接要二级：只给一级
    item = rig.engine.view(practice_id)["item"]
    assert item["max_hint_level"] == 1 and item["viewed_solution"] is False
    assert "give_hint" in text_of(rig.seen[-1][-1])
    assert "学生点过的提示等级：1" in text_of(rig.seen[-1][-1])

    await rig.engine.hint(practice_id, 2)  # 再点才是二级
    assert rig.engine.view(practice_id)["item"]["max_hint_level"] == 2
    await rig.engine.hint(practice_id, 4)  # 跳到四级：只到三级
    assert rig.engine.view(practice_id)["item"]["max_hint_level"] == 3


async def test_the_fourth_hint_is_the_full_solution_and_comes_from_the_code(container, children):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, HINT, HINT, HINT, HINT])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    for level in (1, 2, 3, 4):
        await rig.engine.hint(practice_id, level)

    view = rig.engine.view(practice_id)
    assert view["item"]["viewed_solution"] is True
    solution = [turn for turn in view["turns"] if turn["kind"] == "solution"]
    assert len(solution) == 1 and "1. 移项，得 $3x=6$" in solution[0]["text"]
    assert "最终答案：$x=2$" in solution[0]["text"]
    assert view["item"]["solution_steps"][1] == "两边同除以 3，得 $x=2$"


async def test_viewing_the_solution_shows_it_and_tells_the_coach(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, js({"reply": "我们来看解答：$x=2$。", "next_action": "explain"})],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.view_solution(practice_id)

    view = rig.engine.view(practice_id)
    assert view["item"]["final_answer"] == "$x=2$"
    assert view["turns"][-1]["text"] == "我们来看解答：$x=2$。"  # 点了看解答，讲答案不算越线
    assert rig.log.entries[-1].status == "accepted"


async def test_actions_are_refused_with_a_message_while_something_is_running_or_missing(
    container, children
):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY_OTHER, DRAFT, VERIFY_OTHER])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    with pytest.raises(EngineError, match="没有题目"):
        await rig.engine.submit(practice_id, text="x=2")


# ---------- 交作业 ----------


async def test_typed_work_is_graded_and_the_child_is_told_which_step_to_look_at(
    container, children
):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, grading_json(), KEEP_GOING])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12\n12+2=15\n15")

    view = rig.engine.view(practice_id)
    item = view["item"]
    assert item["status"] == "graded" and item["attempts"] == 1
    assert item["grading"]["final_correct"] is False
    assert item["grading"]["error_name"] == "运算失误"
    # 中间那一步的批语给学生看；最后一步的批语里可能有答案，先不给。
    assert item["grading"]["steps"][1]["issue"] == "加法算错了"
    assert item["grading"]["steps"][2]["issue"] == "这一步还没到答案，再算一算。"
    grading_turn = [t for t in view["turns"] if t["kind"] == "grading"][0]
    assert grading_turn["text"] == "没有全对，第 2 步先出了点问题（运算失误）。再试试。"
    assert "grading" not in (grading_turn["meta"] or {})
    # 教练看得到全部批改，包括最后一步，但它不能说出去。
    context = text_of(rig.seen[-1][-1])
    assert "受第 2 步影响" in context and "next_problem" not in context.split("## 默认下一步")[1]
    assert rig.roles() == ["出题员", "验题员", "教练", "批改员", "教练"]


async def test_correct_work_moves_the_session_on_to_the_next_question(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            js({"reply": "漂亮，再来一题。", "next_action": "next_problem"}),
            DRAFT,
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12")

    view = rig.engine.view(practice_id)
    assert view["item"]["position"] == 2 and view["item"]["status"] == "ready"
    assert [t["kind"] for t in view["turns"]].count("grading") == 1
    with container.db.session() as db:
        items = db.scalars(select(SessionItem).order_by(SessionItem.position)).all()
        assert [item.status for item in items] == ["graded", "ready"]
        assert items[0].solved is True


async def test_a_photo_with_unclear_handwriting_goes_to_a_confirmation_card(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            js({"lines": ["3×4=1[看不清]"], "unclear": ["第二个乘数"]}),
            grading_json(),
            grading_json(
                final_correct=True, first=None, error_type="other", steps=(("3×4=12", True, ""),)
            ),
            KEEP_GOING,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    photo = rig.photo(elder, ArtifactKind.WORK_PHOTO)
    await rig.engine.submit(practice_id, artifact_id=photo)

    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "waiting" and view["session"]["waiting_for"] == "work_read"
    assert view["item"]["status"] == "grading"
    assert view["confirmation"]["kind"] == "work_read"
    assert view["confirmation"]["payload"]["lines"] == ["3×4=1[看不清]"]
    assert len(rig.seen) == 5  # 停在确认卡上，没有继续往下调模型
    with pytest.raises(EngineError, match="确认卡"):
        await rig.engine.say(practice_id, "我做完了")

    await rig.engine.confirm(
        practice_id, view["confirmation"]["id"], status="accepted", lines=["3×4=12"]
    )
    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "active" and view["confirmation"] is None
    assert view["item"]["grading"]["final_correct"] is True
    assert rig.roles()[3:] == ["录入员", "批改员", "批改员", "教练"]


async def test_two_readings_that_disagree_are_shown_to_the_child_before_grading_counts(
    container, children
):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            js({"lines": ["3×4=12", "12+2=18", "18"], "unclear": []}),
            grading_json(),
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, artifact_id=rig.photo(elder, ArtifactKind.WORK_PHOTO))

    assert rig.engine.view(practice_id)["confirmation"]["payload"]["reason"] == "disagree"


async def test_agreeing_readings_of_correct_work_do_not_bother_the_child(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, js({"lines": ["3×4=12"], "unclear": []}), CORRECT, KEEP_GOING],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, artifact_id=rig.photo(elder, ArtifactKind.WORK_PHOTO))

    view = rig.engine.view(practice_id)
    assert view["confirmation"] is None and view["item"]["grading"]["final_correct"] is True
    assert rig.roles()[3:] == ["录入员", "批改员", "教练"]  # 没有重批


async def test_a_child_can_say_you_misread_and_have_it_graded_again(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            # 两次读的一致，批改说有错：不用确认，直接采用。
            js({"lines": ["3×4=12", "12+2=15", "15"], "unclear": []}),
            grading_json(),
            KEEP_GOING,
            grading_json(
                final_correct=True, first=None, error_type="other", steps=(("3×4=12", True, ""),)
            ),
            KEEP_GOING,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, artifact_id=rig.photo(elder, ArtifactKind.WORK_PHOTO))
    assert rig.engine.view(practice_id)["confirmation"] is None
    assert rig.engine.view(practice_id)["item"]["grading"]["final_correct"] is False

    await rig.engine.reopen_reading(practice_id)
    again = rig.engine.view(practice_id)["confirmation"]
    assert again["payload"]["reason"] == "reopen"
    await rig.engine.confirm(practice_id, again["id"], status="accepted", lines=["3×4=12"])

    view = rig.engine.view(practice_id)
    assert view["item"]["grading"]["final_correct"] is True
    assert view["item"]["attempts"] == 1  # 重看不算再交一次
    assert view["turns"][-2]["text"] == "重新看了一遍：做对了！"


# ---------- 教练掉线、时间到 ----------


async def test_a_coach_that_only_says_something_in_plain_words_is_still_used(container, children):
    """学生做对之后，教练常常只顾着夸人，忘了写成 JSON。话是好话，照用；下一步本来就该由代码定。"""
    elder, _ = children
    praise = "一次就做对了，眼力不错。你是怎么一眼看出要用平方差的？"
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, CORRECT, praise, "", "", DRAFT, VERIFY, HELLO],
        stock=False,
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12")

    turns = rig.engine.view(practice_id)["turns"]
    said = [turn for turn in turns if turn["speaker"] == "coach"]
    assert said[1]["text"] == praise and said[1]["meta"]["fallback"] is False
    assert rig.engine.view(practice_id)["item"]["position"] == 2  # 默认是做对了就换难一档的题
    entry = rig.log.entries[4]
    assert entry.status == REWRITTEN and [change.rule for change in entry.changes] == ["salvaged"]
    assert entry.error == ""


async def test_a_reply_that_is_broken_json_is_not_salvaged(container, children):
    elder, _ = children
    broken = '{"reply": "好'
    rig = Rig(container, [DRAFT, VERIFY, HELLO, broken, broken, broken])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.say(practice_id, "我做出来了")

    turns = rig.engine.view(practice_id)["turns"]
    assert turns[-1]["text"] == COACH_FALLBACK_REPLY and turns[-1]["meta"]["fallback"] is True
    assert rig.log.entries[-1].status == FALLBACK


async def test_a_coach_that_stops_answering_pauses_the_session_and_can_resume(container, children):
    elder, _ = children
    down = LLMError("接口不通")
    rig = Rig(container, [DRAFT, VERIFY, HELLO, KEEP_GOING], errors=[None, None, None, down, down])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.say(practice_id, "在吗")
    assert rig.engine.view(practice_id)["session"]["status"] == "active"  # 第一次先用固定的话顶上
    assert rig.engine.view(practice_id)["turns"][-1]["text"] == COACH_FALLBACK_REPLY
    assert rig.log.entries[-1].status == FALLBACK

    await rig.engine.say(practice_id, "在吗")
    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "paused" and view["turns"][-1]["text"] == PAUSED_NOTE
    with pytest.raises(EngineError, match="暂停"):
        await rig.engine.say(practice_id, "在吗")

    rig.provider.replies.append(NUDGE)
    await rig.engine.resume(practice_id)
    assert rig.engine.view(practice_id)["session"]["status"] == "active"


async def test_a_practice_is_not_ended_by_the_clock(container, children):
    """不设时长上限：练多久都不自己收尾，等孩子点结束。中间走开的两个钟头不算练过。"""
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    rig.engine.touch(practice_id)
    with container.db.session() as db:
        practice = db.get(PracticeSession, practice_id)
        practice.active_since = practice.active_since - timedelta(hours=2)
        db.commit()
    rig.engine.touch(practice_id)

    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "active"
    assert "limit_seconds" not in view["session"]
    assert view["session"]["elapsed_seconds"] < 5

    await rig.engine.end(practice_id)
    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "student"


# ---------- 收尾 ----------


async def test_ending_a_session_writes_the_summary_into_memory_and_settles_the_student(
    container, children
):
    elder, _ = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO, grading_json(), KEEP_GOING, SUMMARY])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12\n12+2=15\n15")
    await rig.engine.end(practice_id)

    view = rig.engine.view(practice_id)
    session = view["session"]
    assert session["status"] == "ended" and session["end_reason"] == "student"
    assert session["summary"]["what_practised"] == ["一元一次方程"]
    assert session["summary"]["stats"] == {"items": 1, "solved": 0, "top_tier": 0}
    assert session["summary"]["moves"] == []
    with container.db.session() as db:
        notes = {item.text: item for item in db.scalars(select(MemoryItem)).all()}
        # 交错了就走了：教练没讲过，他也没再开口。小结里写的讲法不记。
        assert set(notes) == {"移项时容易忘变号", "喜欢足球"}
        assert notes["移项时容易忘变号"].kp_ids == ["M6-01"] and notes["喜欢足球"].kp_ids == []
        state = db.scalars(select(StudentKpState)).one()
        assert (state.attempts, state.correct, state.tier) == (1, 0, 3)
    # 记忆管理员看到的数字是系统算的。
    transcript = text_of(rig.seen[-1][-1])
    assert "一共 1 题，做对 0 题" in transcript and "由系统记录" in transcript
    rig.engine.feedback(practice_id, rating=4, note="挺好的")
    assert rig.engine.view(practice_id)["session"]["feedback_rating"] == 4


async def test_a_session_that_ends_while_the_model_is_down_still_settles(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, CORRECT, js({"reply": "好", "next_action": "end_session"})],
        errors=[
            None,
            None,
            None,
            None,
            None,
            LLMError("接口不通"),
            LLMError("接口不通"),
            LLMError("接口不通"),
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12")

    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "coach"
    assert view["session"]["summary"]["what_practised"] == ["一元一次方程"]  # 兜底小结
    assert view["session"]["summary"]["next_suggestion"] == "这次的小结没能写成。"
    assert rig.log.entries[-1].status == FALLBACK


NEXT = js({"reply": "漂亮，再来一题。", "next_action": "next_problem"})
FINISH = js({"reply": "好，今天就到这里。", "next_action": "end_session"})


async def test_two_good_sessions_in_a_row_move_the_tier_up_one(container, children):
    elder, _ = children
    sessions = [
        # 教练说换一题后，下一题照常要出题、验题，再打招呼。
        (
            [DRAFT, VERIFY, HELLO, CORRECT, NEXT, DRAFT, VERIFY, HELLO, CORRECT, FINISH, SUMMARY],
            False,
        ),
        # 第二次从第 4 档起步：较难的题独立做对了，教练想换题被留住，孩子回顾一句才换
        # （见 test_a_clean_win_on_a_hard_item_is_held_for_a_look_back）。
        (
            [
                DRAFT,
                VERIFY,
                HELLO,
                CORRECT,
                NEXT,
                NEXT,
                DRAFT,
                VERIFY,
                HELLO,
                CORRECT,
                FINISH,
                SUMMARY,
            ],
            True,
        ),
    ]
    for script, look_back in sessions:
        rig = Rig(container, script)
        practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
        await rig.engine.submit(practice_id, text="3×4=12")
        if look_back:
            await rig.engine.say(practice_id, "看到 3×4 就先算乘法")
        await rig.engine.submit(practice_id, text="3×4=12")
        # 第二题做对后教练说今天就到这里：会话自己收尾。
        assert rig.engine.view(practice_id)["session"]["status"] == "ended"
        assert rig.engine.view(practice_id)["session"]["end_reason"] == "coach"
    with container.db.session() as db:
        states = db.scalars(select(StudentKpState)).all()
        assert len(states) == 1 and states[0].attempts == 4
        assert states[0].tier == 4  # 两次会话各升一档，停在年级要求的第 4 档


# ---------- 拍自己的题 ----------


async def test_a_photographed_question_is_read_tagged_confirmed_and_solved(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            js({"stem": "解方程 $2x=3$", "has_figure": False, "figure_note": "", "unclear": []}),
            js(
                {
                    "kp_ids": ["M6-01"],
                    "difficulty_tier": 2,
                    "question_type": "解答题",
                    "confidence": 0.9,
                }
            ),
            VERIFY,
            HELLO,
        ],
    )
    photo = rig.photo(elder, ArtifactKind.QUESTION_PHOTO)
    practice_id = await rig.engine.start(student_id=elder, artifact_id=photo)

    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "waiting" and view["session"]["mode"] == "photo"
    assert view["confirmation"]["kind"] == "question_read"
    assert view["confirmation"]["payload"]["stem"] == "解方程 $2x=3$"
    assert rig.roles() == ["录入员", "标注员"]

    await rig.engine.confirm(practice_id, view["confirmation"]["id"], status="accepted")
    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "active"
    assert view["item"]["status"] == "ready" and view["item"]["kp_names"] == ["一元一次方程"]
    assert rig.roles()[2:] == ["验题员", "教练"]
    # 自己拍的题不进公共题库。
    with container.db.session() as db:
        assert db.scalars(select(Question)).all() == []


async def test_a_question_the_child_says_was_misread_can_be_typed_out(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            js(
                {
                    "stem": "",
                    "has_figure": False,
                    "figure_note": "",
                    "unclear": ["模型没能读出这张图"],
                }
            ),
            js({"kp_ids": [], "difficulty_tier": 2, "question_type": "解答题", "confidence": 0}),
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await rig.engine.start(
        student_id=elder, artifact_id=rig.photo(elder, ArtifactKind.QUESTION_PHOTO)
    )
    card = rig.engine.view(practice_id)["confirmation"]
    assert card["payload"]["stem"] == ""

    await rig.engine.confirm(practice_id, card["id"], status="accepted", stem="解方程 $2x=3$")
    assert rig.engine.view(practice_id)["item"]["stem"] == "解方程 $2x=3$"


async def test_a_question_the_child_has_not_touched_cannot_be_skipped_by_the_coach(
    container, children
):
    elder, _ = children
    # 教练一开口就要换题：刚出的题不能被跳过。
    rig = Rig(
        container,
        [DRAFT, VERIFY, js({"reply": "我们换一题。", "next_action": "next_problem"})],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    view = rig.engine.view(practice_id)
    assert len(rig.seen) == 3  # 没有去出第二道题
    assert view["item"]["position"] == 1 and view["item"]["stem"] == "解方程 $3x+1=7$"
    assert view["turns"][-1]["text"] == guards.STAY
    entry = rig.log.entries[-1]
    assert entry.status == REWRITTEN
    assert [change.rule for change in entry.changes] == ["skip_unattempted"]


async def test_a_new_session_does_not_get_the_same_questions_as_last_time(container, children):
    elder, _ = children
    first = Rig(container, [DRAFT, VERIFY, HELLO, SUMMARY])
    await first.engine.start(student_id=elder, kp_id="M6-01")
    first_practice = first.engine.history(elder)[0]["id"]
    await first.engine.end(first_practice)

    second = Rig(container, [DRAFT, VERIFY, HELLO])
    await second.engine.start(student_id=elder, kp_id="M6-01")
    # 上次做过的题原样告诉了出题员，让它换一道。
    assert "解方程 $3x+1=7$" in text_of(second.seen[0][-1])


# ---------- 两个孩子 ----------


async def test_one_childs_session_never_shows_the_coach_the_other_child(container, children):
    elder, younger = children
    with container.db.session() as db:
        memory.add(
            db, student_id=younger, kind="preference", text="小溪喜欢恐龙，例子用恐龙他更爱听"
        )
    # 题库里已经有老大验证过的题，老二直接拿来用，所以只多了教练打招呼那一次调用。
    rig = Rig(container, [DRAFT, VERIFY, HELLO, HELLO, KEEP_GOING])
    elder_session = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.start(student_id=younger, kp_id="M6-01")
    await rig.engine.say(elder_session, "你好")
    elder_context = text_of(rig.seen[2][-1]) + text_of(rig.seen[-1][-1])
    younger_context = text_of(rig.seen[3][-1])
    assert "恐龙" not in elder_context and "恐龙" in younger_context
    assert {entry.student_id for entry in rig.log.entries[:3]} == {elder}
    assert {entry.student_id for entry in rig.log.entries[3:4]} == {younger}


async def test_a_photo_of_one_child_cannot_be_used_by_the_other(container, children):
    elder, younger = children
    rig = Rig(container, [DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    with pytest.raises(EngineError, match="不是这个学生"):
        await rig.engine.submit(
            practice_id, artifact_id=rig.photo(younger, ArtifactKind.WORK_PHOTO)
        )


# ---------- 出错的时候 ----------


class BrokenProvider(ScriptedProvider):
    """一调用就抛出一个跟模型无关的错，模拟代码本身出了问题。"""

    async def chat(self, messages, **kwargs):
        if len(self.seen) >= 3:
            raise RuntimeError("测试用的意外错误")
        return await super().chat(messages, **kwargs)


async def test_an_unexpected_crash_never_leaves_the_child_stuck(container, children):
    elder, _ = children
    provider = BrokenProvider([DRAFT, VERIFY, HELLO, CORRECT])
    rig = Rig(container, [])
    rig.engine.runtime = Runtime(
        provider=provider,
        db=rig.container.db.session_factory,
        log=rig.log,
        data_dir=Path(rig.container.settings.data_dir),
        sleep=no_wait,
        judge_answers=False,
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12")

    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "active" and view["busy"] is False
    assert view["item"]["status"] == "ready" and view["item"]["attempts"] == 1
    assert "不是你的错" in view["turns"][-1]["text"]
    assert (
        view["runs"][-1]["status"] == "failed" and "测试用的意外错误" in view["runs"][-1]["error"]
    )


async def test_when_the_reader_is_down_the_child_is_asked_to_type_their_work(container, children):
    elder, _ = children
    # 录入员这一次调用失败（第三条回复用不上）；后面批改员、教练、重批、教练照常。
    rig = Rig(
        container,
        [DRAFT, VERIFY, HELLO, "{}", CORRECT, KEEP_GOING, CORRECT, KEEP_GOING],
        errors=[None, None, None, LLMError("接口不通")],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, artifact_id=rig.photo(elder, ArtifactKind.WORK_PHOTO))

    card = rig.engine.view(practice_id)["confirmation"]
    # 录入员没读出来，批改员读出来了：拿批改员的读法请学生确认，不直接算数。
    assert card["payload"]["lines"] == ["3×4=12"] and card["payload"]["reason"] == "unclear"
    with pytest.raises(EngineError, match="不能是空的"):
        await rig.engine.confirm(practice_id, card["id"], status="accepted", lines=["", " "])
    await rig.engine.confirm(practice_id, card["id"], status="accepted", lines=["3×4=12"])
    assert rig.engine.view(practice_id)["item"]["grading"]["final_correct"] is True
    assert rig.log.entries[3].status == FALLBACK


async def test_a_child_practising_own_questions_can_photograph_the_next_one(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            js({"stem": "解方程 $2x=3$", "has_figure": False, "figure_note": "", "unclear": []}),
            js(
                {
                    "kp_ids": ["M6-01"],
                    "difficulty_tier": 2,
                    "question_type": "解答题",
                    "confidence": 0.9,
                }
            ),
            VERIFY,
            HELLO,
            grading_json(),
            KEEP_GOING,
            js({"stem": "解方程 $5x=1$", "has_figure": False, "figure_note": "", "unclear": []}),
            js(
                {
                    "kp_ids": ["M6-01"],
                    "difficulty_tier": 2,
                    "question_type": "解答题",
                    "confidence": 0.9,
                }
            ),
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await rig.engine.start(
        student_id=elder, artifact_id=rig.photo(elder, ArtifactKind.QUESTION_PHOTO)
    )
    await rig.engine.confirm(
        practice_id, rig.engine.view(practice_id)["confirmation"]["id"], status="accepted"
    )
    await rig.engine.submit(practice_id, text="x=3/2")
    await rig.engine.next_question(practice_id)  # 拍照模式：换题就是再拍一张
    assert "拍下一道题吧" in rig.engine.view(practice_id)["turns"][-1]["text"]
    await rig.engine.add_own_question(practice_id, rig.photo(elder, ArtifactKind.QUESTION_PHOTO))

    assert rig.engine.view(practice_id)["confirmation"]["payload"]["stem"] == "解方程 $5x=1$"
    await rig.engine.confirm(
        practice_id, rig.engine.view(practice_id)["confirmation"]["id"], status="accepted"
    )
    view = rig.engine.view(practice_id)
    assert view["item"]["position"] == 2 and view["item"]["stem"] == "解方程 $5x=1$"


# ---------- 面向学有余力的学生 ----------


TOO_EASY = js(
    {
        "verdict": "pass",
        "final_answer": "x=2",
        "difficulty_match": "too_easy",
        "difficulty_note": "一步就能做完，最多算直接应用",
    }
)
HARD_DRAFT = js(
    {
        "stem": "已知 $a+b=5$，$ab=3$，求 $a^3+b^3$ 的值。",
        "solution_steps": ["$a^3+b^3=(a+b)^3-3ab(a+b)$", "代入得 $125-45=80$"],
        "final_answer": "80",
        "key_idea": "用立方和公式，把 $a+b$ 和 $ab$ 当成整体代入",
    }
)
HARD_VERIFY = js(
    {
        "verdict": "pass",
        "solution_steps": ["$a^3+b^3=(a+b)(a^2-ab+b^2)=(a+b)((a+b)^2-3ab)$"],
        "final_answer": "80",
        "key_idea": "立方和公式加整体代入",
        "difficulty_match": "ok",
    }
)
NEXT_SAME = js({"reply": "好，再来一题。", "next_action": "next_problem"})
MULTI_PART_DRAFT = js(
    {
        "stem": "已知 $x^2+ax+b$。\n（1）求 $a$；（2）求 $b$。",
        "solution_steps": ["略"],
        "final_answer": "(1) $a=1$；(2) $b=2$",
    }
)


async def test_a_draft_that_says_see_the_figure_is_sent_back(container, children):
    """题目让学生“如图”找条件，出题员又没要配图（天平画不出来）：打回去，让它把图里的条件写进文字。"""
    elder, _ = children
    with_figure = js(
        {
            "stem": "如图，天平左盘放着 3 个重 $x$ 克的砝码和 1 个 1 克砝码，"
            "右盘放着 1 个 7 克砝码。求 $x$。",
            "solution_steps": ["移项，得 $3x=6$", "两边同除以 3，得 $x=2$"],
            "final_answer": "$x=2$",
        }
    )
    rig = Rig(container, [with_figure, VERIFY, DRAFT, VERIFY, HELLO])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    assert rig.engine.view(practice_id)["item"]["stem"] == "解方程 $3x+1=7$"
    said = text_of(rig.seen[2][-1])
    assert "## 上一道题的问题\n验题员打回了上一道题：题目写着“如图”，可这道题没有配上图" in said


async def test_a_question_that_is_easier_than_it_claims_is_sent_back_with_the_reason(
    container, children
):
    elder, _ = children
    rig = Rig(container, [DRAFT, TOO_EASY, DRAFT, TOO_EASY, HARD_DRAFT, HARD_VERIFY])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")

    item = rig.engine.view(practice_id)["item"]
    assert item["stem"].startswith("已知 $a+b=5$")  # 前两道被打回，第三道才出给学生
    assert rig.roles() == ["出题员", "验题员"] * 3 + ["教练"]
    # 验题员知道想要的是第几档；出题员重出时看到了被打回的原因。
    assert "## 这道题想要的难度\n3：综合应用" in text_of(rig.seen[1][-1])
    assert "## 注意" not in text_of(rig.seen[1][-1])  # 不分小问的题，不用嘱咐按小问写
    assert "## 上一道题的问题\n验题员打回了上一道题：这道题比想要的难度简单" in text_of(
        rig.seen[4][-1]
    )
    rejected = [entry for entry in rig.log.entries if entry.role == "出题员"]
    assert [entry.status for entry in rejected] == ["rewritten", "rewritten", "accepted"]
    with container.db.session() as db:
        assert len(db.scalars(select(Question)).all()) == 1  # 太简单的没进题库


async def test_the_verifier_is_told_to_answer_every_part_of_a_multi_part_question(
    container, children
):
    """压轴题分几个小问。验题员只写最后一问的答案，好题就会被当成"答案不一致"作废。"""
    elder, _ = children
    rig = Rig(
        container,
        [MULTI_PART_DRAFT, js({"verdict": "pass", "final_answer": "(1) $a=1$，(2) b=2"}), HELLO],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    sent = text_of(rig.seen[1][-1])
    assert "这道题分 (1)、(2) 几个小问" in sent
    assert "只写最后一问的答案算没写完" in sent
    # 两个人写法不同，逐问都对上了，题照常出给学生。
    assert rig.engine.view(practice_id)["item"]["stem"].startswith("已知 $x^2+ax+b$")


async def test_a_clean_win_moves_the_next_question_up_one_step(container, children):
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT_SAME,
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT_SAME,
            DRAFT,
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    assert rig.engine.view(practice_id)["item"]["tier"] == 3

    await rig.engine.submit(practice_id, text="3×4=12")
    assert rig.engine.view(practice_id)["item"]["tier"] == 4  # 独立做对，下一题上一档
    assert "系统会把下一题调难一档" in text_of(rig.seen[4][-1])

    await rig.engine.submit(practice_id, text="3×4=12")
    # 这个知识点在六年级最高练到第 4 档（测试数据里写的），到顶就留在那里。
    assert rig.engine.view(practice_id)["item"]["tier"] == 4


async def test_a_win_with_hints_stays_at_the_same_step_and_a_loss_can_go_down(container, children):
    elder, _ = children
    DOWN = js(
        {"reply": "我们换一道稳一点的。", "next_action": "change_difficulty", "target": "easier"}
    )
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            HINT,  # 开场，点一级提示
            CORRECT,
            NEXT_SAME,  # 靠提示做对：同一档再练
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            DOWN,  # 第二题独立做对，但教练判断该调低一档
            DRAFT,
            VERIFY,
            HELLO,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.hint(practice_id, 1)
    await rig.engine.submit(practice_id, text="3×4=12")
    assert rig.engine.view(practice_id)["item"]["tier"] == 3  # 靠提示做对的，同一档再练

    await rig.engine.submit(practice_id, text="3×4=12")
    assert rig.engine.view(practice_id)["item"]["tier"] == 2  # 教练调低一档


async def test_a_strong_student_reaches_the_top_of_the_topic_in_two_sessions(container, children):
    elder, _ = children
    with container.db.session() as db:
        db.get(KpGradeRequirement, ("M6-01", 6)).tier_cap = 6  # 这个知识点开到拔高拓展
        db.commit()
    FINISH = js({"reply": "好，今天就到这里。", "next_action": "end_session"})

    # 第一次会话：三题全部独立做对，一题一个台阶，第 3、4、5 档。
    # 第 4 档以上独立做对了，教练想换题会被留住：孩子回顾一句（看到什么想到这么做），才换下一题。
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT_SAME,
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT_SAME,
            NEXT_SAME,
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            FINISH,
            SUMMARY,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.submit(practice_id, text="3×4=12")
    await rig.engine.submit(practice_id, text="3×4=12")
    assert rig.engine.view(practice_id)["item"]["tier"] == 4
    await rig.engine.say(practice_id, "看到 3x 和 1 就想先移项")
    assert rig.engine.view(practice_id)["item"]["tier"] == 5
    await rig.engine.submit(practice_id, text="3×4=12")
    view = rig.engine.view(practice_id)
    assert view["session"]["status"] == "ended"
    assert view["session"]["summary"]["stats"]["top_tier"] == 5
    assert view["session"]["summary"]["moves"] == [
        {
            "kp_id": "M6-01",
            "from": 3,
            "to": 5,
            "reason": "这次 3 题里 3 题独立做对，最难做到第 5 档：从第 3 档升到第 5 档",
        }
    ]  # 一次最多升两档

    # 第二次会话：从第 5 档起步，做到拔高拓展。
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            NEXT_SAME,
            NEXT_SAME,
            DRAFT,
            VERIFY,
            HELLO,
            CORRECT,
            FINISH,
            SUMMARY,
        ],
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    assert rig.engine.view(practice_id)["item"]["tier"] == 5
    await rig.engine.submit(practice_id, text="3×4=12")
    await rig.engine.say(practice_id, "和上一题一样，先移项")
    assert rig.engine.view(practice_id)["item"]["tier"] == 6
    await rig.engine.submit(practice_id, text="3×4=12")
    with container.db.session() as db:
        state = db.scalars(select(StudentKpState)).one()
    assert (state.attempts, state.tier) == (5, 6)


async def test_the_coach_is_told_the_key_idea_and_how_hard_the_question_is(container, children):
    elder, _ = children
    with container.db.session() as db:
        required = db.get(KpGradeRequirement, ("M6-01", 6))
        required.tier_cap = 6
        db.commit()
    rig = Rig(container, [HARD_DRAFT, HARD_VERIFY, HELLO, KEEP_GOING])
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await rig.engine.say(practice_id, "我没思路")

    context = text_of(rig.seen[-1][-1])
    assert "关键思路：用立方和公式，把 $a+b$ 和 $ab$ 当成整体代入" in context
    assert "第 3 档 综合应用" in context and "这个知识点在这个年级最高练到第 6 档" in context
    # 学生看解答时也先看到关键思路。
    await rig.engine.view_solution(practice_id)
    solution = [t for t in rig.engine.view(practice_id)["turns"] if t["kind"] == "solution"][0]
    assert solution["text"].startswith("关键思路：用立方和公式")


# ---------- 后台备题 ----------


class Gated(ScriptedProvider):
    """第 gate 次调用要等到放行才回话，用来演一个还没备完题的后台。"""

    def __init__(self, replies: list[str], *, gate: int) -> None:
        super().__init__(replies)
        self.gate = gate
        self.calls = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def chat(self, messages, **options) -> ChatResult:
        call, self.calls = self.calls, self.calls + 1
        if call == self.gate:
            self.entered.set()
            await self.release.wait()
        reply = self.replies[min(call, len(self.replies) - 1)]
        self.seen.append(messages)
        return ChatResult(
            content=reply, usage=Usage(input_tokens=10, output_tokens=5), model="gated"
        )


async def until(condition) -> None:
    """等到条件成立，最多等两秒。"""
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.01)


async def test_the_harder_question_is_made_while_the_child_works_on_the_current_one(
    container, children
):
    """高档位的题要等上一两分钟。学生做题的时候后台先备好，做对了升档，下一题是现成的。"""
    elder, _ = children
    rig = Rig(
        container,
        [
            DRAFT,
            VERIFY,
            HELLO,  # 第一道题当场出
            HARD_DRAFT,
            HARD_VERIFY,  # 学生做题的时候，后台备第 4 档的题
            CORRECT,
            NEXT_SAME,
            HELLO,  # 做对了，升到第 4 档：题是现成的，直接打招呼
            DRAFT,
            VERIFY,  # 备好的题用掉了，后台接着备下一道
        ],
        stock=True,
    )
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    assert rig.roles() == ["出题员", "验题员", "教练"]
    view = rig.engine.view(practice_id)
    assert view["item"]["status"] == "ready"
    assert view["busy"] is False  # 后台备题不算"在忙"，学生照常可以交卷

    await rig.engine.stock_wait(practice_id)
    assert rig.roles() == ["出题员", "验题员", "教练", "出题员", "验题员"]
    with container.db.session() as db:
        bank = db.scalars(select(Question).order_by(Question.id)).all()
    assert [(question.difficulty_tier, question.times_used) for question in bank] == [
        (3, 0),
        (4, 0),  # 当场出的那道不记次数，备好的那道还没用
    ]

    await rig.engine.submit(practice_id, text="3×4=12")
    view = rig.engine.view(practice_id)
    assert view["item"]["tier"] == 4
    assert view["item"]["stem"].startswith("已知 $a+b=5$")
    # 批改、教练回话、打招呼，中间没有再叫出题员和验题员：换题不用等。
    assert rig.roles()[:8] == [
        "出题员",
        "验题员",
        "教练",
        "出题员",
        "验题员",
        "批改员",
        "教练",
        "教练",
    ]
    await rig.engine.stock_wait(practice_id)
    assert rig.roles()[-2:] == ["出题员", "验题员"]
    with container.db.session() as db:
        bank = db.scalars(select(Question).order_by(Question.id)).all()
    assert [(question.difficulty_tier, question.times_used) for question in bank] == [
        (3, 0),
        (4, 1),  # 备好的那道用上了
        (4, 0),
    ]


async def test_nothing_is_made_in_the_background_while_the_bank_has_an_unused_question(
    container, children
):
    elder, younger = children
    other = Rig(container, [DRAFT, VERIFY, HELLO, HARD_DRAFT, HARD_VERIFY, HELLO])
    first = await other.engine.start(student_id=younger, kp_id="M6-01")
    await other.engine.next_question(first, direction="harder")  # 弟弟先练到了第 4 档

    rig = Rig(container, [HELLO], stock=True)
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    assert rig.roles() == ["教练"]  # 哥哥直接用题库里现成的题
    await asyncio.sleep(0)
    await rig.engine.stock_wait(practice_id)
    assert rig.roles() == ["教练"]  # 第 4 档也有一道他没见过的，不用备


async def test_the_next_question_waits_for_a_stock_that_is_under_way(container, children):
    elder, _ = children
    # 后台备题的出题员被卡在第 4 次调用上，中间几次是批改和教练；放行之后才轮到验题员。
    gate = Gated([DRAFT, VERIFY, HELLO, HARD_DRAFT, CORRECT, NEXT_SAME, HARD_VERIFY, HELLO], gate=3)
    rig = Rig(container, [], provider=gate, stock=True)
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await gate.entered.wait()  # 后台正在备第 4 档的题

    submitting = asyncio.create_task(rig.engine.submit(practice_id, text="3×4=12"))
    await until(lambda: gate.calls >= 6)  # 批改和教练回话都要来了
    await asyncio.sleep(0.05)
    assert gate.calls == 6  # 在等备题，没有另起一遍
    gate.release.set()
    await submitting
    view = rig.engine.view(practice_id)
    assert view["item"]["tier"] == 4
    assert view["item"]["stem"].startswith("已知 $a+b=5$")
    # 备题的那两行等它备完才记上；最后一行是打招呼。中间没有再叫出题员和验题员。
    assert rig.roles()[:8] == [
        "出题员",
        "验题员",
        "教练",
        "批改员",
        "教练",
        "出题员",
        "验题员",
        "教练",
    ]


async def test_background_work_stops_when_the_app_closes(container, children):
    elder, _ = children
    gate = Gated([DRAFT, VERIFY, HELLO, HARD_DRAFT, HARD_VERIFY], gate=3)
    rig = Rig(container, [], provider=gate, stock=True)
    await rig.engine.start(student_id=elder, kp_id="M6-01")
    await gate.entered.wait()  # 后台正在备题

    await rig.engine.close()
    assert gate.calls == 4  # 验题员没有被叫醒
    assert not rig.engine._tasks  # 后台任务都收干净了


async def test_a_stock_for_another_tier_is_not_waited_for(container, children):
    elder, _ = children
    other = js(
        {
            "stem": "解方程 $2x-3=7$",
            "solution_steps": ["移项，得 $2x=10$", "两边同除以 2，得 $x=5$"],
            "final_answer": "$x=5$",
        }
    )
    gate = Gated(
        [
            DRAFT,
            VERIFY,
            HELLO,
            HARD_DRAFT,  # 后台备第 4 档的题，卡着不放行
            other,  # 当场出的第 3 档
            js({"verdict": "pass", "final_answer": "x=5"}),
            HELLO,
            HARD_VERIFY,  # 放行之后，后台的验题员才来
        ],
        gate=3,
    )
    rig = Rig(container, [], provider=gate, stock=True)
    practice_id = await rig.engine.start(student_id=elder, kp_id="M6-01")
    await gate.entered.wait()

    # 学生没做就换一题：还是第 3 档。后台备的是第 4 档，等不上，当场出。
    await rig.engine.next_question(practice_id)
    view = rig.engine.view(practice_id)
    assert view["item"]["tier"] == 3 and view["item"]["stem"] == "解方程 $2x-3=7$"
    assert rig.roles() == ["出题员", "验题员", "教练", "出题员", "验题员", "教练"]

    gate.release.set()
    await rig.engine.stock_wait(practice_id)
    assert rig.roles()[-2:] == ["出题员", "验题员"]  # 备好的题照样进题库，以后用
    with container.db.session() as db:
        assert [q.difficulty_tier for q in db.scalars(select(Question)).all()] == [3, 3, 4]
