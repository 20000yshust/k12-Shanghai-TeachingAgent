# 作者: Niles Yang，商用必究
"""月报：一个月过完了，教练写给孩子自己的一封长信。

账由代码从这个月的记录里数出来；信由教练照账写，每一条都要过得了关：不报数字、说事不说人、
对得回账上的一件事。教练没写出来就照账拼一封。模型按剧本来。
"""

from __future__ import annotations

import asyncio
import time
from datetime import date

from sqlalchemy import select

from app.agents.schemas import MonthlyLetter
from app.db.models import ExploreTopic, Report, ReportKind
from app.harness import guards, monthly, reports
from tests import test_planning as base
from tests.test_api_practice import App
from tests.test_engine import Rig, js
from tests.test_planning import A1, A2, diagnosed, ended
from tests.test_weekly import at, graded

# 夹具从 test_planning 借来：那一套知识点和一个七年级的孩子。
house, app = base.house, base.app

WONDERED = "为什么零不能当除数？"


def letter(**over) -> str:
    """教练照账写的一封：每一条都对得回账上的一件事。"""
    return js(
        {
            "opening": "小舟，这个月你一次次坐下来把题做完，问的问题也多了。",
            "proud": [
                "一元一次方程你练稳了，后来再见到它不慌了。",
                "你把错题本里的题一道一道清掉了。",
            ],
            "grew": ["一元一次方程从不会到会。", "一元一次方程的应用，你肯自己先试一遍了。"],
            "still": ["一元一次方程的应用还没站稳，下个月接着来。"],
            "curious": [f"你问过“{WONDERED}”，这个问题问得好，可以接着想除法和乘法的关系。"],
            "next_month": ["把一元一次方程的应用再练几道。"],
            "closing": "下个月见。",
            **over,
        }
    )


def spent(container, student_id: int, *, month: int = 0) -> date:
    """上个月（往前数第 month 个月）练了两天：一元一次方程两次全对，方程的应用一次没做出来，
    还探索过一个问题。返回那个月的一号。"""
    start = monthly.earlier_months()[month]
    with container.db.session() as db:
        for day_number, kp_id, score in ((15, A1, 1.0), (15, A1, 1.0), (16, A2, 0.0)):
            day = date(start.year, start.month, day_number)
            session = ended(db, student_id, kp_id=kp_id, minutes=15, ended_at=at(day, 10))
            graded(db, session, kp_id, 3, score)
        db.add(
            ExploreTopic(
                student_id=student_id,
                subject="math",
                question=WONDERED,
                kp_ids=[A1],
                created_at=at(date(start.year, start.month, 15), 11),
            )
        )
        db.commit()
    return start


def view_of(container, report_id: int) -> dict:
    with container.db.session() as db:
        return reports.view(db, db.get(Report, report_id))


# ---------- 日子 ----------


def test_the_months_that_are_over_are_listed_newest_first_across_the_year_boundary():
    assert monthly.earlier_months(date(2027, 1, 15)) == [date(2026, 12, 1), date(2026, 11, 1)]
    assert monthly.earlier_months(date(2027, 3, 1), back=1) == [date(2027, 2, 1)]
    assert monthly.month_end(date(2027, 2, 1)) == date(2027, 2, 28)
    assert monthly.month_end(date(2028, 2, 1)) == date(2028, 2, 29)
    assert monthly.month_end(date(2027, 12, 1)) == date(2027, 12, 31)
    assert len(monthly.month_days(date(2027, 1, 1))) == 31
    assert monthly.longest_run([date(2027, 1, 3), date(2027, 1, 4), date(2027, 1, 7)]) == 2
    assert monthly.longest_run([]) == 0


# ---------- 账和信 ----------


