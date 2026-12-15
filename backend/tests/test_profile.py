# 作者: Niles Yang，商用必究
"""学科画像：0–100 分（100 是清北水平）、能力六边形、增长曲线、里程碑。全由代码按记录算，不问模型。

最要紧的一条：把记录按学生模型自己的起算点重新走一遍，走出来的掌握度和库里存的一模一样。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app import dates
from app.db.models import (
    Artifact,
    ExploreTopic,
    ItemStatus,
    KnowledgePoint,
    KpGradeRequirement,
    Paper,
    PaperItem,
    PaperStatus,
    PracticeSession,
    Report,
    SessionStatus,
    Student,
    StudentKpState,
)
from app.harness import planning, profile, store, student_model
from app.harness.papers import SCORES
from app.harness.pipelines import _attempts
from app.packs import stage_for_grade
from tests import test_planning as base
from tests.test_api_practice import App
from tests.test_planning import A1, A2, B1, C1, EARLIER, ended
from tests.test_weekly import graded, note

house = base.house
app = base.app

TODAY = dates.today()
PHYSICS = "P8-0101"


def ago(days: int):
    """几天前的这个时候。"""
    return dates.now_utc() - timedelta(days=days)


def settle(db, session: PracticeSession) -> None:
    """像收尾时那样，把一次练习记进学生模型。"""
    student_model.apply_session(
        db, student_id=session.student_id, attempts=_attempts(db, session), session_id=session.id
    )


def import_paper(
    db, student: Student, *, items: list[tuple[str, int, str]], at, baseline: bool
) -> Paper:
    """像入库时那样：先照常记进学生模型；这一科的第一份卷子再照卷面定一次起点。"""
    paper = Paper(
        student_id=student.id,
        title="期中卷",
        subject="math",
        grade=student.grade,
        status=PaperStatus.READY,
        confirmed_at=at,
    )
    db.add(paper)
    db.flush()
    db.add_all(
        PaperItem(
            paper_id=paper.id,
            student_id=student.id,
            number=str(number),
            stem="题",
            kp_ids=[kp_id],
            tier=tier,
            mark=mark,
        )
        for number, (kp_id, tier, mark) in enumerate(items, start=1)
    )
    db.commit()
    attempts = [
        student_model.Attempt(kp_ids=(kp_id,), tier=tier, score=SCORES[mark])
        for kp_id, tier, mark in items
    ]
    student_model.apply_session(db, student_id=student.id, attempts=attempts)
    if baseline:
        student_model.calibrate(db, student_id=student.id, attempts=attempts)
        db.add(
            Report(
                student_id=student.id,
                subject="math",
                kind="baseline",
                title="起点报告",
                source_id=paper.id,
            )
        )
        db.commit()
    return paper


def carried(db, session: PracticeSession, kp_id: str, tier: int, score: float) -> None:
    """一道最后做出来了、可是靠了提示（或者看了解答）的题。"""
    entry = graded(db, session, kp_id, tier, score)
    entry.grading = {
        **entry.grading,
        "result": {**entry.grading["result"], "final_correct": True},
    }
    db.commit()


def ended_now(db, session: PracticeSession, minutes: int = 6) -> None:
    session.status = SessionStatus.ENDED
    session.ended_at = dates.now_utc()
    session.elapsed_seconds = minutes * 60
    db.commit()


def one_clean(prior: float, tier: int = 3) -> float:
    """从 prior 起算，独立做对一道第 tier 档的题以后的掌握度。"""
    return student_model.update(student_model.KpProgress(rating=prior), tier=tier, score=1.0).rating


# ---------- 折成分 ----------


@pytest.mark.parametrize(
    ("rating", "score"),
    [
        (0.2, 35),
        (1, 35),
        (1.5, 42.5),
        (2, 50),
        (2.5, 57.5),
        (3, 65),
        (4, 80),
        (5, 92),
        (6, 100),
        (9, 100),
    ],
)
def test_the_score_says_which_tier_the_student_can_hold(rating, score):
    assert profile.level_score(rating) == score


@pytest.mark.parametrize(
    ("score", "name", "next"),
    [
        (34, "打基础", "扎实"),
        (59.9, "打基础", "扎实"),
        (60, "扎实", "良好"),
        (74.9, "扎实", "良好"),
        (75, "良好", "优秀"),
        (85, "优秀", "清北水平"),
        (94.9, "优秀", "清北水平"),
        (95, "清北水平", None),
        (100, "清北水平", None),
    ],
)
def test_each_band_says_what_it_means_and_how_far_the_next_one_is(score, name, next):
    band = profile.band_of(score)
    assert band["name"] == name
    assert (band["next"]["name"] if band["next"] else None) == next
    if band["next"]:
        assert band["next"]["gap"] == round(band["next"]["floor"] - score, 1)
    assert profile.band_of(None) is None


# ---------- 回放和学生模型是一回事 ----------


def test_replaying_the_records_gives_back_the_mastery_the_model_stored(container, house):
    """练习、第一份卷子、再练习、第二份卷子：画像按学生模型的起算点走一遍，每个知识点的掌握度和库里一样。"""
    with container.db.session() as db:
        student = db.get(Student, house)
        first = ended(db, house, kp_id=A1, minutes=10, ended_at=ago(3))
        graded(db, first, A1, 3, 1.0)
        graded(db, first, B1, 3, 0.0)
        settle(db, first)
        # 第一份卷子：比和比例全对（没练过，照卷面从头算），一元一次方程错了（练过，照常记）。
        paper_items = [(C1, 3, "correct"), (A1, 3, "wrong")]
        first_paper = import_paper(db, student, items=paper_items, at=ago(2), baseline=True)
        second = ended(db, house, kp_id=A1, minutes=12, ended_at=ago(1))
        graded(db, second, A1, 3, 1.0)
        graded(db, second, A1, 4, 1.0)
        graded(db, second, C1, 4, 0.0)
        carried(db, second, A2, 3, 0.75)
        settle(db, second)
        # 第二份卷子不是起点：照常记。
        import_paper(
            db,
            student,
            items=[(A1, 3, "partial"), (EARLIER, 2, "correct")],
            at=ago(0),
            baseline=False,
        )
        stored = {
            row.kp_id: row
            for row in db.scalars(
                select(StudentKpState).where(StudentKpState.student_id == house)
            ).all()
        }
        record = profile.load(db, student)
    points, ratings, count = profile.walk(
        record.pieces, first_papers=record.first_papers, prior=student_model.LOWEST_RATING
    )
    assert set(ratings) == set(stored) == {A1, A2, B1, C1, EARLIER}
    for kp_id, row in stored.items():
        assert ratings[kp_id] == pytest.approx(row.rating, abs=1e-9), kp_id
        assert count[kp_id] == row.attempts, kp_id
    # 四天各有记录，每天过完留一个分。
    assert [point["day"] for point in points] == [
        planning.local_day(ago(days)).isoformat() for days in (3, 2, 1, 0)
    ]
    assert len(record.pieces) == 10
    # 卷子上的题排在那天练习的后面；这一科的第一份卷子认得出来。
    assert record.pieces[2].paper_id == first_paper.id and record.pieces[2].practice is False
    assert record.first_papers == {first_paper.id: "math"}


# ---------- 分数怎么来、怎么涨 ----------


def test_the_score_is_what_the_student_can_hold_averaged_over_what_was_practised(
    container,
    house,
):
    with container.db.session() as db:
        session = ended(db, house, kp_id=A1, minutes=10)
        graded(db, session, A1, 3, 1.0)  # 第一次就独立做对
        graded(db, session, B1, 3, 0.0)  # 没做出来
        view = profile.view(db, db.get(Student, house), subject="math")
    won = one_clean(profile.PRIOR_RATING)
    lost = student_model.update(
        student_model.KpProgress(rating=profile.PRIOR_RATING), tier=3, score=0.0
    ).rating
    # 各只做过一道题：按证据打折，往“还没练过”的起点收回一半。
    folded = [profile.level_score(profile.held(rating, 1)) for rating in (won, lost)]
    assert view["score"] == round(sum(folded) / 2, 1)
    # 只做对一道第 3 档：五十来分，离良好还远；做错一道也在五十分上下，不落到零。
    assert 50 < folded[0] < 60 and 45 < folded[1] < 55
    assert view["subject_name"] == "数学" and view["grade_label"] == "七年级（初一）"
    # 量表原样给界面：六档各折多少分。
    assert [(row["tier"], row["score"]) for row in view["scale"]] == [
        (1, 35),
        (2, 50),
        (3, 65),
        (4, 80),
        (5, 92),
        (6, 100),
    ]
    assert view["scale"][5]["word"] == "拔高拓展"
    # 学过的范围：六年级两个、本年级讲过的三个。练过的两个都在里面。
    assert view["coverage"] == {
        "practised": 2,
        "scope": 5,
        "scope_word": "学过的",
        "inside": 2,
        "percent": 40,
    }
    # 才两个知识点、两道题：分数只是初步的。
    assert view["fresh"] is True
    assert view["facts"] == {
        "sessions": 1,
        "minutes": 10,
        "items": 2,
        "paper_items": 0,
        "papers": 0,
        "solved": 1,
        "clean": 1,
        "skipped": 0,
        "days": 1,
        "since": view["facts"]["since"],
        "updated_at": view["facts"]["updated_at"],
    }


def test_the_curve_keeps_the_score_of_each_day_and_follows_the_practice(container, house):
    """先错、再对、再连着对：曲线三天三个点，一天比一天高，最后补到今天。

    每个点只用那一天及以前做过的题算：第一天错了一道，就是五十分上下，不偷看后面做对的。
    连着做对三道（一道第 4 档）也才七十出头：一个知识点上做对几道，离良好还差着一截。"""
    with container.db.session() as db:
        early = ended(db, house, kp_id=A1, minutes=10, ended_at=ago(30))
        graded(db, early, A1, 3, 0.0)
        middle = ended(db, house, kp_id=A1, minutes=10, ended_at=ago(20))
        graded(db, middle, A1, 3, 1.0)
        late = ended(db, house, kp_id=A1, minutes=10, ended_at=ago(2))
        graded(db, late, A1, 3, 1.0)
        graded(db, late, A1, 4, 1.0)
        view = profile.view(db, db.get(Student, house), subject="math", today=TODAY)
    days = [planning.local_day(ago(days)).isoformat() for days in (30, 20, 2)]
    assert [point["day"] for point in view["curve"]] == [*days, TODAY.isoformat()]
    scores = [point["score"] for point in view["curve"]]
    assert scores == [49.5, 56.6, 72.8, 72.8] and view["score"] == 72.8
    growth = view["growth"]
    assert growth["first_day"] == days[0] and growth["first"] == scores[0]
    # 涨了多少两头都不打折（见 profile._point）：第一天到今天涨了 29.6 分，最近七天涨了 18.5 分。
    assert (growth["gain"], growth["gain_28"], growth["gain_7"]) == (29.6, 29.6, 18.5)
    assert (growth["kps"], growth["more"]) == (1, 0)
    # 哪天上到的就记哪天。
    reached = {row["id"]: row for row in view["milestones"]}
    assert reached["first"]["earned"] == days[0]
    assert reached["tier4"]["earned"] == days[2]
    assert reached["band75"]["earned"] is None
    assert reached["items10"] == {
        "id": "items10",
        "icon": "✏️",
        "name": "做满 10 道题",
        "note": "练习里累计做完 10 道题",
        "earned": None,
        "progress": [4, 10],
    }
    assert [mark["label"] for mark in view["marks"]] == []


def test_growth_is_measured_on_the_same_knowledge_points(container, house):
    """后来又测到新的知识点，总分跟着变，可那不是退步：
    “涨了多少”只拿那时已经测到的知识点来比。"""
    with container.db.session() as db:
        early = ended(db, house, kp_id=A1, minutes=10, ended_at=ago(10))
        graded(db, early, A1, 3, 1.0)
        # 八天前测分数运算：没做出来，总分被拉低了。
        middle = ended(db, house, kp_id=B1, minutes=10, ended_at=ago(8))
        graded(db, middle, B1, 3, 0.0)
        # 今天一元一次方程又独立做对一回。
        late = ended(db, house, kp_id=A1, minutes=10)
        graded(db, late, A1, 3, 1.0)
        view = profile.view(db, db.get(Student, house), subject="math")
    assert [point["score"] for point in view["curve"]] == [55.5, 52.5, 56.0]
    growth = view["growth"]
    assert (growth["first"], growth["gain"], growth["kps"], growth["more"]) == (55.5, 7.8, 1, 1)
    assert growth["gain_7"] == 3.9 and growth["gain_28"] is None


def test_only_this_child_and_this_subject_count(container, house):
    with container.db.session() as db:
        db.add(
            KnowledgePoint(
                id=PHYSICS, subject="physics", grade=8, name="长度单位", chapter="第 1 章"
            )
        )
        other = Student(name="陈溪", grade=7, selected_subjects=["math", "physics"])
        db.add(other)
        db.commit()
        mine = ended(db, house, minutes=10)
        graded(db, mine, A1, 3, 1.0)
        physical = store.create_session(db, student_id=house, mode="coach", subject="physics")
        ended_now(db, physical, minutes=8)
        graded(db, physical, PHYSICS, 3, 0.0)
        # 另一个孩子练得多、练得难：不进这个孩子的画像。
        theirs = ended(db, other.id, minutes=40)
        for _ in range(3):
            graded(db, theirs, A1, 6, 1.0)
        graded(db, theirs, PHYSICS, 5, 1.0)
        student = db.get(Student, house)
        math = profile.view(db, student, subject="math")
        physical = profile.view(db, student, subject="physics")
        overview = profile.overview(db, other)
        other_math = profile.view(db, other, subject="math")["score"]
    assert math["score"] == round(
        profile.level_score(profile.held(one_clean(profile.PRIOR_RATING), 1)), 1
    )
    assert (math["facts"]["sessions"], math["facts"]["minutes"], math["facts"]["items"]) == (
        1,
        10,
        1,
    )
    assert math["coverage"]["practised"] == 1
    assert (physical["facts"]["sessions"], physical["facts"]["items"]) == (1, 1)
    assert physical["subject_name"] == "物理" and physical["coverage"]["practised"] == 1
    assert [(row["subject"], row["kps"]) for row in overview["subjects"]] == [
        ("math", 1),
        ("physics", 1),
    ]
    assert other_math > math["score"]


# ---------- 能力六边形、板块、提分最快、观察 ----------


def test_the_profile_says_what_the_score_is_made_of(container, house):
    """昨天：一元一次方程独立做对，比和比例要了提示才做出来，分数运算没做出来。
    今天：一元一次方程连着独立做对第 3、4 档，一元一次方程的应用没做出来；
    另外带着一道比和比例的题来求助，看了解答才做出来。"""
    with container.db.session() as db:
        for kp_id, strand in (
            (A1, "数与代数"),
            (A2, "数与代数"),
            (B1, "图形与几何"),
            (C1, "图形与几何"),
        ):
            db.get(KnowledgePoint, kp_id).strand = strand
        db.add_all(
            [
                KpGradeRequirement(kp_id=kp_id, grade=7, requirement="掌握", tier_cap=cap)
                for kp_id, cap in ((A1, 5), (A2, 4), (B1, 5), (C1, 4))
            ]
        )
        first = ended(db, house, kp_id=A1, minutes=12, ended_at=ago(1))
        graded(db, first, A1, 3, 1.0)
        carried(db, first, C1, 3, 0.75)
        graded(db, first, B1, 3, 0.0)
        second = ended(db, house, kp_id=A1, minutes=10)
        graded(db, second, A1, 3, 1.0)
        graded(db, second, A1, 4, 1.0)
        graded(db, second, A2, 3, 0.0)
        asking = store.create_session(db, student_id=house, mode="photo")
        ended_now(db, asking)
        carried(db, asking, C1, 3, 0.2)
        store.add_turn(db, second, speaker="student", kind="message", text="为什么要移项？")
        store.add_turn(db, second, speaker="student", kind="message", text="哦，我懂了")
        db.add(
            ExploreTopic(
                student_id=house, session_id=second.id, subject="math", question="0 是偶数吗"
            )
        )
        # 连着做对要看学生模型里记的：一元一次方程连对三回，比和比例对过一回，另外两个没对过。
        db.add_all(
            [
                StudentKpState(student_id=house, kp_id=A1, attempts=3, correct=3, streak=3),
                StudentKpState(student_id=house, kp_id=A2, attempts=1, correct=0, streak=0),
                StudentKpState(student_id=house, kp_id=B1, attempts=2, correct=0, streak=0),
                StudentKpState(student_id=house, kp_id=C1, attempts=2, correct=2, streak=1),
            ]
        )
        note(db, house, "observation", "做方程题时移项忘了变号", A1)
        note(db, house, "conclusion", "几何里他先定角再定边", C1)
        note(db, house, "observation", "喜欢先举例子再推一般", "")
        note(db, house, "fact", "周二晚上有课", B1)
        db.commit()
        view = profile.view(db, db.get(Student, house), subject="math", today=TODAY)

    facets = {row["id"]: row for row in view["facets"]}
    assert [row["id"] for row in view["facets"]] == [
        "accuracy",
        "independence",
        "challenge",
        "steadiness",
        "effort",
        "curiosity",
    ]
    # 七道题做出来五道；做出来的五道里三道是独立做对。
    assert (facets["accuracy"]["value"], facets["accuracy"]["note"]) == (
        71,
        "交上去的 7 道题，做出来 5 道",
    )
    assert (facets["independence"]["value"], facets["independence"]["note"]) == (
        60,
        "做出来的 5 道里，3 道没要提示、没看解答",
    )
    # 第 3 档以上的题独立做对过三回，第 4 档对过一回：算到 3 档半。
    assert facets["challenge"]["value"] == round(profile.level_score(3.5))
    assert facets["challenge"]["note"] == "第 3 档以上的题独立做对过两回以上，再高一档也做对过一回"
    # 练过两回以上的三个知识点里，一个连着做对。
    assert facets["steadiness"]["value"] == 33
    # 刚开始练，按已经过的两天算：三回早就够了。
    assert facets["effort"]["value"] == 100 and "练了 3 回" in facets["effort"]["note"]
    # 探索一个话题、说两句、求助一回。
    assert facets["curiosity"]["value"] == 40

    # 板块：代数比几何高，高的在前；每个板块都说练了几个知识点。
    assert [(row["name"], row["kps"]) for row in view["strands"]] == [
        ("数与代数", 2),
        ("图形与几何", 2),
    ]
    assert view["strands"][0]["score"] > view["strands"][1]["score"]

    # 提分最快：离本年级最高档还远的排前面，每个都说练上去一科能涨多少。
    assert [(row["name"], row["status_word"], row["target"]) for row in view["moves"]] == [
        ("分数运算", "不会", 92),
        ("一元一次方程的应用", "不会", 80),
        ("比和比例", "不稳", 80),
    ]
    assert all(row["lift"] == round(row["gain"] / 4, 1) for row in view["moves"])

    reached = {row["id"]: row for row in view["milestones"]}
    assert reached["first"]["earned"] == planning.local_day(ago(1)).isoformat()
    assert reached["tier4"]["earned"] == TODAY.isoformat()
    assert reached["items10"]["progress"] == [7, 10]
    assert reached["kps10"]["progress"] == [4, 10]
    # 昨天和今天多半在同一周：第三回就是今天；跨了周就是这一周两回。
    assert reached["week3"]["earned"] == TODAY.isoformat() or reached["week3"]["progress"] == [2, 3]
    assert reached["explore3"]["progress"] == [1, 3]
    assert reached["reviews10"]["progress"] is None and reached["tier5"]["earned"] is None

    # 教练的观察：只列和这一科练过的知识点对得上的；家长补的事实不在这里。
    assert [(row["kind_word"], row["text"]) for row in view["notes"]] == [
        ("长期结论", "几何里他先定角再定边"),
        ("教练的观察", "做方程题时移项忘了变号"),
    ]
    assert view["notes"][0]["kp_names"] == ["比和比例"]


def test_handing_in_is_not_talking_and_questions_left_undone_are_only_counted(container, house):
    """交作业在对话记录里也是一句学生的话，不算“跟教练说话”；
    空着交、看了解答没做的题学生模型不记，不进分数，只报个道数。"""
    with container.db.session() as db:
        session = ended(db, house, kp_id=A1, minutes=10)
        first = graded(db, session, A1, 3, 1.0)
        db.add(
            Artifact(
                student_id=house,
                session_id=session.id,
                item_id=first.id,
                kind="answer_text",
                text="x=2",
            )
        )
        store.add_turn(db, session, speaker="student", kind="message", text="x=2")
        store.add_turn(db, session, speaker="student", kind="message", text="为什么要移项？")
        left = store.add_item(db, session, source="coach", kp_ids=[B1], tier=3)
        left.status = ItemStatus.SKIPPED
        left.viewed_solution = True
        db.commit()
        view = profile.view(db, db.get(Student, house), subject="math")
    facets = {row["id"]: row for row in view["facets"]}
    assert facets["curiosity"]["value"] == 10
    assert "练的时候说过 1 次话" in facets["curiosity"]["note"]
    assert (view["facts"]["items"], view["facts"]["skipped"]) == (1, 1)
    # 跳过去的那道不算测到，分数里也没有它。
    assert view["coverage"]["practised"] == 1
    assert view["score"] == round(
        profile.level_score(profile.held(one_clean(profile.PRIOR_RATING), 1)), 1
    )


def test_chapter_groups_replace_strands_when_the_subject_has_only_one(container, house):
    with container.db.session() as db:
        session = ended(db, house, minutes=10)
        graded(db, session, A1, 3, 1.0)
        graded(db, session, B1, 3, 0.0)
        view = profile.view(db, db.get(Student, house), subject="math")
    assert [row["name"] for row in view["strands"]] == [
        "第 1 章 一元一次方程",
        "第 2 章 分数运算",
    ]


def test_an_empty_subject_has_no_score_and_nothing_made_up(container, house):
    with container.db.session() as db:
        view = profile.view(db, db.get(Student, house), subject="math")
    assert view["score"] is None and view["band"] is None and view["curve"] == []
    assert view["growth"] is None and view["moves"] == [] and view["strands"] == []
    assert [row["value"] for row in view["facets"]] == [None, None, None, None, None, 0]
    assert all(row["earned"] is None for row in view["milestones"])
    assert view["coverage"]["practised"] == 0 and view["fresh"] is True


def test_a_child_who_only_had_papers_entered_is_told_where_the_score_comes_from(container, house):
    """只录过卷子、还没在这里做过题：分是从卷子算的；看不出做法的那四条边说清楚为什么空着，
    不再笼统写“还没交过题”。尺子也按学段叫：初中的满分是竞赛拓展，不是清北。"""
    with container.db.session() as db:
        student = db.get(Student, house)
        import_paper(
            db, student, items=[(A1, 3, "correct"), (A2, 3, "wrong")], at=ago(2), baseline=True
        )
        view = profile.view(db, student, subject="math")
    assert view["score"] is not None
    assert (view["facts"]["items"], view["facts"]["paper_items"], view["facts"]["papers"]) == (
        0,
        2,
        1,
    )
    notes = {row["id"]: (row["value"], row["note"]) for row in view["facets"]}
    assert notes["accuracy"] == (None, "卷子上的作答不算这一项，在这里做几道题就有了")
    for edge in ("independence", "challenge"):
        assert notes[edge][0] is None and "在这里做几道题就有了" in notes[edge][1]
    assert notes["steadiness"] == (None, "练过两回以上才看得出稳不稳")
    # 初中的尺子：满分是竞赛拓展，85 分是校内优秀；高中照旧说清北。
    assert view["ruler"] == {
        "excellent": "校内优秀",
        "top": "竞赛拓展水平",
        "line": "竞赛拓展线",
    }
    junior = stage_for_grade(7)
    assert profile.band_of(86, junior)["name"] == "校内优秀"
    assert profile.band_of(96, junior)["name"] == "竞赛拓展水平"
    assert profile.band_of(96, stage_for_grade(11))["name"] == "清北水平"
    top = [row for row in view["milestones"] if row["id"] == "band95"][0]
    assert top["name"] == "摸到竞赛拓展线"


# ---------- 接口 ----------


def test_over_http_the_profile_starts_empty_and_fills_in(app: App):
    child = app.child(grade=7, selected_subjects=["math"])
    student_id = child["id"]
    url = f"/api/students/{student_id}/profile"
    empty = app.client.get(url, params={"subject": "math"})
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert body["score"] is None and body["curve"] == [] and body["growth"] is None
    assert app.client.get(url).json() == {
        "student_id": student_id,
        "subjects": [{"subject": "math", "name": "数学", "score": None, "band": "", "kps": 0}],
    }
    assert app.client.get(url, params={"subject": "nowhere"}).status_code == 404
    assert app.client.get("/api/students/999/profile").status_code == 404

    with app.container.db.session() as db:
        first = db.scalar(select(KnowledgePoint).where(KnowledgePoint.grade == 7))
        session = ended(db, student_id, minutes=10)
        graded(db, session, first.id, 3, 1.0)
        graded(db, session, first.id, 4, 1.0)
    filled = app.client.get(url, params={"subject": "math"}).json()
    # 只做了一个知识点的两道题：六十多分，扎实，够不上良好。
    assert 60 < filled["score"] < 75 and filled["fresh"] is True
    assert len(filled["curve"]) == 1 and filled["band"]["name"] == "扎实"
    cards = app.client.get(url).json()["subjects"]
    assert (cards[0]["score"], cards[0]["kps"]) == (filled["score"], 1)

    assert app.client.delete(f"/api/students/{student_id}").status_code == 204
    assert app.client.get(url, params={"subject": "math"}).status_code == 404
