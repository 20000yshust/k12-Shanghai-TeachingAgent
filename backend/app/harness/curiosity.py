# 作者: Niles Yang，商用必究
"""课外探索和学科计划之间的那座桥：孩子在探索里问到的知识点。

探索开始时标注员给话题挂知识点（见 explore._tag），聊完记在话题上。这里只读这些记录：
问过以后还没练过的，排计划时往前挪一挪（见 planning.practice_order），教练的学习卡上也
写一笔，教练就知道他是带着哪件事来的（见 memory.learning_card）。掌握度不因为探索动。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ExploreTopic, StudentKpState
from app.llm.usage import utcnow

# 探索里问过的，这么多天之内还算数；再久的，那份好奇多半已经过去了。
EXPLORE_DAYS = 30
# 一份计划里最多往前挪几个。
EXPLORE_SHOWN = 2
# 他当时问的那句话，写在理由里最多带这么多个字。
QUESTION_CHARS = 24


@dataclass(frozen=True)
class Asked:
    """他在一次探索里问到的某一个知识点。"""

    kp_id: str
    question: str
    topic_id: int
    asked_at: datetime


def asked(
    db: Session,
    student_id: int,
    *,
    subject: str = "",
    kp_ids: Sequence[str] = (),
    fresh_only: bool = True,
) -> list[Asked]:
    """他在课外探索里问到的知识点，最近问的在前面；一个知识点只留最近的那一次，
    最多 EXPLORE_SHOWN 个。

    fresh_only：只要问过以后还没练过的。练过一次，这份好奇就算接上了，不再往前挪。
    kp_ids：只看这几个知识点（学习卡上只写这次练到的）。
    """
    rows = db.scalars(
        select(ExploreTopic)
        .where(ExploreTopic.student_id == student_id)
        .order_by(ExploreTopic.id.desc())
    ).all()
    states = {
        state.kp_id: state
        for state in db.scalars(
            select(StudentKpState).where(StudentKpState.student_id == student_id)
        ).all()
    }
    since = utcnow() - timedelta(days=EXPLORE_DAYS)
    wanted = set(kp_ids)
    found: dict[str, Asked] = {}
    for row in rows:
        if row.created_at is None or row.created_at < since:
            continue
        if subject and row.subject != subject:
            continue
        for kp_id in row.kp_ids:
            if kp_id in found or (wanted and kp_id not in wanted):
                continue
            state = states.get(kp_id)
            served = (
                state is not None
                and state.last_practised_at is not None
                and state.last_practised_at > row.created_at
            )
            if fresh_only and served:
                continue
            found[kp_id] = Asked(kp_id, row.question.strip(), row.id, row.created_at)
    return list(found.values())[:EXPLORE_SHOWN]


def reason(entry: Asked) -> str:
    """排计划时写在他为什么练这个知识点的下面。"""
    question = entry.question[:QUESTION_CHARS]
    if len(entry.question) > QUESTION_CHARS:
        question += "…"
    return f"课外探索里你问过“{question}”：接着把它练一练"