async def test_the_month_is_counted_and_the_coach_writes_a_letter_to_the_child(
    container, house, saturday
):
    start = spent(container, house)
    rig = Rig(container, [letter()])
    done = await monthly.close_month(rig.engine.runtime, house, start)
    assert done["report"]
    report = view_of(container, done["report"])
    assert (report["kind"], report["kind_word"], report["title"]) == ("monthly", "月报", "月报")
    assert (report["period_start"], report["period_end"]) == (
        start.isoformat(),
        monthly.month_end(start).isoformat(),
    )
    numbers = report["numbers"]
    assert (numbers["sessions"], numbers["minutes"], numbers["days"]) == (3, 45, 2)
    assert (numbers["items"], numbers["solved"], numbers["topics"]) == (3, 2, 2)
    assert (numbers["mastered"], numbers["missing"], numbers["questions"], numbers["streak"]) == (
        1,
        1,
        1,
        2,
    )
    # 信原样存着：开头、几节小标题、一条一行、结尾。
    lines = report["narrative"].split("\n")
    assert lines[0] == "小舟，这个月你一次次坐下来把题做完，问的问题也多了。"  # 信里教练叫他小舟
    assert lines[2] == "这个月最值得说的：" and lines[3].startswith("· 一元一次方程你练稳了")
    assert "你这个月问过的：\n· " + f"你问过“{WONDERED}”" in report["narrative"]
    assert lines[-1] == "下个月见。"
    assert monthly.PLAIN_NOTE not in report["narrative"]
    # 每一条结论都指向那几次练习；一个月里有好几个周几，名字带上几月几日。没站稳的下个月先练。
    by_kp = {row["kp_id"]: row for row in report["conclusions"]}
    assert (by_kp[A1]["status"], by_kp[A1]["focus"], len(by_kp[A1]["evidence"])) == (
        "mastered",
        False,
        2,
    )
    label = by_kp[A1]["evidence"][0]["label"]
    assert f"{start.month}月15日" in label and label.endswith("的练习")
    assert "这个月做了 2 道题，独立做对 2 道" in by_kp[A1]["text"]
    assert (by_kp[A2]["status"], by_kp[A2]["focus"]) == ("missing", True)
    # 教练拿到的是这个月的账：写给孩子的，数字都在账上。
    system, content = rig.seen[0][0]["content"], rig.seen[0][-1]["content"]
    assert "给陈舟写一封信" in system and "信是写给他的，不是写给家长的" in system
    assert "## 这个月的账" in content and "练了 3 次，共 45 分钟，2 天。" in content
    assert f"- {WONDERED}" in content and "下个月先练的\n一元一次方程的应用" in content
    assert rig.roles() == ["教练"] and rig.log.entries[0].purpose == "lettering"
    # 写过了就不再写。
    again = await monthly.close_month(rig.engine.runtime, house, start)
    assert again == {"report": done["report"]} and len(rig.seen) == 1


async def test_a_line_of_the_letter_that_does_not_hold_up_is_left_out(container, house, saturday):
    start = spent(container, house)
    rig = Rig(
        container,
        [
            letter(
                opening="这个月你练了 3 次。",
                proud=[
                    "一元一次方程你练了 12 道。",  # 报数字
                    "你真聪明。",  # 评语
                    "二次函数你练稳了。",  # 账上没有这个知识点
                    "一元一次方程这个月你自己想出来了。",
                ],
                curious=["你问过“宇宙外面是什么”。"],  # 账上没问过
                closing="",
            )
        ],
    )
    done = await monthly.close_month(rig.engine.runtime, house, start)
    report = view_of(container, done["report"])
    narrative = report["narrative"]
    # 留下的只有对得上账的那一条。
    assert narrative.count("· 一元一次方程这个月你自己想出来了。") == 1
    for gone in ("12 道", "聪明", "二次函数", "宇宙外面"):
        assert gone not in narrative, gone
    # 这一段教练一条都没留下来：换成照账拼的那一段，说的是账上真问过的那件事。
    assert f"你这个月问过的：\n· 你问过“{WONDERED}”。" in narrative
    # 开头、结尾留不下来的，用照账拼的那两句。
    assert narrative.split("\n")[0] == (
        f"陈舟，{start.month} 月你练了 2 天，共 45 分钟。有几件事我想说给你听。"
    )
    assert narrative.endswith("下个月见。——教练")
    assert monthly.PLAIN_NOTE not in narrative
    reasons = [change.rule for change in rig.log.entries[0].changes]
    assert reasons.count("letter_number") == 2 and reasons.count("judgement") == 1
    assert reasons.count("letter_unfounded") == 2


async def test_when_nothing_the_coach_wrote_holds_up_the_letter_is_filled_from_the_records(
    container, house, saturday
):
    start = spent(container, house)
    rig = Rig(
        container,
        [
            letter(
                opening="这个月你练了 3 次。",  # 报数字
                closing="",
                proud=["二次函数你练稳了。"],  # 账上没有这个知识点
                grew=[],
                still=[],
                curious=[],
                next_month=[],
            )
        ],
    )
    done = await monthly.close_month(rig.engine.runtime, house, start)
    report = view_of(container, done["report"])
    narrative = report["narrative"]
    # 教练写的没有一句留得下来：每一段都换成照账拼的，信的最后写明。
    assert "二次函数" not in narrative and "练了 3 次" not in narrative
    assert "· 一元一次方程这个月你练稳了。" in narrative
    assert "· 把一元一次方程的应用再练几道" in narrative
    assert narrative.endswith(monthly.PLAIN_NOTE)


async def test_when_the_coach_cannot_write_it_the_letter_is_put_together_from_the_records(
    container, house, saturday
):
    start = spent(container, house)
    rig = Rig(container, [""])
    done = await monthly.close_month(rig.engine.runtime, house, start)
    report = view_of(container, done["report"])
    narrative = report["narrative"]
    assert monthly.PLAIN_NOTE in narrative
    assert narrative.startswith(f"陈舟，{start.month} 月你练了 2 天，共 45 分钟。")
    assert "· 一元一次方程这个月你练稳了。" in narrative
    assert f"· 你问过“{WONDERED}”。" in narrative
    assert "· 一元一次方程的应用还没站稳，下个月接着练。" in narrative
    assert "· 把一元一次方程的应用再练几道" in narrative


