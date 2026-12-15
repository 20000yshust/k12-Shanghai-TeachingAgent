# 作者: Niles Yang，商用必究
"""教练的记忆：存得住、想得起来，而且一个孩子的记忆绝不会出现在另一个孩子的卡片上。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.agents.schemas import SessionSummary, SummaryNote
from app.db.models import (
    ItemStatus,
    KnowledgePoint,
    KpPrerequisite,
    MemoryItem,
    SessionStatus,
    Student,
    StudentKpState,
)
from app.harness import memory, student_model
from app.harness.memory import add, learning_card, recall, restore, visible
from app.harness.store import add_item, add_turn, create_session
from app.harness.text import similarity
from app.llm.usage import utcnow


def two_students(db) -> tuple[Student, Student]:
    elder, younger = Student(name="老大", grade=8), Student(name="老二", grade=6)
    db.add_all([elder, younger])
    db.commit()
    return elder, younger


def texts(items) -> list[str]:
    return [item.text for item in items]


def test_similarity_counts_shared_pairs_of_characters():
    assert similarity("移项时容易忘记变号", "移项时忘变号") > 0.4
    assert similarity("移项时容易忘记变号", "喜欢踢足球") == 0.0
    assert similarity("", " anything") == 0.0


def test_empty_text_is_not_stored_and_the_same_text_is_not_stored_twice(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        assert add(db, student_id=elder.id, kind="observation", text="   ") is None
        first = add(db, student_id=elder.id, kind="observation", text=" 喜欢足球 ")
        again = add(db, student_id=elder.id, kind="observation", text="喜欢足球")
        assert first is not None and again is not None and again.id == first.id
        assert first.text == "喜欢足球"
        assert len(visible(db, student_id=elder.id)) == 1


def test_a_summary_becomes_general_observations_knowledge_point_notes_and_explanations(container):
    with container.db.session() as db:
        elder, younger = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        add_turn(db, practice, speaker="coach", kind="hint", text="想想天平两边同时拿走一样的")
        add_turn(db, practice, speaker="student", kind="message", text="哦，这样讲我懂了")
        summary = SessionSummary(
            memory_notes=[
                SummaryNote(text="喜欢足球，讲到比赛比分特别投入"),
                SummaryNote(text="移项时容易忘变号", kp_id="M6-01"),
            ],
            effective_explanations=["用天平讲移项，他一下就懂了"],
        )
        items = memory.add_from_summary(
            db, student_id=elder.id, session_id=practice.id, summary=summary, kp_ids=["M6-01"]
        )
        by_text = {item.text: item for item in items}
        assert by_text["喜欢足球，讲到比赛比分特别投入"].kp_ids == []
        assert by_text["移项时容易忘变号"].kp_ids == ["M6-01"]
        explanation = by_text["用天平讲移项，他一下就懂了"]
        assert explanation.kp_ids == ["M6-01"] and explanation.kind == "explanation"
        assert visible(db, student_id=younger.id) == []


def test_a_hidden_memory_is_not_shown_and_an_edited_one_keeps_its_place(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        item = add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        memory.edit(db, item, text="周三要上羽毛球课")
        assert texts(visible(db, student_id=elder.id)) == ["周三要上羽毛球课"]
        memory.hide(db, item)
        assert visible(db, student_id=elder.id) == []


def test_recall_puts_what_matches_the_current_topic_first(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        add(db, student_id=elder.id, kind="observation", text="移项时容易忘变号", kp_ids=["M6-01"])
        add(db, student_id=elder.id, kind="explanation", text="用天平讲移项", kp_ids=["M6-01"])
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="几何证明不知道从哪里下手",
            kp_ids=["M8-02"],
        )
        add(db, student_id=elder.id, kind="preference", text="喜欢足球")

        found = recall(
            db,
            student_id=elder.id,
            query="一元一次方程 解方程 移项",
            kp_ids=["M6-01"],
        )
        assert texts(found) == ["用天平讲移项", "移项时容易忘变号"]


def test_the_learning_card_tells_the_coach_about_the_child_the_topic_and_the_practice(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        add(db, student_id=elder.id, kind="preference", text="喜欢足球")
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="几何证明不知道从哪里下手",
            kp_ids=["M8-02"],
        )
        add(db, student_id=elder.id, kind="observation", text="移项时容易忘变号", kp_ids=["M6-01"])
        student_model.apply_session(
            db,
            student_id=elder.id,
            attempts=[student_model.Attempt(kp_ids=("M6-01",), tier=2, score=1.0)],
        )

        card = learning_card(
            db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"}, question="解方程 $3x+1=7$"
        )
    assert card.startswith("## 学习卡")
    assert "- 喜欢足球" in card
    assert "移项时容易忘变号（一元一次方程）" in card
    assert "几何证明不知道从哪里下手" not in card  # 和这次练的题无关
    assert "一元一次方程：练过 1 次，做对 1 次，现在练第 3 档" in card
    assert "### 关于这个学生" in card and "### 这个知识点的练习情况" in card


def test_a_child_the_coach_knows_nothing_about_gets_an_honest_card(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        card = learning_card(db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"})
    assert "还了解得不多" in card and "一元一次方程：第一次练" in card


def test_one_childs_memory_never_reaches_the_other_childs_card(container):
    with container.db.session() as db:
        elder, younger = two_students(db)
        add(db, student_id=elder.id, kind="preference", text="老大喜欢足球")
        add(db, student_id=elder.id, kind="observation", text="老大移项时忘变号", kp_ids=["M6-01"])
        student_model.apply_session(
            db,
            student_id=elder.id,
            attempts=[student_model.Attempt(kp_ids=("M6-01",), tier=2, score=1.0)],
        )
        add(db, student_id=younger.id, kind="preference", text="老二喜欢恐龙")
        add(
            db, student_id=younger.id, kind="observation", text="老二移项时忘变号", kp_ids=["M6-01"]
        )
        student_model.apply_session(
            db,
            student_id=younger.id,
            attempts=[student_model.Attempt(kp_ids=("M6-01",), tier=2, score=0.0)],
        )

        elder_card = learning_card(db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"})
        younger_card = learning_card(db, student_id=younger.id, kp_names={"M6-01": "一元一次方程"})
        younger_found = recall(
            db, student_id=younger.id, query="老大移项时忘变号", kp_ids=["M6-01"]
        )

    assert "老大" in elder_card and "老二" not in elder_card
    assert "老二" in younger_card and "老大" not in younger_card
    # 两个人的练习情况各算各的。
    assert "做对 1 次" in elder_card and "做对 0 次" in younger_card
    assert texts(younger_found) == ["老二移项时忘变号"]


# ---------- 加强：没观察到就不记、按学科分、像的不重复记 ----------

# 模型写的观察和已经记着的像到这个程度，就当是同一件事。下面这一对是同一句话换了头一个字。
SAME = ("做分式方程时容易漏掉检验这一步", "解分式方程时容易漏掉检验这一步")


def test_a_session_where_the_child_left_nothing_leaves_no_memory(container):
    """一道题没交、一句话没说：硬写出来的“观察”说的只是这一次没人，不入库。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        add_turn(db, practice, speaker="coach", kind="message", text="这道题你读到了哪些条件？")
        add_turn(db, practice, speaker="system", kind="note", text="这道题跳过了")
        summary = SessionSummary(memory_notes=[SummaryNote(text="这次没有提交作答，看不出卡在哪")])
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=practice.id, summary=summary
        )
        assert kept == [] and visible(db, student_id=elder.id) == []

        # 他开了口，就有可观察的了。“看不出卡在哪”说的是这一次，不是他：开了口也不收。
        add_turn(db, practice, speaker="student", kind="message", text="我不知道从哪儿下手")
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=practice.id, summary=summary
        )
        assert kept == []
        real = "一读到题就说不会，请他把已知条件圈出来以后能接着往下走"
        kept = memory.add_from_summary(
            db,
            student_id=elder.id,
            session_id=practice.id,
            summary=SessionSummary(memory_notes=[SummaryNote(text=real)]),
        )
        assert texts(kept) == [real]


