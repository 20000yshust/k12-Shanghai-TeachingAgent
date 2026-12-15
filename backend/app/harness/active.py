# 作者: Niles Yang，商用必究
"""有效作答时长：孩子真在练的那些时间才算，走开的、过夜的都不算。

一段一段地记。练习页开着、人在的时候，界面隔几秒钟报一声“还在”（见 routers.practice 的 presence）；
孩子每做一个动作也算一声。两声之间不超过 IDLE_SECONDS 的，这一段算练了；超过的，中间那一大截不算，
从下一声重新起一段。页面切到后台、离开练习页，界面报一声“走了”：到这一声为止的算上，这一段结束，
回来再重新起。

“人在”界面自己判断（frontend 的 useSession）：十分钟没有鼠标、键盘、触屏、滚轮的动静，就当人走开了，
报一声“走了”，之后只取状态、不再报“还在”，一有动静再接着报。等模型回话的时候（出题、批改）不算走开。
不多这一道，页面亮着人去睡觉，会一整夜都算成在练，练习也永远不会被当成“离开太久”去收尾。

所以电脑睡着了、浏览器被关了、界面没来得及报“走了”，都不会把空档算进去：最多多算 IDLE_SECONDS。
一次都没报过的（脚本、测试、还没换新的旧界面）就是 0 秒。

以前的记法是“从开练到结束过了多久”：开着页面去睡一觉，一晚上都算成在练。
"""

from __future__ import annotations

from datetime import datetime

from app.db.models import PracticeSession, SessionStatus
from app.llm.usage import utcnow

IDLE_SECONDS = 10 * 60
# 报“还在”报得比这还密的（界面隔一两秒取一次状态）不写库：这一段照旧从上一回记下的那一刻起算。
STEP_SECONDS = 5


def _span(since: datetime, now: datetime) -> int:
    """从 since 到 now 这一截算不算练了：算的话是多少秒，不算就是 0。"""
    gap = (now - since).total_seconds()
    return int(gap) if 0 < gap <= IDLE_SECONDS else 0


def tick(practice: PracticeSession, *, active: bool = True, now: datetime | None = None) -> int:
    """报一声，返回到现在为止练了多少秒。

    active 是假是界面报“走了”：到这一刻为止的那一段算上，这一段结束。没报“走了”就走了的，
    下回来算的时候中间隔得太久，自己也不算。
    """
    now = now or utcnow()
    since = practice.active_since
    if active and since is not None and (now - since).total_seconds() < STEP_SECONDS:
        return elapsed(practice, now)  # 才过了几秒：不用记，这一段接着算
    if since is not None:
        practice.active_seconds = (practice.active_seconds or 0) + _span(since, now)
    practice.active_since = now if active else None
    return elapsed(practice, now)


def elapsed(practice: PracticeSession, now: datetime | None = None) -> int:
    """到现在为止练了多少秒：记下来的，加上这一段还没记上的。"""
    now = now or utcnow()
    total = practice.active_seconds or 0
    since = practice.active_since
    if since is not None and practice.status != SessionStatus.ENDED:
        total += _span(since, now)
    return total


def close(practice: PracticeSession, *, now: datetime) -> int:
    """练习结束：把最后一段记上，总数写进 elapsed_seconds（练习记录、周报、画像读的都是它）。"""
    if practice.active_since is not None:
        practice.active_seconds = (practice.active_seconds or 0) + _span(practice.active_since, now)
    practice.active_since = None
    practice.elapsed_seconds = practice.active_seconds or 0
    return practice.elapsed_seconds
