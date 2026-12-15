# 作者: Niles Yang，商用必究
"""日期：一律按这台电脑所在的时区算"今天""这一周"。

整个应用只认这里的一个时钟：今天是几号、现在几点、写进数据库的时间戳（app.llm.usage.utcnow）
都从这里拿。测试把它换成一个固定的时刻，排计划用的日期和记录的时间就在同一个时刻上。

数据库里的时间戳是不带时区的 UTC。但"今天练了多久""哪天到期""这一周"要按本地日期算，
不然早上八点以前都算前一天。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone


def _system_clock() -> datetime:
    return datetime.now(UTC)


_clock: Callable[[], datetime] = _system_clock


def local_now() -> datetime:
    return _clock().astimezone()


def today() -> date:
    return local_now().date()


def now_utc() -> datetime:
    """和数据库里存的时间戳同一个口径：不带时区的 UTC。"""
    return _clock().replace(tzinfo=None)


def local_day(stamp: datetime) -> date:
    """数据库里的一个时刻（不带时区的 UTC）是本地的哪一天。"""
    return stamp.replace(tzinfo=UTC).astimezone().date()


def parse(text: str) -> date:
    return date.fromisoformat(text)


def add_days(day: date, days: int) -> date:
    return day + timedelta(days=days)


def week_start(day: date) -> date:
    """这一天所在的那一周的周一。"""
    return day - timedelta(days=day.weekday())


def bounds_utc(day: date) -> tuple[datetime, datetime]:
    """本地日期 day 这一天的起点和终点，换成不带时区的 UTC，用来和数据库里的时间戳比。"""
    zone: timezone = local_now().tzinfo
    start = datetime(day.year, day.month, day.day, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
    end = (
        datetime(*(add_days(day, 1)).timetuple()[:3], tzinfo=zone)
        .astimezone(UTC)
        .replace(tzinfo=None)
    )
    return start, end