def test_an_observation_written_again_in_almost_the_same_words_is_not_stored_twice(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        first = add(db, student_id=elder.id, kind="observation", text=SAME[0], kp_ids=["M6-01"])
        again = add(db, student_id=elder.id, kind="observation", text=SAME[1], kp_ids=["M6-01"])
        # 换了一处关键的内容，就是另一件事：漏检验和漏负根不是一回事。
        other = add(
            db,
            student_id=elder.id,
            kind="observation",
            text="做分式方程时容易漏掉负根这一步",
            kp_ids=["M6-01"],
        )
        assert again.id == first.id and other.id != first.id
        # 同一句话在另一个知识点上也成立：两个知识点挂在同一条上，不另记一条。
        elsewhere = add(db, student_id=elder.id, kind="observation", text=SAME[0], kp_ids=["M6-07"])
        assert elsewhere.id == first.id and first.kp_ids == ["M6-01", "M6-07"]
        # 家长亲手补的事实，相近也照记：他说了算。
        fact = add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        near = add(db, student_id=elder.id, kind="fact", text="周三放学很晚")
        assert near.id != fact.id


def test_a_memory_belongs_to_one_subject_unless_it_is_about_the_child_as_a_whole(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(
            db,
            {"id": "M6-01", "name": "一元一次方程"},
            {"id": "E6-01", "name": "一般现在时", "subject": "english"},
        )
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="解方程急着下笔，不先想思路",
            subject="math",
        )
        add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        add(
            db, student_id=elder.id, kind="observation", text="移项时容易忘记变号", kp_ids=["M6-01"]
        )
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="第三人称单数动词忘加 s",
            kp_ids=["E6-01"],
        )
        english = learning_card(
            db, student_id=elder.id, kp_names={"E6-01": "一般现在时"}, subject="english"
        )
        maths = learning_card(
            db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"}, subject="math"
        )
        math_note = db.scalar(select(MemoryItem).where(MemoryItem.text == "移项时容易忘记变号"))

    # 数学课上看出来的，不上英语的卡片；挂了知识点的，学科跟着知识点走。
    assert "急着下笔" not in english and "急着下笔" in maths
    assert "移项时容易忘记变号" not in english and "第三人称单数动词忘加 s" in english
    assert math_note.subject == "math"
    # 关于他这个人的，哪一科都带着。
    assert "- 周三放学晚" in english and "- 周三放学晚" in maths