async def test_a_month_with_nothing_in_it_gets_no_letter(container, house, saturday):
    diagnosed(container, house)
    start = monthly.earlier_months()[0]
    rig = Rig(container, [letter()])
    assert await monthly.close_month(rig.engine.runtime, house, start) == {}
    assert rig.seen == []
    with container.db.session() as db:
        assert monthly.pending_months(db) == []


def test_the_letter_guard_cuts_long_lines_and_keeps_only_so_many():
    names = {"M7-0101": "一元一次方程"}
    long = "一元一次方程" + "你练得很稳" * 30
    proposal = MonthlyLetter(
        opening="",
        proud=[long] + [f"一元一次方程第{word}回是自己想出来的" for word in "一二三四五"],
        grew=[],
        still=[],
        curious=[],
        next_month=[],
        closing="",
    )
    final, changes = guards.check_letter(proposal, names=names)
    assert len(final.proud) == guards.LETTER_MOST["proud"]
    # 太长的截短；这一段写多了，只留前几条。
    assert final.proud[0].endswith("…") and len(final.proud[0]) == guards.LETTER_LINE + 1
    assert final.proud[1:] == [f"一元一次方程第{word}回是自己想出来的" for word in "一二三"]
    assert {change.rule for change in changes} == {"letter_long", "letter_too_many"}
    # 问过的事：照着问法引的、只引了前半句的，都算对得上。
    kept, changes = guards.check_letter(
        MonthlyLetter(curious=["你问过“为什么零不能当除数”，想得深。"], opening="", closing=""),
        names={},
        wondered=["为什么零不能当除数？"],
    )
    assert kept.curious == ["你问过“为什么零不能当除数”，想得深。"] and changes == []


# ---------- 什么时候写 ----------


async def test_a_month_that_is_over_is_made_up_when_the_app_opens(container, house, saturday):
    start = spent(container, house)
    rig = Rig(container, [letter()])
    with container.db.session() as db:
        assert monthly.pending_months(db) == [(house, start)]
        made = monthly.catch_up(db, lambda: rig.engine)
    assert made == {"months": [(house, start.isoformat())]}
    await asyncio.gather(*list(rig.engine._tasks))
    with container.db.session() as db:
        assert monthly.pending_months(db) == []
        report = db.get(Report, monthly.month_report(db, house, start).id)
    assert report.kind == ReportKind.MONTHLY
    # 没有要补的，不去建引擎。
    with container.db.session() as db:
        assert monthly.catch_up(db, None) == {"months": []}


def test_only_the_month_just_over_is_pointed_to_on_the_today_page(container, house):
    with container.db.session() as db:
        db.add_all(
            [
                Report(
                    student_id=house,
                    kind=ReportKind.MONTHLY,
                    subject="all",
                    title="月报",
                    period_start="2026-11-01",
                    period_end="2026-11-30",
                ),
            ]
        )
        db.commit()
    with container.db.session() as db:
        report = db.scalar(select(Report).where(Report.student_id == house))
        shown = monthly.latest_letter(db, house, within_days=10000)
        assert (shown["id"], shown["period_end"]) == (report.id, "2026-11-30")
        # 过去太久的不再提醒。
        assert monthly.latest_letter(db, house, within_days=10) is None


def test_a_letter_is_written_when_the_reports_are_opened(tmp_path):
    application = App(tmp_path)
    child = application.child("陈舟", nickname="小舟")
    start = spent(application.container, child["id"])
    application.script(letter())
    # 打开报告那一页：月报还没写，先放后台去写；这一下还看不到。
    listed = application.client.get("/api/reports", params={"student_id": child["id"]}).json()
    assert [row["kind"] for row in listed if row["kind"] == "monthly"] == []
    until = time.time() + 6
    rows: list[dict] = []
    while time.time() < until:
        rows = application.client.get("/api/reports", params={"student_id": child["id"]}).json()
        if any(row["kind"] == "monthly" for row in rows):
            break
        time.sleep(0.05)
    month = next((row for row in rows if row["kind"] == "monthly"), None)
    assert month is not None, rows
    assert (month["kind_word"], month["title"], month["period_start"]) == (
        "月报",
        "月报",
        start.isoformat(),
    )
    full = application.client.get(f"/api/reports/{month['id']}").json()
    assert full["narrative"].startswith("小舟，这个月你一次次坐下来把题做完")
    assert full["numbers"]["sessions"] == 3
    # 今日页最上面给个入口。
    today = application.client.get(f"/api/students/{child['id']}/today").json()
    assert today["letter"] == {
        "id": month["id"],
        "period_start": start.isoformat(),
        "period_end": monthly.month_end(start).isoformat(),
    }
    application.close()
