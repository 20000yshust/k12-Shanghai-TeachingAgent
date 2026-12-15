# 作者: Niles Yang，商用必究
"""练习卷的题型：目录对得上卷面，答案按题型对，翻译句里给的词要用到。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.db.migrations import LATEST_VERSION, apply
from app.harness import qtypes as q


def test_every_subject_has_types_for_both_stages_in_a_unique_order():
    for stage in (q.JUNIOR, q.SENIOR):
        for subject in ("math", "physics", "chemistry", "chinese", "english"):
            items = q.types_of(subject, stage)
            assert items, (stage, subject)
            codes = [item.code for item in items]
            names = [item.name for item in items]
            assert len(codes) == len(set(codes)) and len(names) == len(set(names))
            for item in items:
                assert item.note and item.ask and item.most >= item.count >= 1, item.code
                assert item.work in q.WORKS
                # 只有成套的题型才说得出几篇；答案唯一的单题不会是“核对参考答案”以外的成套题。
                if item.group:
                    assert item.check != q.TEXT and not item.fits, item.code
                    assert item.count == 1 or item.most > 1, item.code
                else:
                    assert item.count == item.most == 1, item.code
            # 语文、英语的作文在最后；理科的计算题在最后。
            last = {"math": "解答题", "chinese": "作文", "english": "作文"}.get(subject, "计算题")
            assert names[-1] == last, (stage, subject)


def test_the_stage_follows_the_grade():
    assert q.stage_of(6) == q.stage_of(9) == q.JUNIOR
    assert q.stage_of(10) == q.stage_of(12) == q.SENIOR


def test_the_types_that_need_a_certain_kind_of_point_name_one_that_exists():
    """语文的默写、基础知识只配某种知识点：那几种知识点的名字，知识库里真的有。"""
    from app.kb import loader

    names = [
        point.name
        for grade in loader.read_subject("chinese").grades
        for chapter in grade.chapters
        for point in chapter.points
    ]
    for item in q.CHINESE_JUNIOR:
        if item.fits:
            assert any(name.startswith(item.fits) for name in names), item.code
            assert q.suits(item, item.fits[0] + "：《七律·长征》")
            assert not q.suits(item, "方程的概念")


@pytest.mark.parametrize(
    ("check", "left", "right", "said"),
    [
        # 选择题、多选题：对开头的字母。
        (q.LETTERS, "B", "B", ""),
        (q.LETTERS, "B", "C", q.DIFFERENT),
        (q.LETTERS, "B", "B. because it is cheap", ""),
        (q.LETTERS, "A、C", "AC", ""),
        (q.LETTERS, "A、C", "A C", ""),
        (q.LETTERS, "A、C", "A、B", q.DIFFERENT),
        (q.LETTERS, "B", "x=2", q.DIFFERENT),
        (q.LETTERS, "A dog is cute", "A cat is cute", q.DIFFERENT),  # A 不是选项，是冠词
        # 按小问编号作答的：逐个对。
        (q.PARTS, "(1) B；(2) D", "(1) B；(2) D", ""),
        (q.PARTS, "(1) B；(2) D", "(1) B；(2) A", "第 2 题对不上"),
        (q.PARTS, "(1) A；(2) B", "AB", ""),
        (q.PARTS, "1-5 BACAD 6-10 CCDAB", "BACADCCDAB", ""),
        (q.PARTS, "1.B 2.A 3.C", "(1) B；(2) A；(3) D", "第 3 题对不上"),
        (q.PARTS, "(1) 明月别枝惊鹊；(2) 清风半夜鸣蝉", "(1) 明月别枝惊鹊；(2) 清风半夜鸣蝉。", ""),
        (q.PARTS, "(1) doesn't；(2) Has", "(1) does not；(2) Has", "第 1 题对不上"),
        (q.PARTS, "(1) doesn't；(2) Has", "(1) doesn't；(2) has", ""),
        (q.PARTS, "5 牛顿", "(1) 5 牛顿", ""),
        (q.PARTS, "(1) 5牛顿；(2) 10瓦", "5 牛顿；10 瓦", q.COUNT_OFF),
        (q.PARTS, "(1) A；(2) B", "(1) A", q.COUNT_OFF),
        # 一个答案的：整句对，1/2 和 0.5 是一个意思。
        (q.TEXT, "$x=\\frac{1}{2}$", "$x=0.5$", ""),
        (q.TEXT, "$x=2$", "$x=3$", q.DIFFERENT),
        # 答案不唯一的题不比答案。
        (q.REVIEW, "(1) A；(2) 一段赏析", "(1) B；(2) 另一段赏析", ""),
    ],
)
def test_answers_are_compared_the_way_the_type_says(check, left, right, said):
    assert q.agree(check, left, right) == said


@pytest.mark.parametrize(
    ("left", "right", "said"),
    [
        (
            "(1) B；(2) It is cheap.",
            "(1) A；(2) Because it is cheap.",
            "第 1 题的选项和验题员选的不一样",
        ),
        ("(1) B；(2) It is cheap.", "(1) B；(2) Because it is cheap.", ""),
        ("(1) 融入了作者的情感", "(1) 表达了作者的不舍", ""),
        ("(1) B；(2) It is cheap.", "(2) It's cheap because…", ""),
    ],
)
def test_reviewed_items_only_clash_over_choice_letters(left, right, said):
    assert q.clash(left, right) == said


def test_a_translation_has_to_use_the_words_it_gives():
    stem = (
        "(1) 他很诚实。(honest)\n(2) 我们去了公园。(go)\n"
        "(3) 越来越多的学生喜欢上网课。(more and more)"
    )
    good = (
        "(1) He is honest.\n(2) We go to the park.\n(3) More and more students like online courses."
    )
    assert (
        q.missing_given(
            stem,
            good,
        )
        == ""
    )
    wrong = "(1) He is honest.\n(2) We went to the park.\n(3) Students like online courses."
    assert q.missing_given(stem, wrong) == "第 2 句没用上（go）；第 3 句没用上（more and more）"
    # 答案没按小问写，就说不清哪句没用上：不拦。
    assert q.missing_given(stem, "He is honest.") == ""


def test_types_are_resolved_in_paper_order_and_silly_counts_are_refused():
    wanted = q.resolve({"writing": 1, "reading": 2}, "english", q.JUNIOR)
    assert [(item.name, count) for item, count in wanted] == [("阅读理解", 2), ("作文", 1)]
    assert q.resolve({}, "english", q.JUNIOR) == []
    for counts, said in (
        ({"reading": 9}, "「阅读理解」最多出 4 道"),
        ({"writing": 2}, "「作文」最多出 1 道"),
        ({"reading": 0}, "[]"),
        ({"sixfour": 1}, "有题型这一科不考，换一个试试"),
    ):
        try:
            found = q.resolve(counts, "english", q.JUNIOR)
        except q.QTypeError as error:
            assert str(error) == said, counts
        else:
            assert found == [] and said == "[]", counts


def test_each_point_starts_with_the_type_that_fits_it():
    recite, basics = q.CHINESE_JUNIOR[0], q.CHINESE_JUNIOR[1]
    poem, words = "古诗文默写：《七律·长征》", "字词积累：第二单元（字音字形、词语成语）"
    # 配的先出；第二道再出另一种。
    assert [q.pick([recite, basics], poem, round_, 0).name for round_ in (0, 1)] == [
        "默写",
        "基础知识",
    ]
    assert [q.pick([recite, basics], words, round_, 0).name for round_ in (0, 1)] == [
        "基础知识",
        "默写",
    ]
    # 都配的题型：几个知识点错开来，一起把每种都出到。
    kinds = [item for item in q.MATH if item.single]
    got = [q.pick(kinds, "一元一次方程", round_, at).name for at in range(2) for round_ in range(2)]
    assert got == ["选择题", "填空题", "填空题", "解答题"]
    assert [q.pick(kinds, "一元一次方程", round_, 0).name for round_ in range(3)] == [
        "选择题",
        "填空题",
        "解答题",
    ]


def test_a_version_11_database_gets_the_sheet_columns_and_keeps_its_sheets(tmp_path):
    """v12：练习卷记下勾的题型。v11 的库里以前开的卷子还在，新列是空的。"""
    engine = create_engine(f"sqlite:///{tmp_path / 'v11.db'}")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)")
        )
        connection.execute(text("INSERT INTO app_meta VALUES ('schema_version', '11')"))
        connection.execute(text("CREATE TABLE worksheets (id INTEGER PRIMARY KEY, title VARCHAR)"))
        connection.execute(text("INSERT INTO worksheets (title) VALUES ('薄弱点练习卷：方程')"))
        connection.execute(
            text("CREATE TABLE worksheet_items (id INTEGER PRIMARY KEY, worksheet_id INTEGER)")
        )
        connection.execute(text("INSERT INTO worksheet_items (worksheet_id) VALUES (1)"))

    assert apply(engine) == LATEST_VERSION == 19

    inspector = inspect(engine)
    assert {"kp_ids", "qtypes"} <= {c["name"] for c in inspector.get_columns("worksheets")}
    assert "qtype" in {c["name"] for c in inspector.get_columns("worksheet_items")}
    with Session(engine) as session:
        assert session.execute(text("SELECT title, kp_ids, qtypes FROM worksheets")).one() == (
            "薄弱点练习卷：方程",
            "[]",
            "{}",
        )
        assert session.execute(text("SELECT qtype FROM worksheet_items")).scalar() == ""
    assert apply(engine) == LATEST_VERSION == 19  # 再跑一次不会重复加列
    assert [c["name"] for c in inspector.get_columns("worksheets")].count("qtypes") == 1