def test_what_the_parent_says_comes_before_what_the_coach_noticed(container):
    noticed = [
        "先动手再检查",
        "草稿写得乱",
        "喜欢口算",
        "不爱写步骤",
        "做快了容易错",
        "读到长题干就跳过",
        "算对了不验算",
        "换了数字就懵",
        "愿意讲自己的思路",
        "卡住了会自己画图",
    ]
    with container.db.session() as db:
        elder, _ = two_students(db)
        for text in noticed:
            add(db, student_id=elder.id, kind="observation", text=text)
        add(db, student_id=elder.id, kind="fact", text="有散光，小字看不清")
        add(db, student_id=elder.id, kind="conclusion", text="算得快，可是常常不回头检查")
        card = learning_card(db, student_id=elder.id)
    lines = [
        line for line in card.split("### 他平时怎么做题")[0].splitlines() if line.startswith("- ")
    ]
    # 家长说的不会被后来的一串观察挤掉；同一类里新的在前。
    assert lines[:3] == [
        "- 有散光，小字看不清",
        "- 算得快，可是常常不回头检查",
        "- 卡住了会自己画图",
    ]
    assert len(lines) == memory.GENERAL_LIMIT


def test_the_question_setter_hears_what_the_child_got_interested_in_while_exploring(container):
    with container.db.session() as db:
        elder, younger = two_students(db)
        # 课外探索记下的兴趣，挂着探索时涉及的知识点。
        add(
            db,
            student_id=elder.id,
            kind="interest",
            text="对黄金分割在建筑里的用法很着迷",
            kp_ids=["M6-01"],
            subject="math",
        )
        add(
            db,
            student_id=elder.id,
            kind="interest",
            text="喜欢看球，讲到比分就来劲",
            kp_ids=["M6-03"],
            subject="math",
        )
        add(db, student_id=elder.id, kind="preference", text="喜欢航天", subject="math")
        add(
            db,
            student_id=elder.id,
            kind="interest",
            text="对英文歌着迷",
            kp_ids=["E6-01"],
            subject="english",
        )
        on_apps = memory.flavour(db, student_id=elder.id, subject="math", kp_ids=["M6-03"])
        newest = memory.flavour(db, student_id=elder.id, subject="math")
        stranger = memory.flavour(db, student_id=younger.id, subject="math")
    # 跟这次练的知识点对得上的排前面，其余新的在前；最多两条；别的科的、别的孩子的不来。
    assert on_apps == "喜欢看球，讲到比分就来劲；喜欢航天"
    assert newest == "喜欢航天；喜欢看球，讲到比分就来劲"
    assert stranger == ""


def test_the_newest_interests_are_not_squeezed_out_by_a_full_picture(container):
    noticed = [
        "先动手再检查",
        "草稿写得乱",
        "喜欢口算",
        "不爱写步骤",
        "读到长题干就跳过",
        "换了数字就懵",
        "卡住了会自己画图",
    ]
    with container.db.session() as db:
        elder, _ = two_students(db)
        for text in noticed:
            add(db, student_id=elder.id, kind="observation", text=text)
        add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        for text in ("对火箭着迷", "爱下围棋", "养了一只仓鼠"):
            add(db, student_id=elder.id, kind="interest", text=text)
        card = learning_card(db, student_id=elder.id)
        known, _ = memory.known(db, student_id=elder.id)
    lines = [
        line for line in card.split("### 他平时怎么做题")[0].splitlines() if line.startswith("- ")
    ]
    # 家长说的和最新的两条兴趣都在；被挤掉的是最老的那几条观察。
    assert lines[0] == "- 周三放学晚"
    assert lines[-2:] == ["- 养了一只仓鼠", "- 爱下围棋"]
    assert len(lines) == memory.GENERAL_LIMIT
    # 写小结前给他看的“已经知道的”里，兴趣也在（不然同一个兴趣会被再记一遍）。
    shown = [line for line in known.splitlines() if line.startswith("- [#")]
    assert len(shown) == memory.KNOWN_GENERAL
    assert "养了一只仓鼠" in known and "爱下围棋" in known and "周三放学晚" in known
    assert "对火箭着迷" not in known


# ---------- 加强：学习卡上代码算出来的几段 ----------


