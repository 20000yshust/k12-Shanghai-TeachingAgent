# 作者: Niles Yang，商用必究
"""学生模型：掌握度怎么涨落，档位怎么走。面向学有余力的学生。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import dates
from app.db.models import (
    ArtifactKind,
    KnowledgePoint,
    KpPrerequisite,
    PracticeSession,
    Question,
    Student,
    StudentKpState,
    TierChange,
)
from app.harness import student_model as model
from app.harness.store import add_artifact, add_item, add_turn, create_session
from app.llm.usage import utcnow
from app.packs import load_subject_pack, methods_of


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


# ---------- 保鲜度：练到过的东西人会忘 ----------


def days_ago(count: int) -> datetime:
    return utcnow() - timedelta(days=count)


def practised(db, student_id: int, kp_id: str, *, tier: int, ago: int | None = 0) -> StudentKpState:
    """一个练过的知识点：练到第 tier 档，隔了 ago 天没练（None 是一次都没练过）。"""
    model.apply_session(
        db,
        student_id=student_id,
        attempts=[
            model.Attempt(kp_ids=(kp_id,), tier=tier, score=1.0),
            model.Attempt(kp_ids=(kp_id,), tier=tier, score=1.0),
        ],
    )
    row = states(db, student_id)[kp_id]
    row.tier = tier
    row.last_practised_at = None if ago is None else days_ago(ago)
    db.commit()
    return row


def test_a_kp_practised_lately_counts_in_full_and_one_left_for_months_fades(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        row = practised(db, elder.id, "M6-01", tier=4)
        assert model.idle_days(row) == 0
        assert model.freshness(row) == 1.0 and model.fresh(row) and model.steady_now(row)
        assert model.effective(row) == pytest.approx(row.rating, abs=1e-3)
        # 隔了 20 天：出了新鲜期，开始往回退，可还远没生疏。
        row.last_practised_at = days_ago(20)
        assert model.freshness(row) == pytest.approx(0.5 ** (6 / 45), abs=1e-3)
        assert model.fresh(row) and model.steady_now(row)
        # 隔了半年：离起点的那一段几乎收光了，不能再算“现在还稳”。
        row.last_practised_at = days_ago(180)
        assert model.idle_days(row) == 180
        assert model.freshness(row) == pytest.approx(0.5 ** ((180 - 14) / 45), abs=1e-3)
        assert model.freshness(row) < 0.5
        assert not model.fresh(row) and not model.steady_now(row)
        assert model.PRIOR_RATING < model.effective(row) < row.rating
        assert model.effective(row) == pytest.approx(
            model.PRIOR_RATING + (row.rating - model.PRIOR_RATING) * model.freshness(row),
            abs=1e-3,
        )


def test_a_kp_left_too_long_is_cooled_down_one_tier_before_it_is_practised_again(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        row = practised(db, elder.id, "M6-01", tier=4, ago=20)
        # 还新鲜：不退。
        assert model.cool_down(db, student_id=elder.id, kp_ids=["M6-01"]) == []
        # 隔了两个月：练之前先退一档、连对清零，档位变化里记一笔；掌握度本身不动。
        row.last_practised_at = days_ago(60)
        rating = row.rating
        moves = model.cool_down(db, student_id=elder.id, kp_ids=["M6-01"])
        assert moves == [
            {"kp_id": "M6-01", "from": 4, "to": 3, "reason": "有 60 天没练，先退一档热身"}
        ]
        assert (row.tier, row.streak, row.rating) == (3, 0, rating)
        assert changes(db, elder.id)[-1].reason == "有 60 天没练，先退一档热身"
        # 同一段没练的日子里只退一回：练过一次以后才算再隔久了。
        assert model.cool_down(db, student_id=elder.id, kp_ids=["M6-01"]) == []
        # 第 1 档的没得退；一次都没练过的没有“上次”可言。
        low = practised(db, elder.id, "M6-02", tier=1, ago=90)
        fresh = model.load(db, student_id=elder.id, kp_id="M6-03")
        assert model.cool_down(db, student_id=elder.id, kp_ids=["M6-02"]) == []
        assert low.tier == 1 and fresh.tier == 3


# ---------- 练稳了的几个知识点：合起来盲测 ----------


def test_kps_that_are_steady_now_can_be_grouped_into_a_blind_test(container):
    with container.db.session() as db:
        chain(db)
        elder, _ = two_students(db)
        equations = db.get(KnowledgePoint, "M6-02")
        equations.chapter = "第 2 章 一元一次方程"
        db.commit()
        assert model.mix_groups(db, student_id=elder.id, subject="math") == []
        # 一章里练稳了两个（有理数在没写章名的那一章里，和方程不算一章）。
        practised(db, elder.id, "M6-01", tier=3)
        practised(db, elder.id, "M6-02", tier=3)
        groups = model.mix_groups(db, student_id=elder.id, subject="math")
        assert [(group["scope"], group["kp_ids"]) for group in groups] == [
            ("cross", ["M6-01", "M6-02"])
        ]
        assert groups[0]["names"] == ["有理数", "一元一次方程"] and groups[0]["why"]
        # 同一章里练稳了两个：章内混合排在跨章的前面。
        db.get(KnowledgePoint, "M6-01").chapter = "第 2 章 一元一次方程"
        db.commit()
        groups = model.mix_groups(db, student_id=elder.id, subject="math")
        assert [group["scope"] for group in groups] == ["chapter"]
        assert "一元一次方程" in groups[0]["why"] and "2 个练稳了" in groups[0]["why"]
        # 有一个隔得太久：不新鲜了，不算稳，凑不成一组。
        states(db, elder.id)["M6-02"].last_practised_at = days_ago(120)
        db.commit()
        assert model.mix_groups(db, student_id=elder.id, subject="math") == []
        # 别的科、别的孩子不受影响。
        assert model.mix_groups(db, student_id=elder.id, subject="physics") == []


# ---------- 思想方法 ----------


def test_the_methods_a_question_uses_are_tagged_from_the_catalogue():
    pack = load_subject_pack("math")
    # 出题员挑了的：目录里有的才留，最多两种。
    assert methods_of(pack, ["随便什么"], ["shape", "cases", "special"]) == ["shape", "cases"]
    assert methods_of(pack, ["随便什么"], ["made-up"]) == []
    # 没挑的：按知识点名字和关键思路里的词对。
    assert methods_of(pack, ["一次函数的图像", "画出图来看"]) == ["shape"]
    assert methods_of(pack, ["分类讨论 a 的取值范围", "数形结合"]) == ["cases", "shape"]
    assert methods_of(pack, ["解方程"]) == []


def test_each_method_is_counted_from_the_questions_that_used_it(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach", focus_kp_id="M6-01")
        question = Question(
            subject="math",
            kp_ids=["M6-01"],
            difficulty_tier=3,
            stem="画图",
            solution_steps=["画图"],
            final_answer="1",
            status="active",
            methods=["shape"],
        )
        db.add(question)
        db.commit()

        def solved(*, score: float, tier: int, tagged: bool) -> None:
            add_item(
                db,
                practice,
                source="coach",
                kp_ids=["M6-01"],
                tier=tier,
                status="graded",
                question_id=question.id if tagged else None,
                key_idea="",
                grading={
                    "kp_ids": ["M6-01"],
                    "tier": tier,
                    "score": score,
                    "result": {"final_correct": score >= 1.0, "error_type": ""},
                },
            )

        day = dates.local_day(practice.created_at).isoformat()
        solved(score=1.0, tier=3, tagged=True)
        stories = model.method_stats(db, student_id=elder.id, subject="math")
        assert stories == [model.MethodStory("shape", items=1, clean=1, streak=1, top=3, day=day)]
        assert model.weak_methods(stories) == []  # 才做了一道，说明不了什么
        # 最近的一道没独立做对：连对从头数。题库里没记方法的那道按知识点名字对，对不上就不算。
        solved(score=0.0, tier=4, tagged=True)
        solved(score=1.0, tier=5, tagged=False)
        stories = model.method_stats(db, student_id=elder.id, subject="math")
        assert stories == [model.MethodStory("shape", items=2, clean=1, streak=0, top=3, day=day)]
        assert model.weak_methods(stories) == stories
        assert model.weak_methods(stories, limit=0) == []
        # 别的科、别的孩子不算。
        assert model.method_stats(db, student_id=elder.id, subject="physics") == []


# ---------- 受挫的苗头、单题用时 ----------


def handed_in(
    db,
    student_id: int,
    *,
    score: float,
    hint: int = 0,
    viewed: bool = False,
    seconds: int | None = None,
):
    """一道做过的练习题：教练说过第一句话，隔了 seconds 秒他交了一份。"""
    practice = create_session(db, student_id=student_id, mode="coach", focus_kp_id="M6-01")
    item = add_item(
        db,
        practice,
        source="coach",
        kp_ids=["M6-01"],
        tier=3,
        status="ready",
    )
    said = add_turn(db, practice, speaker="coach", kind="message", text="来，先看题。")
    if seconds is not None:
        said.created_at = days_ago(0) - timedelta(seconds=seconds)
    if viewed:
        # 没交，直接看了解答：花了多久算到看解答那一刻。
        item.viewed_solution = True
        add_turn(db, practice, speaker="system", kind="solution", text="解答")
    else:
        add_artifact(
            db, kind=ArtifactKind.ANSWER_TEXT, practice=practice, item_id=item.id, text="x=1"
        )
    item.max_hint_level = hint
    item.attempts = 1
    item.status = "graded"
    item.grading = {
        "kp_ids": ["M6-01"],
        "tier": 3,
        "score": score,
        # 0.7 是第二次交才对的、0.6 是靠着二级提示做对的：都算做出来，不算独立做对。
        "result": {"final_correct": score >= 0.6, "error_type": "concept" if score < 0.6 else ""},
    }
    db.commit()
    return practice


def test_struggling_in_silence_is_noticed_and_a_win_clears_it(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        assert model.struggle(db, student_id=elder.id, subject="math") == ""
        handed_in(db, elder.id, score=0.0)
        handed_in(db, elder.id, score=0.0)
        assert model.struggle(db, student_id=elder.id, subject="math") == ""
        # 三道没做出来，提示也没点、解答也没看：受挫了。
        handed_in(db, elder.id, score=0.0)
        assert model.struggle(db, student_id=elder.id, subject="math") == (
            "连着 3 道没做出来，也没点提示、没开口"
        )
        # 点了提示的：“不吭声”那一条断了，可连着没做出来还在数；别的科不相干。
        handed_in(db, elder.id, score=0.0, hint=1)
        assert model.struggle(db, student_id=elder.id, subject="math") == "连着 4 道没做出来"
        assert model.struggle(db, student_id=elder.id, subject="physics") == ""
        # 做出来一道（扶着做出来的也算）：连着的就断了。两道没做出来还不够。
        handed_in(db, elder.id, score=0.7)
        handed_in(db, elder.id, score=0.0)
        handed_in(db, elder.id, score=0.0)
        assert model.struggle(db, student_id=elder.id, subject="math") == ""
        # 题一出来不到一分钟就看解答，两回就算。
        handed_in(db, elder.id, score=0.0, viewed=True, seconds=20)
        handed_in(db, elder.id, score=0.0, viewed=True, seconds=30)
        assert model.struggle(db, student_id=elder.id, subject="math") == (
            "最近 6 道里 2 次题一出来不到一分钟就看了解答"
        )
        # 受挫了，而且是压轴一类的难题：出题时垫一脚。
        assert model.scaffold_on(db, student_id=elder.id, subject="math", kp_ids=["M6-01"], tier=5)
        assert not model.scaffold_on(
            db, student_id=elder.id, subject="math", kp_ids=["M6-01"], tier=4
        )


def test_the_time_a_question_takes_is_measured_from_the_coachs_first_word(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        for seconds in (30, 120, 300):
            handed_in(db, elder.id, score=1.0, seconds=seconds)
        # 诊断里教练不出声：算不出来，不算。
        assert model.pacing(db, student_id=elder.id, subject="math") == {
            "items": 3,
            "median": 120,
            "quick": 1,
        }


# ---------- 久没练的先修 ----------


def test_stale_prerequisites_are_found_before_a_new_kp_is_practised(container):
    with container.db.session() as db:
        chain(db)
        elder, _ = two_students(db)
        # 先修没练过：那是没学，不是忘了，不在热身里。
        assert model.stale_prerequisites(db, student_id=elder.id, kp_id="M6-03") == []
        practised(db, elder.id, "M6-02", tier=3, ago=10)
        practised(db, elder.id, "M6-01", tier=3, ago=90)
        # 「应用」要先会「方程」（还新鲜），「方程」要先会「有理数」（隔了三个月）：只热身有理数。
        found = model.stale_prerequisites(db, student_id=elder.id, kp_id="M6-03")
        assert [(name, row.kp_id) for name, row in found] == [("有理数", "M6-01")]
        # 隔得最久的排在前面，最多两个。
        states(db, elder.id)["M6-02"].last_practised_at = days_ago(70)
        db.commit()
        found = model.stale_prerequisites(db, student_id=elder.id, kp_id="M6-03")
        assert [row.kp_id for _, row in found] == ["M6-01", "M6-02"]
