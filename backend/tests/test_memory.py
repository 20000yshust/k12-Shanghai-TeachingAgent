"""教练的记忆：存得住、想得起来，而且一个孩子的记忆绝不会出现在另一个孩子的卡片上。"""

from __future__ import annotations

from app.agents.schemas import SessionSummary, SummaryNote
from app.db.models import Student
from app.harness import memory, student_model
from app.harness.memory import add, learning_card, recall, similarity, visible
from app.harness.store import create_session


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