def done(
    db, practice, kp_id, *, correct=True, score=1.0, hint=0, viewed=False, error="", source="coach"
):
    """一次练习里批改过的一道题，带着他当时点没点提示、看没看解答。"""
    entry = add_item(db, practice, source=source, kp_ids=[kp_id], tier=3)
    entry.status = ItemStatus.GRADED
    entry.max_hint_level, entry.viewed_solution = hint, viewed
    entry.grading = {
        "result": {"final_correct": correct, "error_type": error, "steps": []},
        "kp_ids": [kp_id],
        "tier": 3,
        "score": score,
    }
    db.commit()
    return entry


def points(db, *rows) -> None:
    db.add_all([KnowledgePoint(grade=6, chapter="第 1 章", **row) for row in rows])
    db.commit()


def test_the_card_says_how_the_child_usually_works(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        done(db, practice, "M6-01")
        done(db, practice, "M6-01")
        done(db, practice, "M6-01", score=0.75, hint=1)
        done(db, practice, "M6-01", correct=False, score=0.0, error="operation")
        early = learning_card(db, student_id=elder.id, subject="math")
        done(db, practice, "M6-01", correct=False, score=0.2, viewed=True)
        card = learning_card(db, student_id=elder.id, subject="math")
    assert "- 练过的题还少（4 道），怎么做题还看不出来。" in early
    assert (
        "- 最近 5 道题里，2 道独立做对，1 道点了提示才做对，1 道看过解答，2 道最后没做出来。"
        in card
    )
    assert "主动问一句" not in card  # 五道题里看不出什么做法，就只摆数字


def test_a_child_who_struggles_in_silence_is_described_that_way(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        for _ in range(2):
            done(db, practice, "M6-01")
        for _ in range(4):
            done(db, practice, "M6-01", correct=False, score=0.0, error="strategy")
        card = learning_card(db, student_id=elder.id, subject="math")
    assert "- 没做出来的题他多半不点提示也不说：见他停住了，主动问一句卡在哪。" in card


def test_only_problems_the_child_solved_himself_count_towards_his_habits(container):
    """讲评卷子的题对错是老师判的，解题辅导的题本来就是他不会才带来的，诊断不给提示：都不算。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        done(db, practice, "M6-01")
        diagnosing = create_session(db, student_id=elder.id, mode="diagnose")
        done(db, diagnosing, "M6-01")
        done(db, practice, "M6-01", source="photo")
        done(db, practice, "M6-01", source="paper")
        solved = student_model.solved_items(db, student_id=elder.id)
    assert len(solved) == 1 and solved[0].clean


def test_the_card_says_how_this_point_went_and_where_it_started(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        done(db, practice, "M6-01")
        done(db, practice, "M6-01")
        done(db, practice, "M6-01", correct=False, score=0.0, error="operation")
        student_model.apply_session(
            db,
            student_id=elder.id,
            attempts=[
                student_model.Attempt(kp_ids=("M6-01",), tier=3, score=1.0),
                student_model.Attempt(kp_ids=("M6-01",), tier=3, score=1.0),
                student_model.Attempt(kp_ids=("M6-01",), tier=3, score=0.0),
            ],
        )
        card = learning_card(
            db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"}, subject="math"
        )
    assert "- 一元一次方程：练过 3 次，做对 2 次，现在练第 4 档，从第 3 档练起" in card
    assert "- 最近 3 次：独立做对、独立做对、没做出来" in card
    assert "- 没做对的题里，错得最多的是：运算失误 1 次" in card


def test_the_card_points_at_what_he_should_know_first_but_does_not(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(
            db,
            {"id": "M6-05", "name": "一元一次方程"},
            {"id": "M6-01", "name": "分数运算"},
            {"id": "M6-02", "name": "有理数"},
        )
        db.add_all(
            [
                KpPrerequisite(kp_id="M6-05", prerequisite_id="M6-01"),
                KpPrerequisite(kp_id="M6-05", prerequisite_id="M6-02"),
            ]
        )
        # 分数运算最近一次没做出来；有理数连着做对；一次没练过的不会出现在这里。
        db.add_all(
            [
                StudentKpState(student_id=elder.id, kp_id="M6-01", attempts=4, correct=2, streak=0),
                StudentKpState(student_id=elder.id, kp_id="M6-02", attempts=3, correct=3, streak=3),
            ]
        )
        db.commit()
        card = learning_card(
            db, student_id=elder.id, kp_names={"M6-05": "一元一次方程"}, subject="math"
        )
    assert "### 要先会的里面还不稳的" in card
    shaky = card.split("### 要先会的里面还不稳的")[1].split("###")[0]
    assert "- 「分数运算」最近一次没做出来（练过 4 次，做对 2 次）。" in shaky
    assert "有理数" not in shaky  # 连着做对的不点名


def test_the_card_carries_the_last_few_sessions_and_what_the_last_one_left(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"})
        first = learning_card(db, student_id=elder.id, subject="math")
        older = create_session(db, student_id=elder.id, mode="coach")
        older.status, older.ended_at = SessionStatus.ENDED, utcnow()
        older.summary = {
            "what_practised": ["分数运算"],
            "stats": {"items": 2, "solved": 2},
            "moves": [],
        }
        last = create_session(db, student_id=elder.id, mode="coach")
        last.status, last.ended_at = SessionStatus.ENDED, utcnow()
        last.summary = {
            "what_practised": ["一元一次方程", "分数运算", "比和比例"],
            "stats": {"items": 3, "solved": 2},
            "moves": [{"kp_id": "M6-01", "from": 3, "to": 4}],
            "student_mood": "后半程有点累",
            "next_suggestion": "下次先练分数运算",
        }
        db.commit()
        card = learning_card(db, student_id=elder.id, subject="math")
        # 别的科看不到这一次。
        physics = learning_card(db, student_id=elder.id, subject="physics")
    assert "### 最近几次" in first and "- 这是这一科的头一回。" in first
    assert (
        "日：「一元一次方程」、「分数运算」等，3 题做对 2 题；「一元一次方程」升到第 4 档" in card
    )
    assert "，2 题做对 2 题" in card
    assert "### 上一次留下的话" in card
    assert "- 那次记下的状态：后半程有点累" in card
    assert "- 那次留给下次的建议：下次先练分数运算" in card
    assert "后半程有点累" not in physics and "这是这一科的头一回" in physics


def test_the_card_says_what_is_steady_and_what_is_not_in_this_subject(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(
            db,
            {"id": "M6-05", "name": "一元一次方程"},
            {"id": "M6-01", "name": "分数运算"},
            {"id": "M6-02", "name": "比和比例"},
            {"id": "M6-03", "name": "有理数"},
            {"id": "E6-01", "name": "一般现在时", "subject": "english"},
        )
        db.add_all(
            [
                StudentKpState(
                    student_id=elder.id, kp_id="M6-01", attempts=5, correct=5, rating=4.2
                ),
                StudentKpState(
                    student_id=elder.id, kp_id="M6-02", attempts=4, correct=1, rating=2.0
                ),
                # 只练过一次的什么都说明不了。
                StudentKpState(student_id=elder.id, kp_id="M6-03", attempts=1, correct=1),
                StudentKpState(
                    student_id=elder.id, kp_id="E6-01", attempts=3, correct=0, rating=1.0
                ),
            ]
        )
        db.commit()
        card = learning_card(
            db, student_id=elder.id, kp_names={"M6-05": "一元一次方程"}, subject="math"
        )
    assert "### 这一科的大致情况" in card
    assert "- 已经练稳的有分数运算；还不稳的有比和比例。" in card
    assert "有理数" not in card and "一般现在时" not in card


# ---------- 接上以后：解题辅导的题算进知识点的历史；写小结前看得到已经知道的 ----------


def test_a_problem_the_child_brought_to_the_coach_counts_in_the_history_of_its_point(
    container,
):
    """带来问的题说明不了他平时怎么做题，可它是这个知识点来龙去脉的一部分。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = create_session(db, student_id=elder.id, mode="coach")
        done(db, practice, "M6-01")
        helping = create_session(db, student_id=elder.id, mode="photo")
        asked = done(db, helping, "M6-01", score=0.6, hint=2, source="photo")
        asked.source = "photo"
        db.commit()
        card = learning_card(
            db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"}, subject="math"
        )
        habits = learning_card(db, student_id=elder.id, subject="math")
    # 练习情况里只有他自己做的题；带去问的另有一段，说清当时是怎么收场的。
    assert (
        "- 最近 1 次：独立做对" in card
        and "带来问的题" not in card.split("他带这个知识点的题来问过")[0]
    )
    asked = card.split("### 他带这个知识点的题来问过")[1].split("###")[0]
    assert "- 最近问过 1 回：" in asked and "问过一道，点了 2 级提示做出来" in asked
    # 算习惯的时候，带去问的题也不算：只剩练习里那一道。
    assert "- 练过的题还少（1 道），怎么做题还看不出来。" in habits


def test_before_writing_the_summary_the_keeper_sees_what_is_already_known(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"})
        add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        note = add(
            db, student_id=elder.id, kind="observation", text="移项时容易忘记变号", kp_ids=["M6-01"]
        )
        add(
            db,
            student_id=elder.id,
            kind="explanation",
            text="用天平讲移项，他一下就懂了",
            kp_ids=["M6-01"],
        )
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="几何证明不知道从哪里下手",
            kp_ids=["M8-02"],
        )
        # 别的科看出来的不带。
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="第三人称单数忘加 s",
            subject="english",
        )
        shown, ids = memory.known(db, student_id=elder.id, subject="math", kp_ids=["M6-01"])
        assert memory.known(db, student_id=elder.id + 99) == ("", ())
    assert shown.startswith("\n### 你已经知道的关于这个学生的事\n")
    assert "在 same_as 里填它的编号" in shown and "resolved_memory_ids" in shown
    lines = shown.splitlines()[4:]
    # 关于他的在前；和这次练的知识点有关的，跟这次练的关系最近的排前面。每条带着它的编号。
    assert lines[0] == "- [#1] 周三放学晚"
    assert f"- [#{note.id}] 移项时容易忘记变号（一元一次方程）" in lines[1:3]
    assert "用天平讲移项" in lines[1]
    assert not any("第三人称单数" in line for line in lines)
    assert ids[0] < ids[1] and note.id in ids


def test_an_explanation_is_kept_only_when_something_shows_it_worked(container):
    """一道都没做出来、话也没说几句：教练说过的讲法不等于有效的讲法。"""
    summary = SessionSummary(
        memory_notes=[SummaryNote(text="一上来就说不会")],
        effective_explanations=["拿具体数字先试一试", "先画个图看看", "第三种讲法"],
    )
    with container.db.session() as db:
        elder, _ = two_students(db)
        silent = create_session(db, student_id=elder.id, mode="coach")
        add_turn(db, silent, speaker="student", kind="message", text="不会")
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=silent.id, summary=summary
        )
        assert texts(kept) == ["一上来就说不会"]

        # 做出来了一道：讲法记下，最多两条。
        practice = create_session(db, student_id=elder.id, mode="coach")
        done(db, practice, "M6-01")
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=practice.id, summary=summary, kp_ids=["M6-01"]
        )
        assert [item.kind for item in kept] == ["observation", "explanation", "explanation"]

        # 没做出来，可教练讲完他接着说了下去：也说明讲法起了作用。
        talking = create_session(db, student_id=elder.id, mode="coach")
        add_turn(db, talking, speaker="student", kind="message", text="我试试画图")
        add_turn(db, talking, speaker="coach", kind="hint", text="先画个图看看")
        add_turn(db, talking, speaker="student", kind="message", text="画出来懂了")
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=talking.id, summary=summary
        )
        assert [item.kind for item in kept] == ["observation", "explanation", "explanation"]


