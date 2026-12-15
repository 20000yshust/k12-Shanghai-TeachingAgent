# 作者: Niles Yang，商用必究
"""周计划：学生和教练商量（改动要过代码的规则）、家长定稿；周末的周报和记忆巩固；开机补跑。

教练和记忆管理员按剧本来。周报不问模型，数字全从记录里数。
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app import dates
from app.db.models import (
    Consolidation,
    DailyPlan,
    ItemStatus,
    MemoryItem,
    MemoryKind,
    PracticeSession,
    Report,
    Review,
    ReviewStatus,
    SessionItem,
    Student,
    StudentKpState,
    WeeklyPlan,
    WeeklyPlanStatus,
)
from app.harness import memory, planning, reports, weekly
from app.harness.store import add_item
from app.llm.scripted import ScriptedProvider
from app.llm.types import LLMError
from tests import test_planning as base
from tests.test_api_practice import App
from tests.test_engine import Rig, js, text_of
from tests.test_planning import (
    A1,
    A2,
    B1,
    C1,
    SAT,
    SUN,
    THU,
    TUE,
    WED,
    days_of,
    diagnosed,
    due,
    ended,
    item,
    laid_out,
)

# 夹具从 test_planning 借来：那一套知识点和一个七年级的孩子。
house, app = base.house, base.app

TALK = js(
    {
        "reply": "好，周五那项挪到周六。",
        "changes": [
            {"op": "move", "day": "周五", "kind": "practice", "kp_id": A2, "to": "周六"},
            {"op": "skip", "day": "周三", "kind": "review"},
            {"op": "add", "day": "周五", "kp_id": C1},
        ],
        "reason": "周五学校有安排",
    }
)
JUDGING = js({"reply": "你这个人就是粗心，计划不用改。", "changes": [], "reason": ""})
NOTHING = js({"reply": "嗯，周六见。", "changes": [], "reason": ""})
NO_MERGE = js({"conclusions": [], "settled": [], "note": ""})


def draft_week(
    container, house_id: int, sessions: list[dict], *, week_offset: int = 0
) -> tuple[date, int]:
    """给孩子排好这一周（或往前数几周）的周计划草案，日程照给定的来。返回那一周的周一和计划的编号。"""
    monday = dates.add_days(dates.week_start(dates.today()), -7 * week_offset)
    with container.db.session() as db:
        row = planning.ensure_week(db, db.get(Student, house_id), monday)
        row.draft = planning.summarise(db, sessions)
        db.commit()
        return monday, row.id


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """本地时间这一天几点几分，换成数据库里的时间戳。"""
    return dates.bounds_utc(day)[0] + timedelta(hours=hour, minutes=minute)


def graded(db, session: PracticeSession, kp_id: str, tier: int, score: float) -> SessionItem:
    """一次练习里批改过的一道题。score 1.0 是独立做对，0.0 是没做出来。"""
    entry = add_item(db, session, source="coach", kp_ids=[kp_id], tier=tier)
    entry.status = ItemStatus.GRADED
    entry.grading = {
        "result": {
            "final_correct": score >= 0.99,
            "first_error_step": None if score >= 0.99 else 2,
            "error_type": "other" if score >= 0.99 else "strategy",
            "steps": [],
            "comment": "",
        },
        "kp_ids": [kp_id],
        "tier": tier,
        "score": score,
    }
    db.commit()
    return entry


def note(
    db, student_id: int, kind: MemoryKind, text: str, kp_id: str = "", *, subject: str = ""
) -> MemoryItem:
    added = memory.add(
        db,
        student_id=student_id,
        kind=kind,
        text=text,
        kp_ids=[kp_id] if kp_id else [],
        subject=subject,
    )
    assert added is not None
    return added


def remembered(db, student_id: int, kind: MemoryKind) -> list[str]:
    return [item.text for item in memory.visible(db, student_id=student_id, kinds=[kind])]


# ---------- 和教练商量 ----------


async def test_only_the_coachs_changes_that_fit_the_rules_land(container, house):
    rig = Rig(container, [TALK])
    monday = dates.week_start(dates.today())
    _, row_id = draft_week(container, house, laid_out(monday))
    today = dates.add_days(monday, WED)
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        note(db, house, MemoryKind.FACT, "周六上午要去上游泳课")
        result = await weekly.discuss(
            rig.engine.runtime, db, row, "周五学校有安排，那天练不了", today=today
        )
        # 家长写过的作息、近况，商量安排的教练看得到。
        shown = text_of(rig.seen[0][-1])
        assert "## 家长说过的、商量安排时该知道的\n- 周六上午要去上游泳课" in shown
        db.refresh(row)
        # 办不成的那两处没有照办；办成的那一处落到了日程上，目标也照着重算了。
        assert result == {
            "reply": "好，周五那项挪到周六。",
            "notes": ["周五的练一元一次方程的应用挪到了周六"],
            "refused": [
                "错题复习不能去掉，只能挪一天",
                "这个知识点还不能排：学校没讲过，或者这一周不合适",
            ],
        }
        assert days_of(row.draft["sessions"]) == [
            (WED, "review", ""),
            (THU, "practice", B1),
            (SAT, "review", ""),
            (SAT, "practice", A2),
            (SUN, "practice", A1),
        ]
        assert (
            row.draft["goal"] == "复习 4 道到期的错题；分数运算、一元一次方程的应用、一元一次方程"
        )
        assert row.draft["minutes"] == 76
        assert [(entry["who"], entry.get("text")) for entry in row.talk] == [
            ("student", "周五学校有安排，那天练不了"),
            ("coach", "好，周五那项挪到周六。"),
        ]
        assert (row.talk[1]["fallback"], row.talk[1]["notes"]) == (
            False,
            ["周五的练一元一次方程的应用挪到了周六"],
        )
        assert row.status == WeeklyPlanStatus.DRAFT

    # 教练看到的是：这一周现在的样子（空着的日子和过去的日子也说）、能排的知识点、学生的话。
    assert len(rig.seen) == 1
    sent = rig.seen[0]
    shown = text_of(sent[-1])
    wednesday, saturday = dates.add_days(monday, WED), dates.add_days(monday, SAT)
    assert f"周三（{wednesday.isoformat()}，今天）：错题复习 3 道，12 分钟" in shown
    assert f"周六（{saturday.isoformat()}）：错题复习 1 道，4 分钟" in shown
    assert f"周一（{monday.isoformat()}，已过去）：已经过去" in shown
    assert "周五学校有安排，那天练不了" in shown
    assert "每天按 30 分钟排，一项练习 15 到 20 分钟" in shown
    assert f"- {B1} 分数运算：正在学这一章" in shown
    assert f"- {C1} " not in shown  # 没讲过的知识点不给它挑
    assert "商量" in text_of(sent[0])
    entry = rig.log.entries[0]
    assert (entry.role, entry.purpose, entry.status) == ("教练", "planning", "rewritten")
    assert [change.rule for change in entry.changes] == ["plan_rule", "plan_rule"]


async def test_the_coach_hears_what_was_said_before_and_the_plan_as_it_is_now(container, house):
    rig = Rig(container, [TALK, NOTHING])
    monday = dates.week_start(dates.today())
    _, row_id = draft_week(container, house, laid_out(monday))
    today = dates.add_days(monday, WED)
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        await weekly.discuss(rig.engine.runtime, db, row, "周五学校有安排", today=today)
        await weekly.discuss(rig.engine.runtime, db, row, "那就周六吧", today=today)
    second = rig.seen[1]
    assert [message["role"] for message in second[-3:]] == ["user", "assistant", "user"]
    assert second[-3]["content"] == "周五学校有安排"
    assert second[-2]["content"] == "好，周五那项挪到周六。"
    saturday = dates.add_days(monday, SAT).isoformat()
    assert f"周六（{saturday}）：错题复习 1 道，4 分钟；练一元一次方程的应用，20 分钟" in text_of(
        second[-1]
    )


async def test_when_the_coach_does_not_answer_the_plan_stays_and_the_child_is_told(
    container, house
):
    rig = Rig(container, [], errors=[LLMError("接口不通")])
    monday = dates.week_start(dates.today())
    _, row_id = draft_week(container, house, laid_out(monday))
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        result = await weekly.discuss(
            rig.engine.runtime, db, row, "周三能不能少练点", today=dates.add_days(monday, WED)
        )
    assert result == {"reply": weekly.NO_REPLY, "notes": [], "refused": []}
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        assert days_of(row.draft["sessions"]) == days_of(laid_out(monday))
        # 孩子说的话留着，教练没接上也记着。
        assert [(entry["who"], entry.get("fallback")) for entry in row.talk] == [
            ("student", None),
            ("coach", True),
        ]
    assert rig.log.entries[0].changes[0].rule == "fallback"


async def test_a_reply_that_judges_the_child_or_reports_numbers_is_not_shown(container, house):
    # 第三回教练的话不该给孩子看，可它提的改动合规：改动照落，回话换成一句稳妥的。
    rig = Rig(
        container,
        [
            JUDGING,
            js({"reply": "你这周正确率有 80%。", "changes": []}),
            js(
                {
                    "reply": "你就是粗心。",
                    "changes": [
                        {"op": "move", "day": "周五", "kind": "practice", "kp_id": A2, "to": "周六"}
                    ],
                }
            ),
        ],
    )
    monday = dates.week_start(dates.today())
    _, row_id = draft_week(container, house, laid_out(monday))
    today = dates.add_days(monday, WED)
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        for _ in range(2):
            result = await weekly.discuss(rig.engine.runtime, db, row, "随便聊聊", today=today)
            # 计划没动：不说“就照这个安排来”，请家长出手。
            assert result["reply"] == weekly.UNSAFE_REPLY
        moved = await weekly.discuss(rig.engine.runtime, db, row, "随便聊聊", today=today)
        assert moved == {
            "reply": weekly.SAFE_REPLY,
            "notes": ["周五的练一元一次方程的应用挪到了周六"],
            "refused": [],
        }
    assert [entry.changes[0].rule for entry in rig.log.entries] == [
        "judgement",
        "model_number",
        "judgement",
    ]
    with container.db.session() as db:
        assert "粗心" not in str(db.get(WeeklyPlan, row_id).talk)


# ---------- 家长调整和定稿 ----------


async def test_the_parent_can_adjust_confirm_and_change_their_mind(container, house):
    rig = Rig(container, [NOTHING])
    monday = dates.week_start(dates.today())
    _, row_id = draft_week(container, house, laid_out(monday))
    today = dates.add_days(monday, WED)
    thursday = dates.add_days(monday, THU)
    with container.db.session() as db:
        student = db.get(Student, house)
        row = db.get(WeeklyPlan, row_id)
        changed = weekly.adjust(
            db,
            row,
            [
                {"op": "skip", "day": "周四", "kp_id": B1},
                {"op": "add", "day": "周四", "kp_id": A1},
                {"op": "skip", "day": "周三", "kind": "review"},
            ],
            today=today,
        )
        assert changed == {
            "notes": ["去掉了周四的练分数运算", "周四加了一项：练一元一次方程"],
            "refused": ["错题复习不能去掉，只能挪一天"],
        }
        assert row.talk == [
            {"who": "parent", "notes": changed["notes"], "refused": changed["refused"]}
        ]
        on_thursday = [
            entry for entry in row.draft["sessions"] if entry["day"] == thursday.isoformat()
        ]
        assert [entry["kp_id"] for entry in on_thursday] == [A1]
        weekly.confirm(db, row, note="周五要考试", today=today)
        db.refresh(row)
        assert (row.status, row.parent_note, row.confirmed_at is not None) == (
            WeeklyPlanStatus.CONFIRMED,
            "周五要考试",
            True,
        )
        view = planning.week_view(db, student, row)
        assert (view["status_word"], view["can_talk"], view["can_adjust"]) == (
            "家长定了",
            False,
            False,
        )
        # 定了以后孩子不能再和教练商量，家长要改先放回草案。
        with pytest.raises(weekly.WeekError, match="家长已经定了"):
            await weekly.discuss(rig.engine.runtime, db, row, "再改改", today=today)
        with pytest.raises(weekly.WeekError, match="家长已经定了"):
            weekly.adjust(db, row, [{"op": "skip", "day": "周四", "kp_id": A1}], today=today)
        with pytest.raises(weekly.WeekError, match="家长已经定了"):
            weekly.confirm(db, row, today=today)  # 定过的不用再定
        weekly.reopen(db, row, today=today)
        db.refresh(row)
        assert (row.status, row.confirmed_at) == (WeeklyPlanStatus.DRAFT, None)
        with pytest.raises(weekly.WeekError, match=weekly.NOT_CONFIRMED):
            weekly.reopen(db, row, today=today)
        # 家长改过什么，教练商量时也知道。
        await weekly.discuss(rig.engine.runtime, db, row, "周四那项是我妈加的", today=today)
    assert len(rig.seen) == 1
    assert text_of(rig.seen[0][1]) == (
        "（家长改了计划：去掉了周四的练分数运算；周四加了一项：练一元一次方程）"
    )


def test_confirming_drops_a_diagnosis_the_child_has_already_done(container, house):
    monday = dates.week_start(dates.today())
    diagnosis = item(dates.add_days(monday, WED), "diagnose", minutes=12, count=5)
    sessions = [*laid_out(monday), diagnosis]
    today = dates.add_days(monday, THU)
    _, row_id = draft_week(container, house, sessions)
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        # 诊断还没做过：照草案排进去。
        weekly.confirm(db, row, today=today)
        db.refresh(row)
        assert days_of(row.draft["sessions"]) == days_of(
            planning.summarise(db, sessions)["sessions"]
        )
        assert row.talk == [] and "补漏诊断" in row.draft["goal"]

        # 家长放回草案重新定。这时候孩子已经做过诊断了（每日计划上排的）：再定，它就不排进去。
        weekly.reopen(db, row, today=today)
        row.draft = planning.summarise(db, sessions)
        db.commit()
    diagnosed(container, house)
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        weekly.confirm(db, row, today=today)
        db.refresh(row)
        assert days_of(row.draft["sessions"]) == days_of(laid_out(monday))
        assert row.talk == [{"who": "parent", "notes": [weekly.DIAGNOSED_ALREADY], "refused": []}]
        assert row.draft["goal"] == (
            "复习 4 道到期的错题；分数运算、一元一次方程的应用、一元一次方程"
        )


def test_a_diagnosis_done_before_its_day_drops_out_of_a_confirmed_week(container, house):
    monday = dates.week_start(dates.today())
    sunday = dates.add_days(monday, SUN)
    diagnosis = item(sunday, "diagnose", minutes=12, count=5)
    _, row_id = draft_week(container, house, [*laid_out(monday), diagnosis])
    diagnosed(container, house)  # 周中孩子先做了诊断（每日计划上排的）
    with container.db.session() as db:
        student = db.get(Student, house)
        row = db.get(WeeklyPlan, row_id)
        row.status = WeeklyPlanStatus.CONFIRMED
        db.commit()
        # 家长定的计划里周日还排着诊断：做过了就不再算，页面上不列，目标里也不说。
        view = planning.week_view(db, student, row)
        assert all(item["kind"] != "diagnose" for day in view["days"] for item in day["sessions"])
        assert "补漏诊断" not in view["goal"] and view["minutes"] == 76
        assert base.shape(planning.ensure_day(db, student, day=sunday)) == [("practice", A1)]


def test_a_week_that_is_over_can_no_longer_be_changed(container, house):
    monday, row_id = draft_week(container, house, [], week_offset=1)
    with container.db.session() as db:
        row = db.get(WeeklyPlan, row_id)
        with pytest.raises(weekly.WeekError, match=weekly.WEEK_OVER):
            weekly.confirm(db, row, today=dates.add_days(monday, 7))
        with pytest.raises(weekly.WeekError, match=weekly.WEEK_OVER):
            weekly.adjust(db, row, [], today=dates.add_days(monday, 7))
        row.status = WeeklyPlanStatus.CONFIRMED
        db.commit()
        with pytest.raises(weekly.WeekError, match=weekly.WEEK_OVER):
            weekly.reopen(db, row, today=dates.add_days(monday, 7))


# ---------- 周报 ----------


def last_monday() -> date:
    return dates.add_days(dates.week_start(dates.today()), -7)


def fill_last_week(container, house) -> dict:
    """上一周：周二练分数运算，两道都独立做对（升了一档）；周四练方程的应用，没做出来；
    周六复习两道错题，过了一道。周二、周四各有一份每日计划。返回这三次练习的编号。"""
    monday = last_monday()
    tuesday, thursday, saturday = (dates.add_days(monday, offset) for offset in (1, 3, 5))
    mistakes = [
        due(container, house, number, recorded=dates.add_days(monday, -2)) for number in (1, 2)
    ]
    with container.db.session() as db:
        first = ended(db, house, kp_id=B1, minutes=18, ended_at=at(tuesday, 16, 30))
        graded(db, first, B1, 3, 1.0)
        graded(db, first, B1, 4, 1.0)
        first.summary = {"moves": [{"kp_id": B1, "from": 3, "to": 4}]}
        db.add(
            StudentKpState(
                student_id=house, kp_id=B1, rating=4.0, tier=4, attempts=4, correct=4, streak=4
            )
        )
        second = ended(db, house, kp_id=A2, minutes=12, ended_at=at(thursday, 18))
        graded(db, second, A2, 3, 0.0)
        ended(db, house, mode="review", minutes=6, ended_at=at(saturday, 10))
        for mistake_id, status in zip(
            mistakes, (ReviewStatus.DONE, ReviewStatus.SKIPPED), strict=True
        ):
            review = db.scalar(
                select(Review).where(Review.mistake_id == mistake_id).order_by(Review.sequence)
            )
            review.status = status
            review.result = "correct" if status == ReviewStatus.DONE else "wrong"
            review.done_at = at(saturday, 10, 5)
        for day, kp_id, done in ((tuesday, B1, True), (thursday, A2, False)):
            db.add(
                DailyPlan(
                    student_id=house,
                    day=day.isoformat(),
                    entries=[
                        {"kind": "practice", "kp_id": kp_id, "minutes": 10, "done": done},
                        {"kind": "practice", "kp_id": A1, "minutes": 10, "done": True},
                    ],
                    status="active",
                )
            )
        db.commit()
        return {"sessions": [first.id, second.id]}


def test_a_week_report_counts_what_happened_and_points_back_to_the_sessions(container, house):
    monday = last_monday()
    made = fill_last_week(container, house)
    with container.db.session() as db:
        student = db.get(Student, house)
        report = weekly.build_week_report(db, student, monday)
        view = reports.view(db, report)
    assert (report.kind, report.title, view["kind_word"]) == ("weekly", "周报", "周报")
    assert (report.period_start, report.period_end) == (
        monday.isoformat(),
        dates.add_days(monday, 6).isoformat(),
    )
    assert report.numbers == {
        "sessions": 3,
        "minutes": 36,
        "days": 3,
        "practice": 2,
        "review": 1,
        "help": 0,
        "diagnosis": 0,
        "items": 3,
        "solved": 2,
        "top_tier": 4,
        "reviews": 2,
        "reviews_passed": 1,
        "reviews_failed": 1,
        "mistakes_mastered": 0,
        "ups": 1,
        "downs": 0,
        "planned": 4,
        "planned_done": 3,
        "limit": 30,
        "longest": 18,
        "topics": 2,
    }
    # 全对的是稳，一次都没独立做出来的是不会；不稳的排在前面等着下周先练。
    assert [(row["kp_name"], row["status"], row["focus"]) for row in view["conclusions"]] == [
        ("分数运算", "mastered", False),
        ("一元一次方程的应用", "missing", True),
    ]
    assert view["conclusions"][0]["text"] == (
        "分数运算：稳。这一周做了 2 道题，独立做对 2 道，现在练第 4 档，从第 3 档升了上来"
    )
    assert view["conclusions"][1]["text"] == (
        "一元一次方程的应用：不会。这一周做了 1 道题，独立做对 0 道，现在练第 3 档"
    )
    assert view["conclusions"][0]["evidence"] == [
        {
            "kind": "session",
            "id": made["sessions"][0],
            "label": "周二的练习",
            "path": f"/practice/{made['sessions'][0]}",
        }
    ]
    assert view["conclusions"][1]["evidence"][0]["label"] == "周四的练习"
    end = dates.add_days(monday, 6)
    assert report.narrative == (
        f"{monday.month}月{monday.day}日到{end.month}月{end.day}日"
        "这一周练了 3 次，共 36 分钟，3 天。"
        "其中错题复习 1 次。做了 3 道题，独立做对 2 道，做对的题最高到第 4 档。"
        "复习了 2 道错题，过关 1 道。计划了 4 件，做完 3 件。升档降档：分数运算升档。"
        # 下周先练的就是结论里点名的那个：正文和“下周先练这几个”说的是同一份。
        "下周先练：一元一次方程的应用。"
    )


def test_a_topic_seen_only_in_a_diagnosis_is_judged_as_the_diagnosis_judged_it(container, house):
    monday = last_monday()
    with container.db.session() as db:
        session = ended(
            db, house, mode="diagnose", minutes=12, ended_at=at(dates.add_days(monday, TUE), 17)
        )
        graded(db, session, A1, 3, 1.0)
        partly = graded(db, session, A2, 3, 0.0)
        partly.grading = {
            **partly.grading,
            "result": {
                **partly.grading["result"],
                "steps": [{"index": 1, "student_text": "第一步", "is_correct": True, "issue": ""}],
            },
        }
        db.commit()
        student = db.get(Student, house)
        view = reports.view(db, weekly.build_week_report(db, student, monday))
    # 一道题就定：做对的是稳，不按练习里“两题全对才算稳”；做对一半的是不稳。
    # 两边说的是同一件事，不和补漏诊断报告打架。
    assert [(row["kp_name"], row["status"], row["focus"]) for row in view["conclusions"]] == [
        ("一元一次方程", "mastered", False),
        ("一元一次方程的应用", "shaky", True),
    ]
    assert view["conclusions"][0]["text"] == (
        "一元一次方程：稳。补漏诊断里做了一道题，自己做对了，现在练第 3 档"
    )
    assert view["conclusions"][0]["evidence"][0]["label"] == "周二的补漏诊断"


def test_a_week_with_nothing_in_it_gets_no_report_and_one_with_only_a_plan_says_so(
    container, house
):
    monday = last_monday()
    with container.db.session() as db:
        student = db.get(Student, house)
        assert weekly.build_week_report(db, student, dates.add_days(monday, -7)) is None
    _, row_id = draft_week(container, house, laid_out(monday), week_offset=1)
    # 那一周家长定了计划，可应用一次都没打开：没有逐日的计划，按周计划里的项数算。
    with container.db.session() as db:
        student = db.get(Student, house)
        as_drafted = weekly.build_week_report(db, student, monday)
        db.get(WeeklyPlan, row_id).status = WeeklyPlanStatus.CONFIRMED
        db.commit()
        report = weekly.build_week_report(db, student, monday)
    assert as_drafted is not None and as_drafted.numbers["planned"] == 0  # 没定的草案不算计划
    assert report is not None
    assert (report.numbers["sessions"], report.numbers["planned"]) == (0, 5)
    end = dates.add_days(monday, 6)
    assert report.narrative == (
        f"{monday.month}月{monday.day}日到{end.month}月{end.day}日"
        "这一周没有练习。计划了 5 件，都没有做。"
    )
    assert report.conclusions == []


def test_report_evidence_only_leads_to_the_students_own_records(container, house):
    made = fill_last_week(container, house)
    with container.db.session() as db:
        other = Student(name="陈溪", grade=7)
        db.add(other)
        db.commit()
        report = Report(
            student_id=other.id,
            kind="weekly",
            title="周报",
            conclusions=[
                {
                    "kp_id": B1,
                    "text": "分数运算：稳。",
                    "evidence": [
                        {"kind": "session", "id": made["sessions"][0], "label": "别人的练习"}
                    ],
                }
            ],
        )
        db.add(report)
        db.commit()
        view = reports.view(db, report)
    assert view["conclusions"][0]["evidence"][0].get("path") is None


# ---------- 记忆巩固 ----------


async def test_consolidation_merges_observations_and_retires_what_the_records_contradict(
    container, house
):
    with container.db.session() as db:
        other = Student(name="陈溪", grade=7)
        db.add(other)
        db.commit()
        first = note(db, house, MemoryKind.OBSERVATION, "做方程题时移项忘了变号", A1)
        second = note(db, house, MemoryKind.OBSERVATION, "移项变号这次又忘了", A1)
        general = note(db, house, MemoryKind.OBSERVATION, "喜欢先说思路再动笔", "", subject="math")
        way = note(db, house, MemoryKind.EXPLANATION, "用天平讲移项，他一下就懂了", A1)
        old = note(db, house, MemoryKind.CONCLUSION, "对一元一次方程还不熟", A1)
        foreign = note(db, other.id, MemoryKind.CONCLUSION, "另一个孩子的结论")
        ids = dict(first=first.id, second=second.id, general=general.id, old=old.id)
        other_id, foreign_id = other.id, foreign.id
    rig = Rig(
        container,
        [
            js(
                {
                    "conclusions": [
                        {
                            "text": "移项时容易忘变号，遇到方程先提醒他看符号",
                            "kp_id": A1,
                            "sources": [ids["first"], ids["second"]],
                        },
                        {"text": "习惯先说思路再动笔", "kp_id": "", "sources": [ids["general"]]},
                        {"text": "没有依据的一条", "kp_id": "", "sources": []},
                        {"text": "他太粗心了", "kp_id": "", "sources": [ids["general"]]},
                        {"text": "正确率有 80%", "kp_id": "", "sources": [ids["general"]]},
                    ],
                    "settled": [ids["old"], foreign_id],
                    "note": "这一周看清楚了：符号是他最容易漏的地方。",
                }
            )
        ],
    )
    monday = last_monday()
    with container.db.session() as db:
        row = await weekly.consolidate(rig.engine.runtime, house, monday, facts="这一周练了 1 次。")
        assert sorted(remembered(db, house, MemoryKind.CONCLUSION)) == sorted(
            ["习惯先说思路再动笔", "移项时容易忘变号，遇到方程先提醒他看符号"]
        )
        assert remembered(db, house, MemoryKind.OBSERVATION) == []  # 合并进去的收起来了
        assert remembered(db, house, MemoryKind.EXPLANATION) == ["用天平讲移项，他一下就懂了"]
        assert remembered(db, other_id, MemoryKind.CONCLUSION) == ["另一个孩子的结论"]  # 别人的不动
    assert row.merged == 3
    assert [(entry["kind"], entry.get("kp_id")) for entry in row.notes] == [
        ("summary", None),
        ("conclusion", A1),
        ("conclusion", ""),
        ("retired", A1),
    ]
    assert weekly.summary_of(row) == "这一周看清楚了：符号是他最容易漏的地方。"
    # 收起来的都写明原因；并进去的指向并进了哪一条。家长看得到，能恢复。
    with container.db.session() as db:
        gone = db.get(MemoryItem, ids["first"])
        kept = remembered(db, house, MemoryKind.CONCLUSION)
        assert gone.hidden_why.startswith("已经并进长期结论：移项时容易忘变号")
        assert db.get(MemoryItem, gone.superseded_by).text in kept
        assert "推翻" in db.get(MemoryItem, ids["old"]).hidden_why
        assert all(entry["subject"] == "math" for entry in row.notes if entry["kind"] != "summary")
    assert [change.rule for change in rig.log.entries[0].changes] == [
        "no_source",
        "judgement",
        "model_number",
        "not_own",
    ]
    # 记忆管理员看到的：观察带着编号和知识点，旧结论也带着编号，还有这一周的数字。
    shown = text_of(rig.seen[0][-1])
    assert f"- [{ids['first']}] （一元一次方程）做方程题时移项忘了变号" in shown
    assert f"- [{ids['old']}] （一元一次方程）对一元一次方程还不熟" in shown
    assert "这一周练了 1 次。" in shown
    assert str(way.id) not in shown  # 有效讲法不拿去合并
    # 做过一次就不再做，也不再调模型。
    again = await weekly.consolidate(rig.engine.runtime, house, monday, facts="")
    assert again.id == row.id and len(rig.seen) == 1


async def test_each_subject_is_consolidated_on_its_own(container, house):
    """数学的观察和物理的观察不放进同一个请求；提炼出来的结论各归各的科。"""
    with container.db.session() as db:
        math_note = note(db, house, MemoryKind.OBSERVATION, "做方程题时移项忘了变号", A1)
        physics_note = note(
            db, house, MemoryKind.OBSERVATION, "受力分析常漏掉摩擦力", "", subject="physics"
        )
        ids = (math_note.id, physics_note.id)
    rig = Rig(
        container,
        [
            js(
                {
                    "conclusions": [{"text": "移项时容易忘变号", "sources": [ids[0]]}],
                    "note": "数学：符号是他最容易漏的地方。",
                }
            ),
            js(
                {
                    "conclusions": [
                        {"text": "受力分析常漏摩擦力，先让他把接触面找一遍", "sources": [ids[1]]}
                    ],
                    "note": "物理：画受力图前先列接触面。",
                }
            ),
        ],
    )
    row = await weekly.consolidate(
        rig.engine.runtime, house, last_monday(), facts="这一周练了一次。"
    )
    with container.db.session() as db:
        found = {
            item.text: item
            for item in memory.visible(db, student_id=house, kinds=[MemoryKind.CONCLUSION])
        }
        assert found["移项时容易忘变号"].subject == "math"
        assert found["受力分析常漏摩擦力，先让他把接触面找一遍"].subject == "physics"
    assert len(rig.seen) == 2
    assert f"[{ids[1]}]" not in text_of(rig.seen[0][-1])
    assert f"[{ids[0]}]" not in text_of(rig.seen[1][-1])
    assert [entry["subject"] for entry in row.notes if entry["kind"] != "summary"] == [
        "math",
        "physics",
    ]
    assert weekly.summary_of(row) == "数学：符号是他最容易漏的地方。\n物理：画受力图前先列接触面。"


async def test_when_the_memory_keeper_does_not_answer_the_observations_stay(container, house):
    rig = Rig(container, [], errors=[LLMError("接口不通")])
    with container.db.session() as db:
        note(db, house, MemoryKind.OBSERVATION, "做方程题时移项忘了变号", A1)
    row = await weekly.consolidate(rig.engine.runtime, house, last_monday(), facts="")
    with container.db.session() as db:
        assert remembered(db, house, MemoryKind.OBSERVATION) == ["做方程题时移项忘了变号"]
        assert remembered(db, house, MemoryKind.CONCLUSION) == []
    assert (row.merged, row.notes) == (0, [])
    assert rig.log.entries[0].changes[0].rule == "fallback"


async def test_with_nothing_to_merge_the_model_is_not_called(container, house):
    rig = Rig(container, [])
    with container.db.session() as db:
        note(db, house, MemoryKind.EXPLANATION, "用天平讲移项")
    row = await weekly.consolidate(rig.engine.runtime, house, last_monday(), facts="")
    assert (row.merged, row.notes) == (0, [])
    assert rig.seen == []


async def test_one_subject_never_touches_what_is_known_about_the_whole_child(container, house):
    """不分科的长期结论不塞给每一科：不会被某一科的记录推翻，也不会收了两回。"""
    with container.db.session() as db:
        math_note = note(db, house, MemoryKind.OBSERVATION, "做方程题时移项忘了变号", A1)
        physics_note = note(
            db, house, MemoryKind.OBSERVATION, "受力分析常漏掉摩擦力", "", subject="physics"
        )
        shared = note(db, house, MemoryKind.CONCLUSION, "做事求快，常常不回头检查")
        ids = (math_note.id, physics_note.id, shared.id)
    rig = Rig(
        container,
        [
            js({"conclusions": [], "settled": [ids[2]], "note": "数学看完了。"}),
            js({"conclusions": [], "settled": [ids[2]], "note": "物理看完了。"}),
        ],
    )
    row = await weekly.consolidate(rig.engine.runtime, house, last_monday(), facts="")
    # 两轮里模型都没见到它；剧本硬要收，守卫也不认。
    shown = [text_of(rig.seen[0][-1]), text_of(rig.seen[1][-1])]
    assert f"[{ids[2]}]" not in shown[0] and f"[{ids[2]}]" not in shown[1]
    assert f"[{ids[0]}]" in shown[0] and f"[{ids[1]}]" in shown[1]
    assert [entry.changes[-1].rule for entry in rig.log.entries] == ["not_own", "not_own"]
    assert [entry["kind"] for entry in row.notes] == ["summary"]
    with container.db.session() as db:
        kept = db.get(MemoryItem, ids[2])
        assert (kept.hidden_at, kept.hidden_why) == (None, "")


class PoolWatch(ScriptedProvider):
    """等模型回话的那一刻，记下连接池借出去几条。"""

    def __init__(self, replies: list[str], pool) -> None:
        super().__init__(replies)
        self.pool = pool
        self.held = 0
        self.calls = 0

    async def chat(self, messages, **options):
        self.calls += 1
        self.held = max(self.held, self.pool.checkedout())
        return await super().chat(messages, **options)


async def test_waiting_for_the_memory_keeper_holds_no_database_connection(container, house):
    """收周账、做巩固要等模型：这期间一条数据库连接也不占（以前整个过程抱着一个会话）。"""
    monday = last_monday()
    _, row_id = draft_week(container, house, laid_out(monday), week_offset=1)
    with container.db.session() as db:
        db.get(WeeklyPlan, row_id).status = WeeklyPlanStatus.CONFIRMED
        db.commit()
    fill_last_week(container, house)
    with container.db.session() as db:
        note(db, house, MemoryKind.OBSERVATION, "分数运算做得顺", B1)
    watching = PoolWatch(
        [js({"conclusions": [], "settled": [], "note": "这一周很稳。"})], container.db.engine.pool
    )
    rig = Rig(container, [], provider=watching)
    assert set(await weekly.close_week(rig.engine.runtime, house, monday)) == {"report"}
    assert watching.calls == 1
    assert watching.held == 0, f"等模型的时候，连接池里借出去 {watching.held} 条"
    with container.db.session() as db:
        assert weekly.summary_of(weekly.consolidation_of(db, house, monday)) == "这一周很稳。"


# ---------- 收账和开机补跑 ----------


async def test_closing_a_week_writes_the_report_consolidates_and_closes_the_plan(container, house):
    monday = last_monday()
    _, row_id = draft_week(container, house, laid_out(monday), week_offset=1)
    with container.db.session() as db:
        db.get(WeeklyPlan, row_id).status = WeeklyPlanStatus.CONFIRMED
        db.commit()
    fill_last_week(container, house)
    with container.db.session() as db:
        note(db, house, MemoryKind.OBSERVATION, "分数运算做得顺", B1)
    rig = Rig(container, [js({"conclusions": [], "settled": [], "note": "这一周很稳。"})])
    result = await weekly.close_week(rig.engine.runtime, house, monday)
    assert set(result) == {"report"}
    with container.db.session() as db:
        report = planning.week_report(db, house, monday)
        plan = db.get(WeeklyPlan, row_id)
        assert report is not None and report.id == result["report"]
        assert report.narrative.endswith("教练这一周新记住的：这一周很稳。")
        assert (plan.status, plan.closed_at is not None) == (WeeklyPlanStatus.CLOSED, True)
        assert weekly.consolidation_of(db, house, monday) is not None
        assert weekly.pending_close(db, house, monday) is False
    # 再收一次不重做：还是那一份周报、那一次巩固。
    assert await weekly.close_week(rig.engine.runtime, house, monday) == {
        "report": result["report"]
    }
    with container.db.session() as db:
        assert db.scalar(select(func.count()).select_from(Report)) == 1
        assert db.scalar(select(func.count()).select_from(Consolidation)) == 1
    assert len(rig.seen) == 1


async def test_a_week_where_nothing_happened_is_left_alone(container, house):
    rig = Rig(container, [])
    assert (
        await weekly.close_week(rig.engine.runtime, house, dates.add_days(last_monday(), -7)) == {}
    )
    with container.db.session() as db:
        assert db.scalars(select(Report)).all() == []
        assert db.scalars(select(Consolidation)).all() == []
    assert rig.seen == []


async def test_at_startup_missed_weeks_are_closed_in_the_background(container, house):
    monday = last_monday()
    for back in (1, 2):
        start = dates.add_days(monday, -7 * (back - 1))
        draft_week(container, house, laid_out(start), week_offset=back)
    rig = Rig(container, [NO_MERGE])
    with container.db.session() as db:
        done = weekly.catch_up(db, lambda: rig.engine)
        # 先收最近的那一周，再收更早的。
        assert [day for _, day in done["weeks"]] == [
            monday.isoformat(),
            dates.add_days(monday, -7).isoformat(),
        ]
        assert len(done["planned"]) == 1  # 今天的每日计划也排上了
    await asyncio.gather(*list(rig.engine._tasks))
    with container.db.session() as db:
        reports_made = db.scalars(select(Report).where(Report.kind == "weekly")).all()
        assert sorted(report.period_start for report in reports_made) == sorted(
            [monday.isoformat(), dates.add_days(monday, -7).isoformat()]
        )
        assert db.scalar(select(func.count()).select_from(Consolidation)) == 2
        assert weekly.pending_weeks(db) == []  # 收完了，下次开机不再补

    def never():
        raise AssertionError("没有要补的周账，不该去建引擎")

    with container.db.session() as db:
        assert weekly.catch_up(db, never)["weeks"] == []


# ---------- 接口 ----------


def test_the_week_plan_is_discussed_adjusted_and_confirmed_over_http(app: App):
    child = app.child("陈舟", grade=7)
    other = app.child("陈溪")
    first = app.client.get("/api/weeks", params={"student_id": child["id"]})
    assert first.status_code == 200, first.text
    week = first.json()
    assert (week["status"], week["can_talk"], len(week["days"])) == ("draft", True, 7)
    assert week["topics"] == []  # 还没说学校讲到哪了
    assert app.client.get("/api/weeks", params={"student_id": 9999}).status_code == 404

    app.script(NOTHING)
    talked = app.client.post(f"/api/weeks/{week['id']}/talk", json={"text": "这周怎么练？"})
    assert talked.status_code == 200, talked.text
    assert talked.json()["reply"] == {"reply": "嗯，周六见。", "notes": [], "refused": []}
    assert [(entry["who"], entry["text"]) for entry in talked.json()["talk"]] == [
        ("student", "这周怎么练？"),
        ("coach", "嗯，周六见。"),
    ]
    assert app.client.post(f"/api/weeks/{week['id']}/talk", json={"text": "  "}).status_code == 422

    # 另一个孩子的计划：等于不存在。
    assert (
        app.client.get("/api/weeks", params={"student_id": other["id"]}).json()["id"] != week["id"]
    )
    for path in ("confirm", "reopen"):
        refused = app.client.post(
            f"/api/weeks/{week['id']}/{path}", params={"student_id": other["id"]}
        )
        assert refused.status_code == 404
    assert (
        app.client.post(
            f"/api/weeks/{week['id']}/adjust",
            params={"student_id": other["id"]},
            json={"changes": [{"op": "skip", "day": "周一", "kp_id": "M6-0101"}]},
        ).status_code
        == 404
    )

    confirmed = app.client.post(
        f"/api/weeks/{week['id']}/confirm",
        params={"student_id": child["id"]},
        json={"note": "可以"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["status"], confirmed.json()["parent_note"]) == ("confirmed", "可以")
    # 家长定了：孩子不能再商量，也不能再定一次。
    locked = app.client.post(f"/api/weeks/{week['id']}/talk", json={"text": "再改改"})
    assert locked.status_code == 409 and "家长已经定了" in locked.json()["detail"]
    assert (
        app.client.post(
            f"/api/weeks/{week['id']}/confirm", params={"student_id": child["id"]}, json={}
        ).status_code
        == 409
    )
    reopened = app.client.post(
        f"/api/weeks/{week['id']}/reopen", params={"student_id": child["id"]}
    )
    assert reopened.status_code == 200 and reopened.json()["status"] == "draft"
    # 家长直接改：没说学校讲到哪了，加不了练习，话里说清楚。
    changed = app.client.post(
        f"/api/weeks/{week['id']}/adjust",
        params={"student_id": child["id"]},
        json={"changes": [{"op": "add", "day": dates.today().isoformat(), "kp_id": "M6-0101"}]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["talk"][-1] == {
        "who": "parent",
        "notes": [],
        "refused": ["还不知道学校讲到哪了，先请家长标一下，才能加练习"],
    }
    # 过去的周只看，不新建。
    past = app.client.get(
        "/api/weeks", params={"student_id": child["id"], "week_start": last_monday().isoformat()}
    )
    assert past.status_code == 404
    bad = app.client.get("/api/weeks", params={"student_id": child["id"], "week_start": "x"})
    assert bad.status_code == 422


def test_a_past_week_whose_report_is_not_written_is_closed_in_the_background(app: App):
    """这个接口要往后台放任务，得跑在事件循环上：写成同步接口的话，那一页会直接打不开。"""
    child = app.child("陈舟")
    last = last_monday()
    with app.container.db.session() as db:
        planning.ensure_week(db, db.get(Student, child["id"]), last)  # 那一周排过计划
    page = app.client.get(
        "/api/weeks", params={"student_id": child["id"], "week_start": last.isoformat()}
    )
    assert page.status_code == 200, page.text
    report = None
    until = time.monotonic() + 6
    while time.monotonic() < until and report is None:
        with app.container.db.session() as db:
            report = planning.week_report(db, child["id"], last)
        if report is None:
            time.sleep(0.02)
    assert report is not None and report.kind == "weekly"
