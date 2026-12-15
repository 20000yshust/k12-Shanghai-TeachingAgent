# 作者: Niles Yang，商用必究
"""课外探索里问到的知识点，接进学科计划。

排计划时往前挪，理由写明他问过什么；问过以后练过一次就不再挪；教练的学习卡上写着他是带着哪件事来的。
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import dates
from app.db.models import ExploreTopic, Student, StudentKpState
from app.harness import curiosity, memory, planning
from app.llm.usage import utcnow
from tests.test_planning import diagnosed
from tests.test_planning import house as _house
from tests.test_reviews import A1, A2, B1, C1, EARLIER

# 七年级的孩子，学校讲到第 2 章：借 test_planning 的夹具。
home = _house

WONDERED = "为什么零不能当除数？"


def wondered(
    container,
    student_id: int,
    kp_ids: list[str],
    question: str = WONDERED,
    *,
    days=1.0,
    subject="math",
) -> None:
    """几天前的一次课外探索，话题挂着这几个知识点。"""
    with container.db.session() as db:
        db.add(
            ExploreTopic(
                student_id=student_id,
                subject=subject,
                question=question,
                kp_ids=list(kp_ids),
                created_at=utcnow() - timedelta(days=days),
            )
        )
        db.commit()


def practised(container, student_id: int, kp_id: str, *, days=0.0) -> None:
    with container.db.session() as db:
        db.add(
            StudentKpState(
                student_id=student_id,
                kp_id=kp_id,
                rating=3.0,
                tier=3,
                attempts=3,
                correct=3,
                streak=3,
                last_practised_at=utcnow() - timedelta(days=days),
            )
        )
        db.commit()


def order(container, student_id: int) -> list[str]:
    with container.db.session() as db:
        return [
            kp_id
            for kp_id, _ in planning.candidates(db, db.get(Student, student_id), subject="math")
        ]


def test_a_point_the_child_wondered_about_comes_forward_and_says_why(container, home, saturday):
    diagnosed(container, home)
    before = order(container, home)
    # 平时：正在学的在前，六年级的在最后。
    assert before[0] == B1 and before[-1] == EARLIER
    wondered(container, home, [EARLIER])
    with container.db.session() as db:
        student = db.get(Student, home)
        rows = planning.candidates(db, student, subject="math")
        today = planning.plan(db, student, subjects=["math"])
        week = planning.draft_week(db, student, dates.week_start(dates.today()))
    # 正在学的照旧第一个；他问过的挪到第二个，其余的次序不变。
    assert [kp_id for kp_id, _ in rows] == [B1, EARLIER, *[kp for kp in before[1:-1]]]
    reason = dict(rows)[EARLIER]
    assert reason == f"课外探索里你问过“{WONDERED}”：接着把它练一练"
    # 今日的计划、这一周的草案上都写着为什么排它。
    entry = next(item for item in today["entries"] if item.get("kp_id") == EARLIER)
    assert entry["reason"] == reason
    session = next(item for item in week["sessions"] if item.get("kp_id") == EARLIER)
    assert session["reason"] == reason


def test_once_he_has_practised_it_after_asking_it_is_no_longer_pushed_forward(
    container, home, saturday
):
    diagnosed(container, home)
    wondered(container, home, [EARLIER], days=3)
    practised(container, home, EARLIER, days=1)  # 问过以后练过了：好奇接上了
    with container.db.session() as db:
        rows = planning.candidates(db, db.get(Student, home), subject="math")
    # 不再往前挪：按“练稳了的”排在后面，理由也不是问过的那一句。
    assert [kp_id for kp_id, _ in rows][-1] == EARLIER
    assert "课外探索" not in dict(rows)[EARLIER]


def test_asking_long_ago_or_in_another_subject_does_not_count(container, home, saturday):
    diagnosed(container, home)
    before = order(container, home)
    wondered(container, home, [EARLIER], days=curiosity.EXPLORE_DAYS + 1)
    wondered(container, home, [A1], subject="physics")
    assert order(container, home) == before


def test_at_most_two_wondered_points_move_and_the_newest_first(container, home, saturday):
    diagnosed(container, home)
    before = order(container, home)
    wondered(container, home, [A1], "方程是谁发明的？", days=5)
    wondered(container, home, [A2], "为什么要设未知数？", days=3)
    wondered(container, home, [EARLIER], days=1)
    rows = order(container, home)
    # 最近问的两个挪上来；最早问的那个照旧排在老地方。
    assert rows[:3] == [B1, EARLIER, A2]
    assert [kp for kp in rows[3:]] == [kp for kp in before[1:] if kp not in (EARLIER, A2)]


def test_a_point_the_school_has_not_reached_is_not_pushed_into_the_plan(container, home, saturday):
    diagnosed(container, home)
    before = order(container, home)
    wondered(container, home, [C1])  # 第 3 章还没讲到
    assert order(container, home) == before


def test_without_progress_marked_only_the_points_he_has_practised_can_come_forward(
    container, home, saturday
):
    # 知识点借 home 这套夹具的；孩子另建一个，家长没标讲到哪。
    with container.db.session() as db:
        child = Student(name="陈溪", grade=7, selected_subjects=["math"])
        db.add(child)
        db.commit()
        student_id = child.id
    practised(container, student_id, A1, days=2)
    practised(container, student_id, A2, days=1)
    # 家长没标讲到哪：只有练过的能排，练得最近的在前。
    assert order(container, student_id) == [A2, A1]
    wondered(container, student_id, [A1])
    assert order(container, student_id) == [A1, A2]
    # 没练过的就算问过也不排。
    wondered(container, student_id, [B1])
    assert order(container, student_id) == [A1, A2]


def test_the_coach_card_says_what_he_had_wondered_about(container, home):
    wondered(container, home, [EARLIER])
    with container.db.session() as db:
        card = memory.learning_card(
            db, student_id=home, kp_names={EARLIER: "整数和整除"}, subject="math"
        )
        other = memory.learning_card(db, student_id=home, kp_names={B1: "分数运算"}, subject="math")
    assert f"### 他在课外探索里问过的\n- 整数和整除：他问过“{WONDERED}”" in card
    assert "他在课外探索里问过的" not in other  # 练别的知识点时不提
    # 练过以后计划里不再往前挪，教练卡上还记着他是带着哪件事来的。
    practised(container, home, EARLIER)
    with container.db.session() as db:
        again = memory.learning_card(
            db, student_id=home, kp_names={EARLIER: "整数和整除"}, subject="math"
        )
    assert f"他问过“{WONDERED}”" in again


def test_a_long_question_is_cut_short_in_the_reason():
    long = "为什么一个数除以零没有意义，可是零乘以任何数都是零呢，这说不通啊"
    entry = curiosity.Asked(EARLIER, long, 1, utcnow())
    assert curiosity.reason(entry) == (
        f"课外探索里你问过“{long[: curiosity.QUESTION_CHARS]}…”：接着把它练一练"
    )


@pytest.mark.parametrize("days", [0, 10, 29])
def test_a_wonder_from_this_month_still_counts(container, home, saturday, days):
    diagnosed(container, home)
    before = order(container, home)
    wondered(container, home, [EARLIER], days=days)
    assert order(container, home)[1] == EARLIER and before[1] != EARLIER