# ---------- 解题辅导：他带这个知识点的题来问过 ----------


def test_the_card_says_he_brought_this_point_before_and_how_it_went(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"})
        first = create_session(db, student_id=elder.id, mode="photo")
        done(db, first, "M6-01", correct=False, score=0.0, source="photo", error="operation")
        second = create_session(db, student_id=elder.id, mode="photo")
        latest = done(
            db, second, "M6-01", correct=False, score=0.0, source="photo", hint=3, viewed=True
        )
        # 一上来就说“不做了”的那道：没批改、没点提示、没看讲解，不算问过。
        left = create_session(db, student_id=elder.id, mode="photo")
        add_item(db, left, source="photo", kp_ids=["M6-01"], tier=3).status = ItemStatus.SKIPPED
        add(
            db,
            student_id=elder.id,
            kind="explanation",
            text="先问一句“两边同时除以几”",
            kp_ids=["M6-01"],
        )
        # 别的知识点上问过的，和别的孩子问过的，都不算。
        other_point = create_session(db, student_id=elder.id, mode="photo")
        done(db, other_point, "M6-02", source="photo")
        younger_id = db.scalars(select(Student.id).where(Student.name == "老二")).one()
        theirs = create_session(db, student_id=younger_id, mode="photo")
        done(db, theirs, "M6-01", source="photo")
        names = {"M6-01": "一元一次方程"}
        card = learning_card(db, student_id=elder.id, kp_names=names, subject="math")
        now = learning_card(
            db, student_id=elder.id, kp_names=names, subject="math", skip_item=latest.id
        )
    asked = card.split("### 他带这个知识点的题来问过")[1].split("###")[0].splitlines()[1:]
    assert asked[0].startswith("- 最近问过 2 回：")
    # 批改说错在运算失误；看了解答才收场的那回也照实说。
    assert "问过一道，没做出来，错在运算失误；" in asked[0]
    assert "问过一道，没做出来，最后看了解答。" in asked[0]
    # 这个知识点上管用的讲法跟着带来；来回问过还没能自己做出来的，提醒教练换个讲法。
    assert asked[1] == "- 这个知识点上管用的讲法：先问一句“两边同时除以几”"
    assert asked[2].startswith("- 这个知识点他来回问过，都还没能自己做出来")
    # 手上正在问的那一道不算“以前问过”：只剩一回，也就不提醒了。
    asking_now = now.split("### 他带这个知识点的题来问过")[1].split("###")[0].splitlines()[1:]
    assert asking_now[0].startswith("- 最近问过 1 回：") and len(asking_now) == 2
    # 没带着这个知识点的问题来过，就没有这一段。
    with container.db.session() as db:
        fresh = learning_card(db, student_id=elder.id, kp_names={"M6-03": "分数"}, subject="math")
    assert "他带这个知识点的题来问过" not in fresh


def test_in_homework_help_a_reply_the_child_carried_on_from_shows_the_explanation_worked(
    container,
):
    """解题辅导里讲解多半在你一句我一句里给：他问了，教练答了，他接着往下说了，讲法就是起了作用。"""
    summary = SessionSummary(effective_explanations=["顺着他的思路问一句“两边同时除以几”"])
    with container.db.session() as db:
        elder, _ = two_students(db)
        helping = create_session(db, student_id=elder.id, mode="photo")
        add_turn(db, helping, speaker="student", kind="message", text="第二问不会")
        add_turn(db, helping, speaker="coach", kind="message", text="两边同除以 2 试试")
        add_turn(db, helping, speaker="student", kind="message", text="哦，懂了")
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=helping.id, summary=summary
        )
        assert [item.kind for item in kept] == ["explanation"]
        # 教练还没答过，他就先说了：不算。
        early = create_session(db, student_id=elder.id, mode="photo")
        add_turn(db, early, speaker="coach", kind="message", text="先读题")
        add_turn(db, early, speaker="student", kind="message", text="我试试画图")
        assert (
            memory.add_from_summary(db, student_id=elder.id, session_id=early.id, summary=summary)
            == []
        )
        # 练习里这样不算：得是他开口要了提示，或者点了讲解。
        practice = create_session(db, student_id=elder.id, mode="coach")
        add_turn(db, practice, speaker="student", kind="message", text="第二问不会")
        add_turn(db, practice, speaker="coach", kind="message", text="两边同除以 2 试试")
        add_turn(db, practice, speaker="student", kind="message", text="哦，懂了")
        assert (
            memory.add_from_summary(
                db, student_id=elder.id, session_id=practice.id, summary=summary
            )
            == []
        )


