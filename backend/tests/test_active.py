# 作者: Niles Yang，商用必究
"""有效作答时长：只在孩子真在练的那几段里计时。"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.db.models import PracticeSession, SessionStatus
from app.harness import active

START = datetime(2026, 12, 14, 19, 0, 0)


def fresh() -> PracticeSession:
    """一行还没存进数据库的练习：一秒都没记过，这一段也还没起头。"""
    row = PracticeSession(status=SessionStatus.ACTIVE)
    row.active_seconds, row.active_since = 0, None
    return row


def test_signs_that_come_too_close_together_do_not_write():
    """界面隔一两秒取一次状态：才过几秒的不用记，这一段照旧从上一回记下的那一刻起算。"""
    row = fresh()
    active.tick(row, now=START)
    soon = START + timedelta(seconds=active.STEP_SECONDS - 1)
    assert active.tick(row, now=soon) == active.STEP_SECONDS - 1
    assert row.active_since == START and row.active_seconds == 0
    # 报“走了”不省：什么时候都得把这一段收掉。
    assert active.tick(row, active=False, now=soon + timedelta(seconds=1)) == active.STEP_SECONDS
    assert row.active_since is None and row.active_seconds == active.STEP_SECONDS


def test_time_passing_between_two_signs_of_life_counts():
    """两声“还在”之间不超过十分钟的，这一段算练了。"""
    row = fresh()
    assert active.tick(row, now=START) == 0
    assert active.tick(row, now=START + timedelta(minutes=4)) == 4 * 60
    assert active.tick(row, now=START + timedelta(minutes=4, seconds=30)) == 270
    # 这一段还没记上的也算：界面上看到的时长一直在往前走。
    assert active.elapsed(row, now=START + timedelta(minutes=6)) == 6 * 60


def test_a_long_gap_is_not_practising():
    """走开得太久（睡着、过夜）：隔着的这一大截不算，从回来的时候重新起一段。"""
    row = fresh()
    active.tick(row, now=START)
    active.tick(row, now=START + timedelta(minutes=5))
    next_day = START + timedelta(hours=15)
    assert active.tick(row, now=next_day) == 5 * 60
    assert active.tick(row, now=next_day + timedelta(minutes=5)) == 10 * 60
    # 刚好十分钟还算连着；多一秒就不算。
    row = fresh()
    active.tick(row, now=START)
    limit = active.IDLE_SECONDS
    assert active.tick(row, now=START + timedelta(seconds=limit)) == limit
    active.tick(row, now=START + timedelta(seconds=limit))
    assert active.tick(row, now=START + timedelta(seconds=2 * limit + 1)) == limit


def test_leaving_the_page_ends_the_stretch():
    """页面切到后台报一声“走了”：之后的时间不算，回来重新起一段。"""
    row = fresh()
    active.tick(row, now=START)
    assert active.tick(row, active=False, now=START + timedelta(minutes=3)) == 3 * 60
    # 走了三分钟又回来：这三分钟不算。报过“走了”的，和隔得久不久没关系。
    assert active.tick(row, now=START + timedelta(minutes=6)) == 3 * 60
    assert active.tick(row, now=START + timedelta(minutes=7)) == 4 * 60


def test_closing_writes_the_total_the_reports_read():
    """练习结束：最后一段记上，总数写进 elapsed_seconds。一次都没报过的就是 0。"""
    row = fresh()
    active.tick(row, now=START)
    active.tick(row, now=START + timedelta(minutes=2))
    assert active.close(row, now=START + timedelta(minutes=2, seconds=40)) == 160
    assert (row.active_since, row.elapsed_seconds) == (None, 160)
    # 结束以后再看，不会再往上走。
    row.status = SessionStatus.ENDED
    assert active.elapsed(row, now=START + timedelta(hours=1)) == 160
    never = fresh()
    never.created_at = START
    assert active.close(never, now=START + timedelta(hours=9)) == 0
