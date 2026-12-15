# 作者: Niles Yang，商用必究
"""真题库：自带的卷子和家长放的卷子都读得出来，考点频次是程序数的，考点能对上知识地图里的知识点。"""

from __future__ import annotations

import pytest

from app.exams import ingest, loader, patterns


def test_the_shipped_papers_load_and_say_where_they_came_from():
    groups = {(row["stage"], row["subject"]): row["papers"] for row in loader.catalogue()}
    assert len(groups) == 10  # 中考 3 科、高考 7 科；上海不公开发卷，收得到文字版的就这些
    math = loader.papers("math", "中考")
    assert len(math) == 1
    paper = math[0]
    # 2026 年的中考数学卷是文字版、全的：24 题，各题分数加起来是满分。
    assert (paper.year, paper.kind, paper.complete) == (2026, "公开转录", True)
    assert len(paper.questions) == 24 and paper.full_score == paper.total == 150
    assert [question.score for question in paper.questions][-7:] == [10, 10, 10, 12, 13, 13, 14]
    assert "math.cc" in paper.source and paper.quality
    assert paper.questions[23].kps == ["圆"] and paper.questions[23].figure
    # 春考、秋考是两份；回忆版说清是回忆版，不全的说清不全。
    assert loader.find("math", "高考", 2026, "秋考").questions[0].kps == ["集合"]
    assert loader.find("math", "高考", 2026) is None
    recalled = loader.find("chinese", "中考", 2026)
    assert recalled.kind == "回忆版" and recalled.complete is False
    # 网页上现代文两篇的小题分数各少 1 分：照原文录入，加起来是 148，页面上照实说。
    assert loader.find("chinese", "中考", 2024).full_score == 148
    assert loader.find("chinese", "中考", 2024).kind == "公开转录"
    assert all(
        "扫码" not in question.stem for question in loader.find("chinese", "中考", 2024).questions
    )
    assert loader.problems() == []
    shown = loader.find("geography", "高考", 2026, "秋考").shown()
    assert [section["name"] for section in shown["sections"]][:1] == ["F1赛道与世界地理"]
    assert shown["sections"][1]["questions"][0]["at"] == 7  # 卷面上接着数，是第 7 道


def test_a_paper_the_parent_drops_in_wins_and_a_broken_file_stops_nothing(tmp_path):
    before = loader.user_dir()
    loader.configure(tmp_path)
    try:
        assert [paper.year for paper in loader.papers("math", "中考")] == [2026]
        folder = tmp_path / "exams"
        folder.mkdir()
        text = (loader.DATA_DIR / "zhongkao" / "math-2026.yaml").read_text(encoding="utf-8")
        # 同一年同一份，家长放的顶替自带的（家长改过题目的，以改过的为准）。
        (folder / "mine.yaml").write_text(
            text.replace("数学试卷", "数学试卷（家长校对过）"), encoding="utf-8"
        )
        assert loader.latest("math", "中考").title.endswith("（家长校对过）")
        # 卷子里写的年份才算，文件名不要紧；新的排在前面。
        (folder / "older.yaml").write_text(
            text.replace("year: 2026", "year: 2027").replace("complete: true", "complete: false"),
            encoding="utf-8",
        )
        assert [paper.year for paper in loader.papers("math", "中考")] == [2027, 2026]
        # 只有全的卷子才拿去定卷面的结构。
        assert loader.latest("math", "中考").year == 2026
        (folder / "broken.yaml").write_text("stage: 中考\nsubject: math\n", encoding="utf-8")
        assert [paper.year for paper in loader.papers("math", "中考")] == [2027, 2026]
        assert len(loader.problems()) == 1 and "broken.yaml" in loader.problems()[0]
    finally:
        loader.configure(before)