# ---------- 止血：讲法不进全局画像，题对得上才想起来；当场收起、早期记录、有效期 ----------


def talked(db, student_id):
    """一场学生开过口的练习。"""
    practice = create_session(db, student_id=student_id, mode="coach")
    add_turn(db, practice, speaker="coach", kind="message", text="这道题你读到了哪些条件？")
    add_turn(db, practice, speaker="student", kind="message", text="不知道从哪儿下手")
    return practice


def test_an_explanation_without_a_point_never_sits_in_the_picture_of_the_child(container):
    """针对某一道具体题的讲法，不占“关于这个学生”的名额；练到的题和它对得上才想起来。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"})
        add(
            db,
            student_id=elder.id,
            kind="explanation",
            text="黎曼猜想的边界：先画临界带，再讲 zeta 函数的零点为什么落在带里",
        )
        add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        card = learning_card(
            db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"}, question="解方程 2x+3=7"
        )
        about = card.split("### 关于这个学生")[1].split("###")[0]
        assert "周三放学晚" in about and "黎曼猜想" not in about
        assert "### 和这次练习有关的记忆" not in card
        related = learning_card(
            db,
            student_id=elder.id,
            kp_names={"M6-01": "name"},
            question="这道题问 zeta 函数的零点为什么都落在临界带里面",
        )
    assert "有效讲法：黎曼猜想的边界" in related


def test_a_loose_note_is_not_dragged_in_by_one_shared_word(container):
    """以前只要共有一个双字就算对得上，一个“方程”就能把不相干的旧事带出来。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"})
        add(db, student_id=elder.id, kind="explanation", text="讲到方程，先问他什么是未知数")
        add(db, student_id=elder.id, kind="interest", text="想知道球队一个赛季最多能拿几分")
        found = recall(
            db,
            student_id=elder.id,
            query="一元一次方程 解方程：一个数的 3 倍加上 6 等于 12",
            kp_ids=["M6-01"],
        )
        assert found == []


