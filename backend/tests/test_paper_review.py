# 作者: Niles Yang，商用必究
"""试卷讲评：清单怎么排、一道一道讲、讲错了不放出来、学生要跳过就跳过、变式题、收尾和讲评页。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app import dates
from app.agents.schemas import ReviewOrder, ReviewReason
from app.db.models import (
    MemoryItem,
    MemoryKind,
    Mistake,
    Paper,
    PaperItem,
    PaperStatus,
    PracticeSession,
    Review,
    ReviewStatus,
    Student,
    StudentKpState,
)
from app.harness import mistakes, paper_review, papers, planning, progress
from app.harness.guards import (
    ASK_THOUGHT,
    SKIP_OK,
    WRONG_ANSWER,
    answer_conflict,
    check_review_order,
    wants_skip,
)
from app.harness.invoke import REWRITTEN
from app.harness.sessions import EngineError
from app.harness.store import items_of
from tests import test_planning as base
from tests.test_api_practice import SUMMARY
from tests.test_engine import CORRECT, DRAFT, KEEP_GOING, VERIFY, Rig, js, text_of
from tests.test_planning import A1, A2, B1, C1, diagnosed

# 夹具从 test_planning 借来：那一套知识点和一个七年级的孩子，学校讲到第 2 章。
house, app = base.house, base.app

REAL_KP = "M6-0302"  # 真实知识库里的“一元一次方程及其解法”
STEPS = ["移项，得 $3x=6$", "系数化为 1，得 $x=2$"]

ORDER = js(
    {
        "order": ["3", "2"],
        "reasons": [{"number": "3", "reason": "它和第 2 题错在同一个地方，先讲它"}],
    }
)
SAME_ORDER = js({"order": ["3", "2"], "reasons": []})
ASK = js({"reply": "这道题你当时是怎么想的？", "next_action": "continue_problem"})
EXPLAIN = js(
    {
        "reply": "移项时忘了变号。答案是 $x=2$。",
        "next_action": "continue_problem",
        "stated_answer": "x=2",
    }
)
WRONG = js(
    {
        "reply": "这里应该是 $x=-2$。答案是 $x=-2$。",
        "next_action": "continue_problem",
        "stated_answer": "x=-2",
    }
)
MOVE_ON = js({"reply": "好，看下一题。", "next_action": "next_problem"})
VARIANT = js({"reply": "做一道变式题试一试。", "next_action": "try_variant"})
# 讲评中教练用“给提示”的形式指出错在哪。
POINTS_OUT = js(
    {"reply": "错在对边邻边弄反了：对边是 a。", "next_action": "give_hint", "hint_level": 1}
)


def stored_paper(db, student_id: int, rows, *, title="七年级期中卷") -> int:
    """一份入库的卷子。rows 里每一项是 (题号, 对错, 知识点, 满分)。

    没拿到分的题记进错题本、排好五次复习，和入库时一样。
    """
    paper = Paper(
        student_id=student_id, subject="math", title=title, grade=7, status=PaperStatus.READY
    )
    db.add(paper)
    db.flush()
    for position, (number, mark, kp_ids, full) in enumerate(rows, 1):
        lost = mark in ("wrong", "partial", "blank")
        item = PaperItem(
            student_id=student_id,
            paper_id=paper.id,
            position=position,
            number=number,
            stem=f"解方程（第 {number} 题）",
            kp_ids=list(kp_ids),
            mark=mark,
            tier=3,
            student_answer="x=5" if mark not in ("blank", "correct") else "",
            score_full=full,
            solution_steps=list(STEPS),
            final_answer="x=2",
            error_type="operation" if mark in ("wrong", "partial") else "",
            first_error_step=1 if mark in ("wrong", "partial") else None,
        )
        db.add(item)
        db.flush()
        if lost:
            mistakes.add(
                db,
                student_id=student_id,
                source="paper_item",
                source_id=item.id,
                origin=f"卷子《{title}》第 {number} 题",
                stem=item.stem,
                kp_ids=list(kp_ids),
                error_type=item.error_type,
                tier=3,
                student_answer=item.student_answer,
                first_error_step=item.first_error_step,
                solution_steps=list(STEPS),
                final_answer="x=2",
            )
    db.commit()
    return paper.id


def two_wrong(db, student_id: int) -> tuple[int, PaperItem, PaperItem]:
    """一份三道题的卷子：第 1 题对，第 2、3 题错。"""
    paper_id = stored_paper(
        db,
        student_id,
        [("1", "correct", [A1], 5), ("2", "wrong", [A2], 6), ("3", "wrong", [B1], 6)],
    )
    items = {item.number: item for item in paper_review.targets(db, db.get(Paper, paper_id))}
    return paper_id, items["2"], items["3"]


def reviewed(db, paper_id: int) -> dict[str, bool]:
    """卷子上每道题讲过没有。重新读一遍：之前取出来的对象上是旧值。"""
    return {row.number: row.reviewed for row in papers.items_of_paper(db, db.get(Paper, paper_id))}


# ---------- 讲评清单 ----------


def test_the_code_lists_the_lost_questions_and_puts_the_untaught_ones_first(container, house):
    with container.db.session() as db:
        paper_id = stored_paper(
            db,
            house,
            [
                ("1", "correct", [A1], 5),
                ("2", "partial", [A2], 12),  # 部分对，占分多
                ("3", "wrong", [B1], 6),
                ("4", "blank", [C1], 5),  # 学校还没讲到这一章
                ("5", "none", [A1], 5),  # 没能判断对错
            ],
        )
        paper = db.get(Paper, paper_id)
        mine = paper_review.targets(db, paper)
        assert [item.number for item in mine] == ["2", "3", "4", "5"]  # 全对的不讲
        taught = progress.taught_kps(db, db.get(Student, house))
        assert B1 in taught and C1 not in taught
        # 没做和做错的在前，其中没讲过的更前；部分对的后；没能判断的最后。
        assert [item.number for item in paper_review.order_by_code(mine, taught)] == [
            "4",
            "3",
            "2",
            "5",
        ]
        # 家长没说过讲到哪了：不区分讲没讲过，占分多的在前。
        assert [item.number for item in paper_review.order_by_code(mine, None)] == [
            "3",
            "4",
            "2",
            "5",
        ]


def test_the_coach_can_reorder_but_not_add_drop_or_invent_questions():
    numbers = ["4", "3", "2"]
    proposal = ReviewOrder(
        order=["3", "4", "2"],
        reasons=[
            ReviewReason(number="3", reason="先讲它，第 4 题要用到它的讲法"),
            ReviewReason(number="4", reason="他太粗心了"),  # 评判学生：不写
            ReviewReason(number="2", reason="没挪位置的理由不写"),
        ],
    )
    order, reasons, changes = check_review_order(proposal, numbers=numbers)
    assert order == ["3", "4", "2"]
    assert reasons == {"3": "先讲它，第 4 题要用到它的讲法"}
    assert [change.rule for change in changes] == ["judgement"]
    # 少了一道、多了一道、写错题号：都仍按系统排的讲。
    for broken, rules in ((["3", "2"], ["review_order"]), (["3", "2", "4", "5"], ["review_order"])):
        order, reasons, changes = check_review_order(ReviewOrder(order=broken), numbers=numbers)
        assert (order, reasons) == (numbers, {})
        assert [change.rule for change in changes] == rules
    # 模型没回话，兜底是空的次序：按系统排的讲，不算它违规。
    order, reasons, changes = check_review_order(ReviewOrder(order=[]), numbers=numbers)
    assert (order, reasons, changes) == (numbers, {}, [])


def test_what_counts_as_wanting_to_skip():
    assert wants_skip("下一题")
    assert wants_skip("这题跳过吧")
    assert wants_skip("我懂了")
    assert wants_skip("明白了，可以下一道")
    assert not wants_skip("还是没懂")
    assert not wants_skip("第一步我还是不明白")
    assert not wants_skip("我懂了，但是第二步为什么要变号")
    assert not wants_skip("我以为要先乘后加")


def test_an_answer_that_disagrees_with_the_checked_one_is_spotted():
    final = "x=2"
    # 模型自己报的答案对不上。
    assert answer_conflict("x=-2", "我们来看", final_answer=final) == "x=-2"
    assert answer_conflict("", "所以答案是 $x=-2$。", final_answer=final) == "$x=-2$"
    # 写法不一样，说的是同一个答案。
    assert answer_conflict("", "答案是 $x = 2$", final_answer=final) == ""
    assert answer_conflict("2", "答案是 2", final_answer=final) == ""
    # 学生刚说过的数不算：那是教练追问的一句小题。
    assert answer_conflict("", "对，答案是 10", final_answer=final, recent="10") == ""
    # 没说是答案的式子不算，“答案是唯一的”也不算。
    assert answer_conflict("", "所以 $x=-2$，答案是唯一的", final_answer=final) == ""
    # 没有核对过的参考解答：没什么可比的。
    assert answer_conflict("x=-2", "答案是 $x=-2$", final_answer="") == ""


# ---------- 一道一道讲 ----------


async def test_a_paper_is_reviewed_one_question_at_a_time(container, house):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    rig = Rig(
        container,
        [
            ORDER,
            ASK,
            EXPLAIN,
            MOVE_ON,
            ASK,
            WRONG,
            VARIANT,
            DRAFT,
            VERIFY,
            js({"reply": "来。", "next_action": "continue_problem"}),
            CORRECT,
            MOVE_ON,
            SUMMARY,
        ],
    )
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)

    view = rig.engine.view(session_id)
    assert (view["session"]["mode"], view["session"]["title"]) == ("paper", "七年级期中卷")
    # 教练把第 3 题提到了前面：清单、理由都记在对话里，次序按它定的来。
    assert [turn["text"] for turn in view["turns"][:3]] == [
        "今天按这个顺序讲：第 3、2 题。",
        "教练把第 3 题放到第 1 个讲：它和第 2 题错在同一个地方，先讲它",
        paper_review.OPEN_NOTE,
    ]
    assert view["turns"][0]["meta"]["order"] == [third.id, second.id]
    assert view["session"]["paper"] == {
        "paper_id": paper_id,
        "title": "七年级期中卷",
        "index": 1,
        "left": 1,
        "list": [
            {"paper_item_id": third.id, "state": "current", "number": "3"},
            {"paper_item_id": second.id, "state": "pending", "number": "2"},
        ],
    }
    item = view["item"]
    assert (item["source"], item["kp_ids"], item["status"]) == ("paper", [B1], "ready")
    assert item["paper"]["number"] == "3" and item["paper"]["mark_word"] == "做错"
    assert item["paper"]["student_answer"] == "x=5" and item["paper"]["variant_allowed"]
    # 参考解答还是先不给孩子看。
    assert item["solution_steps"] == [] and item["final_answer"] == ""
    # 卷子上的题不用再交，也不用点提示。
    for ask in (
        lambda: rig.engine.hint(session_id, 1),
        lambda: rig.engine.submit(session_id, text="x=2"),
    ):
        with pytest.raises(EngineError, match="讲评"):
            await ask()

    # 他还没说当时的思路：教练一开口问的是思路，不是讲。
    assert view["turns"][-1]["text"] == "这道题你当时是怎么想的？"
    assert "他还没说过当时的思路" in text_of(rig.seen[-1][-1])
    assert "他在卷面上写的\nx=5" in text_of(rig.seen[-1][-1])
    await rig.engine.say(session_id, "我移项的时候忘了变号")
    view = rig.engine.view(session_id)
    # 说过的答案和核对过的对得上：这句话照放。
    assert view["turns"][-1]["text"] == "移项时忘了变号。答案是 $x=2$。"
    assert rig.log.entries[-1].status != REWRITTEN

    await rig.engine.say(session_id, "懂了，下一题")
    view = rig.engine.view(session_id)
    # 第 3 题记成讲完了、卷子上记成讲过；接着讲第 2 题，教练照例先问。
    assert view["turns"][-2]["text"] == "第 3 题讲完了。"
    assert view["turns"][-1]["text"] == "这道题你当时是怎么想的？"
    assert [row["state"] for row in view["session"]["paper"]["list"]] == ["explained", "current"]

    await rig.engine.say(session_id, "我不记得当时怎么想的了")
    view = rig.engine.view(session_id)
    # 教练讲的答案和核对过的参考解答对不上：那句话没放出来，换成参考解答。
    assert view["turns"][-2]["text"] == WRONG_ANSWER
    assert view["turns"][-1]["kind"] == "solution" and "最终答案：x=2" in view["turns"][-1]["text"]
    assert view["item"]["viewed_solution"] is True
    assert rig.log.entries[-1].status == REWRITTEN
    assert rig.log.entries[-1].changes[0].rule == "answer_mismatch"

    # 讲完这道，教练让他马上做一道变式题：就是这道错题排着的第一次复习。
    await rig.engine.say(session_id, "你再讲一遍")
    view = rig.engine.view(session_id)
    assert (view["item"]["source"], view["item"]["status"]) == ("review", "ready")
    assert view["turns"][-3]["text"] == "第 2 题讲完了。"
    assert "变式题" in view["turns"][-2]["text"]
    assert view["item"]["review"]["passed"] is None
    with container.db.session() as db:
        variant = items_of(db, db.get(PracticeSession, session_id))[-1]
        first = mistakes.pending_review(db, mistakes.of_paper_item(db, second.id))
        assert (variant.review_id, variant.mistake_id) == (first.id, first.mistake_id)
    await rig.engine.submit(session_id, text="3x=6，x=2")
    view = rig.engine.view(session_id)
    assert view["item"]["review"]["passed"] is True

    # 变式题做完回到卷子上：清单上的都讲过了，这次讲评收工。
    assert (view["session"]["status"], view["session"]["end_reason"]) == ("ended", "paper_done")
    assert view["turns"][-2]["text"] == paper_review.DONE_NOTE
    summary = view["session"]["summary"]
    assert summary["stats"]["items"] == 1 and summary["stats"]["solved"] == 1  # 只有变式题算题
    assert summary["stats"]["reviews"] == {"passed": 1, "failed": 0}
    assert summary["stats"]["paper"] == {"explained": 2, "skipped": 0, "left": 0}
    with container.db.session() as db:
        # 两道题在卷子上都记成讲过；第 2 题的第一次复习算过了，后面几次不跟着提前。
        assert reviewed(db, paper_id) == {"1": False, "2": True, "3": True}
        reviews = db.scalars(
            select(Review)
            .where(Review.mistake_id == mistakes.of_paper_item(db, second.id).id)
            .order_by(Review.sequence)
        ).all()
        today = dates.today()
        # 第 2 题错因是运算失误（手误一类的）：一共两轮，第一轮刚做过，第二轮 10 天后。
        assert [(row.status, row.due_day) for row in reviews] == [
            (ReviewStatus.DONE, dates.add_days(today, 1).isoformat()),
            *[(ReviewStatus.PENDING, dates.add_days(today, days).isoformat()) for days in (10,)],
        ]
        # 他当时怎么想的，记在这道错题上；有效讲法记进了记忆；卷子上的题不重复记进学生模型。
        assert mistakes.of_paper_item(db, second.id).note == "讲评时他说：我不记得当时怎么想的了"
        notes = db.scalars(
            select(MemoryItem).where(MemoryItem.kind == MemoryKind.EXPLANATION)
        ).all()
        assert [note.text for note in notes] == ["用天平讲移项，他一下就懂了"]
        assert [(row.kp_id, row.attempts) for row in db.scalars(select(StudentKpState)).all()] == [
            (A2, 1)
        ]
    # 教练 7 次（定次序、两道题各问一次、讲两次、提议变式题），后面是出题、验题、
    # 变式题上打招呼、批改、换题、写小结。
    assert rig.roles() == ["教练"] * 7 + [
        "出题员",
        "验题员",
        "教练",
        "批改员",
        "教练",
        "记忆管理员",
    ]


async def test_the_coach_asks_first_and_yields_when_the_student_wants_to_skip(container, house):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    rig = Rig(container, [SAME_ORDER, EXPLAIN, MOVE_ON, ASK, KEEP_GOING, KEEP_GOING, SUMMARY])
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)
    view = rig.engine.view(session_id)
    # 他还没开口，教练就想讲答案：换成先问思路。
    assert view["turns"][-1]["text"] == ASK_THOUGHT
    assert rig.log.entries[-1].changes[0].rule == "answer_leak"
    # 系统排的次序本来就合适：只有一句清单，没有“挪动”的说明。
    assert [turn["text"] for turn in view["turns"]] == [
        "今天按这个顺序讲：第 3、2 题。",
        paper_review.OPEN_NOTE,
        ASK_THOUGHT,
    ]

    # 一句话没说就要走：这道记成跳过。
    await rig.engine.say(session_id, "下一题")
    view = rig.engine.view(session_id)
    assert view["turns"][-2]["text"] == "第 3 题先跳过。"

    await rig.engine.say(session_id, "我当时想的是先除以 3")
    await rig.engine.say(session_id, "我懂了")
    view = rig.engine.view(session_id)
    # 教练还想接着讲：照学生的来，换下一题。
    assert view["turns"][-4]["text"] == SKIP_OK
    changed = [entry.changes for entry in rig.log.entries if entry.role == "教练"][-1]
    assert [change.rule for change in changed] == ["student_skip"]
    assert [turn["text"] for turn in view["turns"][-3:-1]] == [
        "第 2 题讲完了。",
        paper_review.DONE_NOTE,
    ]
    assert view["session"]["summary"]["stats"]["paper"] == {
        "explained": 1,
        "skipped": 1,
        "left": 0,
    }
    with container.db.session() as db:
        # 跳过的也算讲过：下次不再排它，错题本里的复习照旧。
        assert reviewed(db, paper_id) == {"1": False, "2": True, "3": True}


async def test_pointing_out_the_mistake_is_not_flagged_as_an_unprompted_hint(
    container,
    house,
):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    rig = Rig(container, [SAME_ORDER, ASK, POINTS_OUT])
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)
    await rig.engine.say(session_id, "我把 b 当成了对边")
    view = rig.engine.view(session_id)
    # 讲评本来就是讲：这句话照放，是普通的话，不挂“提示”的牌子。
    assert (view["turns"][-1]["kind"], view["turns"][-1]["text"]) == (
        "message",
        "错在对边邻边弄反了：对边是 a。",
    )
    assert [change.rule for change in rig.log.entries[-1].changes] == ["review_hint"]


async def test_a_session_ended_halfway_leaves_the_untouched_question_for_next_time(
    container, house
):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    rig = Rig(container, [SAME_ORDER, ASK, SUMMARY])
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)
    await rig.engine.end(session_id)
    view = rig.engine.view(session_id)
    # 第 3 题一句没说会话就结束了：不算讲过，不算跳过，下次接着讲。
    assert view["session"]["summary"]["stats"]["paper"] == {
        "explained": 0,
        "skipped": 0,
        "left": 0,
    }
    assert [row["state"] for row in view["session"]["paper"]["list"]] == ["pending", "pending"]
    with container.db.session() as db:
        assert reviewed(db, paper_id) == {"1": False, "2": False, "3": False}
        assert len(paper_review.targets(db, db.get(Paper, paper_id))) == 2


async def test_a_question_left_half_explained_comes_back_next_time(container, house):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    rig = Rig(container, [SAME_ORDER, ASK, EXPLAIN, KEEP_GOING, ASK, EXPLAIN, SUMMARY])
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)
    await rig.engine.say(session_id, "我当时想的是先除以 3")
    await rig.engine.say(session_id, "懂了，下一题")
    # 第 2 题他说了思路，教练讲了一半，会话就结束了。
    await rig.engine.say(session_id, "我是把 2 乘到了左边")
    await rig.engine.end(session_id)
    page = rig.engine.paper_review_view(paper_id)
    assert [row["state"] for row in page["sessions"][0]["items"]] == ["explained", "left"]
    assert [row["number"] for row in page["todo"]] == ["2"]
    view = rig.engine.view(session_id)
    # 讲评页和会话里的清单说法一致；收尾那句说的是“讲评”。
    assert [row["state"] for row in view["session"]["paper"]["list"]] == ["explained", "left"]
    assert view["turns"][-1]["text"] == "今天的讲评到这里，辛苦了。"
    # 讲完 1 道；讲了一半的那道既不算讲过也不算跳过，小结里说下次接着讲。
    assert view["session"]["summary"]["stats"]["paper"] == {
        "explained": 1,
        "skipped": 0,
        "left": 1,
    }
    with container.db.session() as db:
        assert reviewed(db, paper_id) == {"1": False, "2": False, "3": True}
        # 他说过的思路照样记在错题上，下次讲评、出变式题时用得上。
        assert mistakes.of_paper_item(db, second.id).note == "讲评时他说：我是把 2 乘到了左边"


async def test_the_variant_is_ready_by_the_time_the_student_wants_it(container, house):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    # 剧本的次序就是调用的次序：定清单、问思路，然后是后台备题的出题和验题。
    rig = Rig(container, [ORDER, ASK, DRAFT, VERIFY, VARIANT, ASK], stock=True)
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)
    # 师生俩聊着第一道题，后台把它的变式题备好了。
    await rig.engine.stock_wait(session_id)
    assert rig.roles() == ["教练", "教练", "出题员", "验题员"]
    await rig.engine.say(session_id, "我是先移项的")
    view = rig.engine.view(session_id)
    assert (view["item"]["source"], view["item"]["stem"]) == ("review", "解方程 $3x+1=7$")
    # 用的是备好的那道：没有再出一遍。
    assert rig.roles()[-2:] == ["教练", "教练"]


async def test_the_variant_button_works_only_on_a_paper_question(container, house):
    with container.db.session() as db:
        paper_id, second, third = two_wrong(db, house)
    rig = Rig(container, [SAME_ORDER, ASK, DRAFT, VERIFY, ASK])
    session_id = await rig.engine.start(student_id=house, paper_id=paper_id)
    await rig.engine.variant(session_id)
    view = rig.engine.view(session_id)
    assert (view["item"]["source"], view["item"]["paper"]) == ("review", None)
    with pytest.raises(EngineError, match="现在不是在讲卷子上的题"):
        await rig.engine.variant(session_id)


# ---------- 每日计划和讲评页 ----------


def test_a_paper_waiting_to_be_reviewed_is_on_the_day_plan(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        paper_id, second, third = two_wrong(db, house)
        plan = planning.ensure_day(db, student)
        # 讲评排在到期复习之后、当天的练习之前。
        entry = plan.entries[0]
        assert (entry["kind"], entry["paper_id"], entry["title"], entry["minutes"]) == (
            "paper",
            paper_id,
            "讲评《七年级期中卷》",
            6,
        )
        # 讲评收尾时卷子上的题记成讲过（见 paper_review.settle），然后在计划上打勾。
        second.reviewed = third.reviewed = True
        session = base.ended(db, house, mode=paper_review.MODE)
        session.paper_id, session.title = paper_id, "七年级期中卷"
        db.commit()
        settled = planning.settle_session(db, session)
        entry = next(row for row in settled.entries if row["kind"] == "paper")
        assert (entry["done"], entry["session_ids"]) == (True, [session.id])
    with container.db.session() as db:
        student = db.get(Student, house)
        assert not [row for row in planning.paper_entries(db, student)]


def test_a_paper_entered_after_the_day_started_is_added_to_the_plan(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        planning.ensure_day(db, student)
        planning.settle_session(db, base.ended(db, house, kp_id=B1))
        paper_id, second, third = two_wrong(db, house)
        plan = planning.ensure_day(db, student)
        # 今天的计划已经记过一次练习：讲评这一条补在后面。
        assert [row["kind"] for row in plan.entries] == ["practice", "practice", "paper"]
        third.reviewed = True
        db.commit()
        session = base.ended(db, house, mode=paper_review.MODE)
        session.paper_id, session.title = paper_id, "七年级期中卷"
        db.commit()
        settled = planning.settle_session(db, session)
        entry = next(row for row in settled.entries if row["kind"] == "paper")
        # 讲了一道就停：没做完，写明还剩几道。
        assert (entry["done"], entry["title"]) == (False, "讲评《七年级期中卷》（还剩 1 道）")


def test_questions_left_after_an_unplanned_review_still_get_on_the_plan(container, house):
    diagnosed(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        planning.ensure_day(db, student)
        paper_id, second, third = two_wrong(db, house)
        # 没排在计划上就讲了一道：记一笔“计划外做的”，这道题在卷子上记成讲过。
        third.reviewed = True
        db.commit()
        session = base.ended(db, house, mode=paper_review.MODE)
        session.paper_id, session.title = paper_id, "七年级期中卷"
        db.commit()
        settled = planning.settle_session(db, session)
        noted = [row for row in settled.entries if row["kind"] == "paper"]
        assert [(row.get("unplanned"), row.get("paper_id")) for row in noted] == [(True, paper_id)]
        # 再打开“今日”：还剩的那道补成一条“讲评”，下次从这里接着讲。
        plan = planning.ensure_day(db, student)
        planned = [
            row for row in plan.entries if row["kind"] == "paper" and not row.get("unplanned")
        ]
        assert [(row["paper_id"], row["title"]) for row in planned] == [
            (paper_id, "讲评《七年级期中卷》（还剩 1 道）")
        ]


def test_the_reference_solution_of_a_stored_question_can_be_corrected(app):
    child = app.child("陈舟", grade=6)
    with app.container.db.session_factory() as db:
        paper_id = stored_paper(db, child["id"], [("1", "wrong", [REAL_KP], 6)])
        item_id = paper_review.targets(db, db.get(Paper, paper_id))[0].id
        mistake_id = mistakes.of_paper_item(db, item_id).id
    # 录卷子时核对漏了的，入库以后改得了：讲评和出变式题以后按改过的来。
    fixed = {
        "solution_steps": ["移项，得 3x=6", "系数化为 1，得 x=2"],
        "final_answer": "x=2",
        "key_idea": "先移项",
    }
    response = app.client.patch(f"/api/papers/{paper_id}/items/{item_id}", json=fixed)
    assert response.status_code == 200, response.text
    shown = response.json()["items"][0]
    assert (shown["solution_steps"], shown["final_answer"], shown["key_idea"]) == (
        ["移项，得 3x=6", "系数化为 1，得 x=2"],
        "x=2",
        "先移项",
    )
    with app.container.db.session_factory() as db:
        # 错题本里那一道跟着改；卷面上这道题的对错不跟着变。
        mistake = db.get(Mistake, mistake_id)
        assert (mistake.solution_steps, mistake.final_answer) == (
            ["移项，得 3x=6", "系数化为 1，得 x=2"],
            "x=2",
        )
        assert db.get(PaperItem, item_id).mark == "wrong"
    # 不写最终答案不行：讲评时拿它核对教练说的对不对。
    refused = app.client.patch(
        f"/api/papers/{paper_id}/items/{item_id}",
        json={"solution_steps": ["略"], "final_answer": ""},
    )
    assert refused.status_code == 409 and "最终答案" in refused.json()["detail"]
    # 这份卷子上没有这道题。
    missing = app.client.patch(f"/api/papers/{paper_id}/items/{item_id + 1000}", json=fixed)
    assert missing.status_code == 409 and "没有这道题" in missing.json()["detail"]


def test_a_paper_review_runs_over_http(app):
    child = app.child("陈舟", grade=6)
    with app.container.db.session_factory() as db:
        paper_id = stored_paper(
            db, child["id"], [("1", "wrong", [REAL_KP], 6), ("2", "correct", [REAL_KP], 5)]
        )
        paper_item = paper_review.targets(db, db.get(Paper, paper_id))[0]
    # 不是这家人的卷子：开不了。
    other = app.child("陈溪", grade=6)
    refused = app.client.post(
        "/api/sessions", json={"student_id": other["id"], "paper_id": paper_id}
    )
    assert refused.status_code == 409 and "没有这份卷子" in refused.json()["detail"]

    app.script(SAME_ORDER.replace('["3", "2"]', '["1"]'), ASK, EXPLAIN, DRAFT, VERIFY, ASK)
    response = app.client.post(
        "/api/sessions", json={"student_id": child["id"], "paper_id": paper_id}
    )
    assert response.status_code == 202, response.text
    session_id = response.json()["session"]["id"]
    assert response.json()["session"]["paper"]["left"] == 0
    assert app.act(session_id, action="say", text="我当时把 3 乘到了右边")["turns"][-1][
        "text"
    ].startswith("移项时忘了变号")
    view = app.act(session_id, action="variant")
    assert view["item"]["source"] == "review"
    # 讲评页：这道题上说过的话、做的变式题，都对得上。
    page = app.client.get(f"/api/papers/{paper_id}/review").json()
    # 这道题已经在讲了：不算“还要讲的”。
    assert page["todo"] == [] and page["active"] == session_id
    talked, variant = page["sessions"][0]["items"][0], page["sessions"][0]["items"][0]["variant"]
    assert talked["state"] == "explained" and [
        row["number"] for row in page["sessions"][0]["items"]
    ] == ["1"]
    assert [turn["speaker"] for turn in talked["turns"]] == [
        "coach",
        "student",
        "coach",
        "system",
    ]
    assert variant["stem"] == "解方程 $3x+1=7$" and variant["status"] == "ready"
    # 做完变式题收工：卷子上没有要讲的题了，再开就开不了。
    app.script(CORRECT, MOVE_ON, SUMMARY)
    app.act(session_id, action="submit", text="x=2")
    again = app.client.post("/api/sessions", json={"student_id": child["id"], "paper_id": paper_id})
    assert again.status_code == 409 and "没有要讲的题" in again.json()["detail"]
    page = app.client.get(f"/api/papers/{paper_id}/review").json()
    assert page["todo"] == [] and page["active"] is None
    assert page["sessions"][0]["items"][0]["variant"]["passed"] is True
    with app.container.db.session_factory() as db:
        assert db.get(PaperItem, paper_item.id).reviewed is True