def test_patterns_are_counted_from_the_papers():
    report = patterns.examine("math", "中考")
    assert (report.questions, report.labelled) == (24, 24)
    twice = {hot.tag for hot in report.hot[:4]}
    assert {"相似三角形", "一元二次方程", "一次函数"} <= twice
    where = next(hot for hot in report.hot if hot.tag == "相似三角形")
    assert where.papers == ("2026",) and "第 16 题" in where.where and "第 22 题" in where.where
    seen = patterns.at(report, 24, 24)[0]
    assert (seen.paper, seen.number, seen.tags, seen.parts) == ("2026", 24, ("圆",), 2)
    assert patterns.describe(seen) == "2026 年卷第 24 题考的是：圆（2 小问）"
    # 卷面题数和真题不一样（以前的卷子 25 道）：按前后位置折算，最后一道还是对到最后一道。
    assert patterns.at(report, 25, 25)[0].number == 24 and patterns.at(report, 1, 25)[0].number == 1
    # 没有真题的科目：什么都没数出来，页面上照实说没有。
    empty = patterns.examine("history", "中考")
    assert not empty.available and empty.questions == 0 and patterns.at(empty, 3, 12) == ()


def test_a_topic_matches_the_knowledge_points_it_is_part_of():
    assert patterns.matches("圆", "圆心角、弧、弦、弦心距")
    assert patterns.matches("垂径定理", "垂径定理")
    assert patterns.matches("解直角三角形", "解直角三角形的应用")
    assert not patterns.matches("圆", "垂径定理")
    assert not patterns.matches("", "实数")
    assert patterns.verbs("求证：$\\angle A=\\angle B$。") == "求证"
    assert patterns.verbs("如图，连接 $AB$。求 $AB$ 的长，并说明理由。") == "求、说明理由"


def test_the_written_down_layout_is_found_by_section_and_position():
    book = patterns.notes("math", "中考")
    assert len(book.sections) == 24 and book.basis
    last = patterns.note_for(book, "解答题（本大题共 7 小题，满分 82 分）", 7)
    assert last.topics[0] == "垂径定理" and "压轴" in last.how
    assert patterns.note_for(book, "选择题", 7) is None  # 选择题只有 6 道
    assert patterns.note_for(patterns.notes("math", "高考"), "填空题", 1).topics[0] == "集合"
    assert patterns.notes("history", "中考") is None
    assert patterns.note_for(None, "选择题", 1) is None
    shown = patterns.shown(patterns.examine("math", "中考"), book)
    assert shown["available"] and shown["questions"] == 24 and len(shown["rows"]) == 24
    assert shown["hot"][0]["tag"] and shown["papers"][0]["year"] == 2026


def test_the_papers_and_the_patterns_can_be_read_over_http(client):
    catalogue = client.get("/api/exams/catalogue").json()
    assert len(catalogue["groups"]) == 10 and catalogue["problems"] == [] and catalogue["folder"]
    paper = client.get(
        "/api/exams/paper", params={"subject": "math", "stage": "中考", "year": 2026}
    )
    assert paper.status_code == 200
    body = paper.json()
    assert (body["count"], body["kind"], body["total"]) == (24, "公开转录", 150)
    assert body["sections"][0]["questions"][0]["stem"].startswith("下列选项中，是无理数的是")
    assert body["sections"][2]["questions"][-1]["kps"] == ["圆"]
    assert (
        client.get(
            "/api/exams/paper", params={"subject": "math", "stage": "中考", "year": 2025}
        ).status_code
        == 404
    )
    rules = client.get("/api/exams/patterns", params={"subject": "math", "stage": "中考"}).json()
    assert rules["available"] and rules["labelled"] == 24 and rules["notes"]
    assert rules["hot"][0]["tag"] and len(rules["rows"]) == 24
    nothing = client.get(
        "/api/exams/patterns", params={"subject": "history", "stage": "中考"}
    ).json()
    assert nothing["available"] is False and nothing["hot"] == [] and nothing["rows"] == []


PASTED = """2025 年上海市初中学业水平考试 数学试卷
（考试时间 100 分钟，满分 150 分）
一、选择题（本大题共 2 题，每题 4 分，满分 8 分）
1. 下列各数中最小的是（　）
A. -2　　B. -1
2. 如图，直线 a∥b，那么 ∠1 的度数是（ ）（4 分）
二、解答题（共 14 分）
3.（本题 6 分）解方程组。
4.（本题 8 分）一根 2.5 米长的竹竿……"""
NOT_A_PAPER = "随便写的几段话，不像一份卷子：没有题号，也没有大题，更没有分值。"