def test_a_point_from_the_knowledge_base_that_was_not_practised_stays_on_the_observation(container):
    """练方程时发现他有理数加减不稳：这条该挂在有理数上，不能抹成“关于这个学生”。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"}, {"id": "M5-02", "name": "有理数加减"})
        practice = talked(db, elder.id)
        summary = SessionSummary(
            memory_notes=[
                SummaryNote(text="解方程时发现有理数加减不稳，负号常常弄错", kp_ids=["M5-02"]),
                SummaryNote(text="几何证明知道先把已知条件标出来", kp_ids=["编的-1"]),
            ]
        )
        memory.add_from_summary(
            db,
            student_id=elder.id,
            session_id=practice.id,
            summary=summary,
            kp_ids=["M6-01"],
            subject="math",
        )
        notes = {item.text: item for item in visible(db, student_id=elder.id)}
        shaky = notes["解方程时发现有理数加减不稳，负号常常弄错"]
        assert shaky.kp_ids == ["M5-02"] and shaky.subject == "math"
        assert notes["几何证明知道先把已知条件标出来"].kp_ids == []


def test_saying_it_is_the_same_as_something_known_counts_as_seeing_it_again(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        practice = talked(db, elder.id)
        old = add(
            db,
            student_id=elder.id,
            kind="observation",
            text="跳过引导性的问题，先把边界和能讲的清单摆出来",
        )
        fading = add(
            db,
            student_id=elder.id,
            kind="observation",
            text="做分式方程时漏掉检验",
            kp_ids=["M6-01"],
        )
        summary = SessionSummary(
            memory_notes=[
                SummaryNote(text="不喜欢铺垫，先把清单给他再讲", same_as=[old.id]),
                SummaryNote(text="几何证明知道先把已知条件标出来"),
            ],
            resolved_memory_ids=[fading.id, 999],
        )
        kept = memory.add_from_summary(
            db, student_id=elder.id, session_id=practice.id, summary=summary, kp_ids=["M6-01"]
        )
        assert len(kept) == 2
        assert [item.text for item in visible(db, student_id=elder.id)] == [
            "几何证明知道先把已知条件标出来",
            old.text,
        ]
        assert old.evidence_count == 2
        gone = memory.history(db, student_id=elder.id)[0]
        assert gone.id == fading.id and "已经好了" in gone.hidden_why
        assert restore(db, gone).hidden_at is None and memory.history(db, student_id=elder.id) == []


def test_an_old_note_is_called_early_once_the_point_has_been_practised_steady(container):
    """练到第 4 档以上、最近连着做对 3 次：比那一串连对还早的记录标成早期记录，新的不作数。"""
    with container.db.session() as db:
        elder, _ = two_students(db)
        points(db, {"id": "M6-01", "name": "一元一次方程"})
        old = add(
            db, student_id=elder.id, kind="observation", text="移项时容易忘记变号", kp_ids=["M6-01"]
        )
        old.created_at = utcnow() - timedelta(days=60)
        db.commit()
        add(
            db,
            student_id=elder.id,
            kind="observation",
            text="列方程时会把已知条件抄错",
            kp_ids=["M6-01"],
        )
        for _ in range(2):
            practice = create_session(db, student_id=elder.id, mode="coach")
            attempts = []
            for _ in range(3):
                done(db, practice, "M6-01")
                attempts.append(student_model.Attempt(kp_ids=("M6-01",), tier=3, score=1.0))
            student_model.apply_session(
                db, student_id=elder.id, attempts=attempts, tier_caps={"M6-01": 6}
            )
        row = db.scalar(
            select(StudentKpState).where(
                StudentKpState.student_id == elder.id, StudentKpState.kp_id == "M6-01"
            )
        )
        card = learning_card(db, student_id=elder.id, kp_names={"M6-01": "一元一次方程"})
    assert row.tier >= 4 and row.streak >= 3
    part = card.split("### 和这次练习有关的记忆")[1]
    early = (
        f"- 移项时容易忘记变号（一元一次方程）"
        f"（早期记录：一元一次方程最近连着做对 {row.streak} 次，已经练到第 {row.tier} 档）"
    )
    assert early in part
    assert "- 列方程时会把已知条件抄错（一元一次方程）\n" in part


def test_only_the_newest_explanations_are_kept_for_one_place(container):
    ways = (
        "用天平两边同时拿走来讲移项",
        "把方程两边同时除以同一个数",
        "先画数轴，再把解标上去",
        "代入一个具体数字验证",
        "把含未知数的项挪到左边",
        "用逆运算一步一步倒推",
        "先合并同类项再移项",
    )
    with container.db.session() as db:
        elder, _ = two_students(db)
        for text in ways:
            add(db, student_id=elder.id, kind="explanation", text=text, kp_ids=[])
        assert [item.text for item in visible(db, student_id=elder.id)] == list(reversed(ways[1:]))
        gone = memory.history(db, student_id=elder.id)
        assert [item.text for item in gone] == [ways[0]] and "留最新的几条" in gone[0].hidden_why


def test_a_note_with_an_expiry_stops_being_carried_and_says_why(container):
    with container.db.session() as db:
        elder, _ = two_students(db)
        add(
            db,
            student_id=elder.id,
            kind="fact",
            text="这周期中考试，先保基础",
            expires_at=utcnow() - timedelta(minutes=1),
        )
        add(db, student_id=elder.id, kind="fact", text="周三放学晚")
        card = learning_card(db, student_id=elder.id)
        assert "期中考试" not in card and "周三放学晚" in card
        assert memory.expire(db) == 1
        gone = memory.history(db, student_id=elder.id)[0]
        assert "有效期到了" in gone.hidden_why
        # 家长恢复一条：他要的是重新带给教练，所以有效期也一并撤掉。
        restore(db, gone)
        assert memory.history(db, student_id=elder.id) == []
        assert "这周期中考试" in learning_card(db, student_id=elder.id)


def test_the_expiry_terms():
    now = utcnow()
    assert memory.term_end("长期", now) is None
    assert memory.term_end("30天内", now) - now == timedelta(days=30)
    left = memory.term_end("仅本周", now) - now
    assert timedelta(0) < left <= timedelta(days=7)
