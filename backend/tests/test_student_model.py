"""学生模型：掌握度怎么涨落，档位怎么走。面向学有余力的学生。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import (
    KnowledgePoint,
    KpPrerequisite,
    PracticeSession,
    Student,
    StudentKpState,
    TierChange,
)
from app.harness import student_model as model
from app.packs import load_subject_pack


@pytest.mark.parametrize(
    ("expected", "hints", "viewed", "attempt"),
    [
        (1.0, 0, False, 1),
        (0.75, 1, False, 1),
        (0.6, 2, False, 1),
        (0.4, 3, False, 1),
        (0.2, 4, False, 1),
        (0.2, 0, True, 1),
        (0.7, 0, False, 2),
        (0.0, 0, False, 1),
        (0.0, 2, False, 3),
    ],
)
def test_each_kind_of_attempt_is_worth_a_fixed_score(expected, hints, viewed, attempt):
    assert (
        model.attempt_score(
            correct=expected > 0, hint_level=hints, viewed_solution=viewed, attempt=attempt
        )
        == expected
    )


def test_the_expected_score_is_half_against_an_evenly_matched_question():
    assert model.expected(3.0, 3) == 0.5
    assert model.expected(4.0, 2) > 0.5
    assert model.expected(2.0, 4) < 0.5


def test_a_hard_question_won_counts_for_more_than_an_easy_one():
    beginner = model.KpProgress(rating=1.5)
    hard = model.update(beginner, tier=4, score=1.0)
    easy = model.update(beginner, tier=1, score=1.0)
    assert hard.rating > easy.rating > beginner.rating


def test_losing_an_easy_question_costs_more_than_losing_a_hard_one():
    student = model.KpProgress(rating=3.0)
    easy = model.update(student, tier=1, score=0.0)
    hard = model.update(student, tier=5, score=0.0)
    assert easy.rating < hard.rating < student.rating


def test_the_rating_stays_between_the_lowest_and_the_top_tier():
    top = model.KpProgress(rating=5.6)
    assert model.update(top, tier=6, score=1.0).rating == 6.0
    bottom = model.KpProgress(rating=1.2)
    assert model.update(bottom, tier=1, score=0.0).rating == 1.0
    assert model.HIGHEST_RATING == model.TOP_TIER == load_subject_pack("math").top_tier


def test_counts_and_streak_follow_the_attempts():
    student = model.KpProgress(attempts=3, correct=2, streak=2)
    won = model.update(student, tier=2, score=1.0)
    assert (won.attempts, won.correct, won.streak) == (4, 3, 3)
    lost = model.update(won, tier=2, score=0.0)
    assert (lost.attempts, lost.correct, lost.streak) == (5, 3, 0)
    hinted = model.update(lost, tier=2, score=0.75)
    assert (hinted.correct, hinted.streak) == (4, 1)


# ---------- 档位怎么走 ----------


def attempt(tier: int, score: float) -> model.Attempt:
    return model.Attempt(kp_ids=("M6-01",), tier=tier, score=score)


def test_a_new_knowledge_point_starts_at_multi_step_problems():
    # 面向学有余力的学生：不在识记和直接应用上耗时间。
    assert model.START_TIER == 3
    assert model.start_tier(None) == 3
    assert model.start_tier(6) == 3
    assert model.start_tier(2) == 2  # 知识点本身开不到那么高，就按它的最高档


def test_a_clean_win_moves_the_next_question_up_one_step():
    assert model.step_up(3) == 4
    assert model.step_up(5, tier_cap=6) == 6
    assert model.step_up(6) == 6  # 已经在最高档
    assert model.step_up(4, tier_cap=4) == 4


def test_the_coach_can_nudge_the_difficulty_one_tier():
    assert model.next_tier(3, "harder") == 4
    assert model.next_tier(3, "easier") == 2
    assert model.next_tier(6, "harder") == 6
    assert model.next_tier(1, "easier") == 1
    assert model.next_tier(3, "乱写") == 3
    assert model.next_tier(4, "harder", tier_cap=4) == 4
    assert model.next_tier(5, "", tier_cap=4) == 4  # 最高档调低了，下一题跟着落下来


def test_two_clean_wins_move_the_tier_up_one():
    assert model.tier_move([attempt(3, 1.0), attempt(3, 1.0)], tier=3) == 1


def test_the_tier_follows_the_hardest_question_solved_on_their_own():
    # 会话里独立做对了第 3、4、5 档：档位直接跟到第 5 档。
    moves = model.tier_move([attempt(3, 1.0), attempt(4, 1.0), attempt(5, 1.0)], tier=3)
    assert moves == 2
    # 一次会话最多升两档，哪怕一路做对到第 6 档。
    assert (
        model.tier_move(
            [attempt(3, 1.0), attempt(4, 1.0), attempt(5, 1.0), attempt(6, 1.0)], tier=3
        )
        == 2
    )
    # 最高一档是扶着做对的，不算数。
    assert model.tier_move([attempt(3, 1.0), attempt(4, 1.0), attempt(5, 0.6)], tier=3) == 1


def test_enough_failures_move_down_one_tier():
    assert model.tier_move([attempt(3, 0.0), attempt(3, 0.0)], tier=3) == -1
    assert model.tier_move([attempt(3, 0.0), attempt(3, 0.0), attempt(3, 1.0)], tier=4) == -1


def test_a_mixed_or_short_session_leaves_the_tier_alone():
    assert model.tier_move([attempt(3, 1.0)], tier=3) == 0  # 只练了一题，看不出什么
    assert model.tier_move([], tier=3) == 0
    assert (
        model.tier_move(
            [attempt(3, 1.0), attempt(3, 0.0), attempt(3, 0.0), attempt(3, 1.0)], tier=3
        )
        == 0
    )
    assert (
        model.tier_move([attempt(3, 0.4), attempt(3, 0.6), attempt(3, 0.75)], tier=3) == 0
    )  # 扶着做对的


def test_the_tier_never_leaves_its_range_or_the_grade_cap():
    assert model.tier_move([attempt(6, 1.0), attempt(6, 1.0)], tier=6) == 0
    assert model.tier_move([attempt(3, 1.0), attempt(3, 1.0)], tier=3, tier_cap=3) == 0
    assert model.tier_move([attempt(1, 0.0), attempt(1, 0.0)], tier=1) == 0
    assert model.tier_move([attempt(3, 1.0), attempt(3, 1.0)], tier=3, tier_cap=6) == 1


# ---------- 存取 ----------


def two_students(db) -> tuple[Student, Student]:
    elder, younger = Student(name="老大", grade=8), Student(name="老二", grade=6)
    db.add_all([elder, younger])
    db.commit()
    return elder, younger


def states(db, student_id: int) -> dict[str, StudentKpState]:
    rows = db.scalars(select(StudentKpState).where(StudentKpState.student_id == student_id)).all()
    return {row.kp_id: row for row in rows}


def test_every_attempt_of_the_session_is_recorded_under_its_knowledge_points(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        moves = model.apply_session(
            db,
            student_id=elder.id,
            attempts=[
                model.Attempt(kp_ids=("M6-01", "M6-02"), tier=3, score=1.0),
                model.Attempt(kp_ids=("M6-01",), tier=3, score=0.0),
            ],
        )
        assert moves == []
        rows = states(db, elder.id)
        assert set(rows) == {"M6-01", "M6-02"}
        assert (rows["M6-01"].attempts, rows["M6-01"].correct, rows["M6-01"].streak) == (2, 1, 0)
        assert (rows["M6-02"].attempts, rows["M6-02"].correct, rows["M6-02"].tier) == (1, 1, 3)
        assert rows["M6-01"].last_practised_at is not None


def test_one_students_session_never_touches_the_other(container):
    with container.db.session() as db:
        elder, younger = two_students(db)
        model.apply_session(
            db,
            student_id=elder.id,
            attempts=[attempt(3, 1.0), attempt(3, 1.0)],
        )
        assert model.tier_for(db, student_id=elder.id, kp_id="M6-01") == 4
        # 老二没练过：拿到的是起步值，不是老大的。
        assert model.tier_for(db, student_id=younger.id, kp_id="M6-01") == 3
        assert states(db, younger.id) == {}
        assert states(db, elder.id)["M6-01"].rating > 1.0


def test_settling_follows_what_the_student_actually_solved(container):
    with container.db.session() as db:
        elder, younger = two_students(db)
        moves = model.apply_session(
            db,
            student_id=elder.id,
            attempts=[attempt(3, 1.0), attempt(4, 1.0), attempt(5, 1.0)],
            tier_caps={"M6-01": 6},
        )
        assert moves == [
            {
                "kp_id": "M6-01",
                "from": 3,
                "to": 5,
                "reason": "这次 3 题里 3 题独立做对，最难做到第 5 档：从第 3 档升到第 5 档",
            }
        ]
        assert states(db, elder.id)["M6-01"].tier == 5
        assert states(db, younger.id) == {}


def test_many_good_sessions_stop_at_the_grade_cap(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        for _ in range(4):
            moves = model.apply_session(
                db,
                student_id=elder.id,
                attempts=[attempt(3, 1.0), attempt(4, 1.0)],
                tier_caps={"M6-01": 4},
            )
        assert states(db, elder.id)["M6-01"].tier == 4
        assert moves == []


def test_a_weak_session_brings_the_tier_back_down(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        model.apply_session(db, student_id=elder.id, attempts=[attempt(3, 1.0), attempt(3, 1.0)])
        moves = model.apply_session(
            db, student_id=elder.id, attempts=[attempt(4, 0.0), attempt(4, 0.0), attempt(4, 0.6)]
        )
        assert moves == [
            {
                "kp_id": "M6-01",
                "from": 4,
                "to": 3,
                "reason": "这次 3 题里 2 题没做出来：从第 4 档退到第 3 档",
            }
        ]


# ---------- 升降档的记录和回溯 ----------


def changes(db, student_id: int) -> list[TierChange]:
    return list(
        db.scalars(
            select(TierChange).where(TierChange.student_id == student_id).order_by(TierChange.id)
        ).all()
    )


def test_every_tier_change_is_recorded_with_a_reason(container):
    with container.db.session() as db:
        elder, younger = two_students(db)
        session = PracticeSession(student_id=elder.id, mode="coach")
        db.add(session)
        db.commit()
        model.apply_session(
            db,
            student_id=elder.id,
            attempts=[attempt(3, 1.0), attempt(4, 1.0), attempt(5, 1.0)],
            tier_caps={"M6-01": 6},
            session_id=session.id,
        )
        model.apply_session(
            db, student_id=elder.id, attempts=[attempt(5, 0.0), attempt(5, 0.0), attempt(5, 0.0)]
        )
        rows = changes(db, elder.id)
        assert [
            (row.kp_id, row.from_tier, row.to_tier, row.decided_by, row.session_id) for row in rows
        ] == [
            ("M6-01", 3, 5, "code", session.id),
            ("M6-01", 5, 4, "code", None),
        ]
        assert rows[0].reason == "这次 3 题里 3 题独立做对，最难做到第 5 档：从第 3 档升到第 5 档"
        assert rows[1].reason == "这次 3 题里 3 题没做出来：从第 5 档退到第 4 档"
        # 没动档位的会话不留记录；别的孩子的记录里也没有它。
        model.apply_session(db, student_id=elder.id, attempts=[attempt(4, 0.0)])
        assert len(changes(db, elder.id)) == 2
        assert changes(db, younger.id) == []


def chain(db) -> None:
    """「应用」要先会「方程」，「方程」要先会「有理数」。"""
    db.add_all(
        [
            KnowledgePoint(id="M6-01", grade=6, name="有理数"),
            KnowledgePoint(id="M6-02", grade=6, name="一元一次方程"),
            KnowledgePoint(id="M6-03", grade=6, name="一元一次方程的应用"),
            KpPrerequisite(kp_id="M6-03", prerequisite_id="M6-02"),
            KpPrerequisite(kp_id="M6-02", prerequisite_id="M6-01"),
        ]
    )
    db.commit()


def failing(kp_id: str, *, streak: int) -> model.Attempt:
    return model.Attempt(kp_ids=(kp_id,), tier=3, score=1.0 if streak else 0.0)


def test_stepping_down_takes_the_shaky_prerequisites_down_with_it(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        chain(db)
        # 「方程」上一次没做出来，「有理数」上一次做对了。
        model.apply_session(db, student_id=elder.id, attempts=[failing("M6-02", streak=0)])
        model.apply_session(db, student_id=elder.id, attempts=[failing("M6-01", streak=1)])
        moves = model.apply_session(
            db,
            student_id=elder.id,
            attempts=[failing("M6-03", streak=0), failing("M6-03", streak=0)],
        )
        # 「应用」退了一档，带着上次没做出来的「方程」一起退；「有理数」没动。
        assert [(move["kp_id"], move["from"], move["to"]) for move in moves] == [
            ("M6-03", 3, 2),
            ("M6-02", 3, 2),
        ]
        assert moves[1]["reason"] == (
            "「一元一次方程的应用」退到了第 2 档，它要先会「一元一次方程」；"
            "一元一次方程上一次没做出来，跟着退一档"
        )
        assert [states(db, elder.id)[kp_id].tier for kp_id in ("M6-01", "M6-02", "M6-03")] == [
            3,
            2,
            2,
        ]
        assert [row.kp_id for row in changes(db, elder.id)][-2:] == ["M6-03", "M6-02"]


def test_the_trace_follows_the_chain_and_stops_where_it_was_last_fine(container):
    with container.db.session() as db:
        elder, fresh = two_students(db)
        chain(db)
        # 「方程」和「有理数」上一次都没做出来：一路退到链上最前面那个。
        model.apply_session(db, student_id=elder.id, attempts=[failing("M6-02", streak=0)])
        model.apply_session(db, student_id=elder.id, attempts=[failing("M6-01", streak=0)])
        moves = model.apply_session(
            db,
            student_id=elder.id,
            attempts=[failing("M6-03", streak=0), failing("M6-03", streak=0)],
        )
        assert [move["kp_id"] for move in moves] == ["M6-03", "M6-02", "M6-01"]
        # 先修从没练过、或者已经在第 1 档：不动它。
        moves = model.apply_session(
            db,
            student_id=fresh.id,
            attempts=[failing("M6-03", streak=0), failing("M6-03", streak=0)],
        )
        assert [move["kp_id"] for move in moves] == ["M6-03"]


def test_a_first_paper_that_was_all_right_lifts_the_start_and_says_so(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        start = model.calibrate(
            db,
            student_id=elder.id,
            attempts=[attempt(3, 1.0), attempt(4, 1.0)],
            tier_caps={"M6-01": 6},
        )
        assert start == {"M6-01": 5}
        rows = changes(db, elder.id)
        assert [(row.kp_id, row.from_tier, row.to_tier) for row in rows] == [("M6-01", 3, 5)]
        assert rows[0].reason == "第一份卷子上这个知识点的题全对（做到第 4 档），从第 5 档练起"