def test_a_pasted_paper_is_cut_up_for_a_look_before_it_is_saved(tmp_path):
    before = loader.user_dir()
    loader.configure(tmp_path)
    try:
        draft = ingest.Draft(subject="math", stage="中考", year=2025, text=PASTED)
        cut = ingest.preview(draft)
        assert (cut["count"], cut["minutes"], cut["total"]) == (4, 100, 150)
        first, second = cut["sections"]
        assert first["name"] == "选择题" and "本大题共 2 题" in first["note"]
        assert [question["number"] for question in first["questions"]] == [1, 2]
        assert first["questions"][1]["figure"] and first["questions"][1]["score"] == 4
        # 题里没写分值、大题后面写着“每题 4 分”的，照大题的算。
        assert first["questions"][0]["score"] == 4 and cut["unscored"] == 0
        assert cut["title"] == "2025 年上海中考数学卷"
        # 小问没分开记分、只写“本题 8 分”的，照“本题”算；一行从“2.5 米”开头的不算第 2 题。
        assert [question["score"] for question in second["questions"]] == [6, 8]
        assert "2.5 米" in second["questions"][1]["head"]
        # 只看没存：题库里还是没有 2025 年的卷子。
        assert [paper.year for paper in loader.papers("math", "中考")] == [2026]
        saved = ingest.save(draft)
        assert saved.questions[1].figure and saved.questions[1].kps == [] and saved.total == 150
        assert saved.quality  # 家长没写哪里可能不准，替他说一句实话
        # 存下来的读得回来、和切出来的一样，题库里 newest first。
        assert loader.find("math", "中考", 2025) == saved
        assert [paper.year for paper in loader.papers("math", "中考")] == [2026, 2025]
        with pytest.raises(ingest.IngestError, match="没切出题来"):
            ingest.preview(ingest.Draft(subject="math", stage="中考", year=2024, text=NOT_A_PAPER))
    finally:
        loader.configure(before)


def test_a_pasted_paper_goes_in_over_http_and_bad_ones_are_refused_in_plain_words(client):
    asked = {
        "subject": "math",
        "stage": "中考",
        "year": 2025,
        "title": "2025 年上海中考数学卷",
        "kind": "回忆版",
        "source": "家长从网上复制的",
        "text": PASTED,
    }
    pick = {"subject": "math", "stage": "中考", "year": 2025}
    cut = client.post("/api/exams/split", json=asked)
    assert cut.status_code == 200 and cut.json()["count"] == 4
    before = client.get("/api/exams/paper", params=pick)
    assert before.status_code == 404  # 只看没存
    added = client.post("/api/exams/papers", json=asked)
    assert added.status_code == 201
    assert added.json()["file"] == "math-2025.yaml"
    paper = client.get("/api/exams/paper", params=pick)
    assert paper.status_code == 200 and paper.json()["count"] == 4
    groups = {
        (row["stage"], row["subject"]): row["papers"]
        for row in client.get("/api/exams/catalogue").json()["groups"]
    }
    assert [(paper["year"], paper["kind"]) for paper in groups[("中考", "math")]] == [
        (2026, "公开转录"),
        (2025, "回忆版"),
    ]
    rules = client.get("/api/exams/patterns", params={"subject": "math", "stage": "中考"}).json()
    # 新卷子没标考点：卷子列进去，考点频次不添乱。
    assert len(rules["papers"]) == 2 and rules["labelled"] == 24
    refused = client.post("/api/exams/split", json={**asked, "text": NOT_A_PAPER})
    assert refused.status_code == 422 and "没切出题来" in refused.json()["detail"]
    other = client.post("/api/exams/split", json={**asked, "subject": "cooking"})
    assert other.status_code == 422 and "不收" in other.json()["detail"]
    spring = client.post("/api/exams/split", json={**asked, "season": "春考"})
    assert spring.status_code == 422 and "春考" in spring.json()["detail"]
