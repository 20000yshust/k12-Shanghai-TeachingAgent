# 作者: Niles Yang，商用必究
"""问怎么用：使用指导抽成段落、找相关的段落、向导照着答、没模型时给段落、家长通过接口问。"""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.agents.roles import GUIDE, thinking_for
from app.db.models import DecisionRow
from app.harness import guide
from app.llm.scripted import ScriptedProvider
from app.llm.types import LLMError, Thinking
from app.llm.usage import utcnow
from tests.test_api_practice import App
from tests.test_engine import js, no_wait, text_of


def reply(text: str, *sections: str) -> str:
    """向导按格式回的一句话。"""
    return js({"reply": text, "sections": list(sections)})


def desk_with(
    *replies: str, errors: list | None = None, now=None
) -> tuple[guide.Desk, ScriptedProvider]:
    provider = ScriptedProvider(list(replies), errors=errors)
    return guide.Desk(provider=provider, sleep=no_wait, now=now), provider


# ---------- 抽取 ----------


def test_the_real_guide_page_is_read_in_full():
    """正文只有一份（guide.md）：页面照它显示，这里照它回答。页面怎么排版都不影响这里读。"""
    assert guide.GUIDE_SOURCE.name == "guide.md"
    book = guide.load()
    source = guide.GUIDE_SOURCE.read_text(encoding="utf-8")
    # 小节和目录里的一样多、顺序一样、标题一样。目录加了小节、正文却是空的，这里会知道。
    toc = guide.outline(source)
    contents = guide.contents(book)
    assert [key for key, _ in contents] == [key for key, _ in toc] + ["later"]
    assert [title[:3] for _, title in contents[:-1]] == [label[:3] for _, label in toc]
    assert len(toc) == 22
    # 写法上的硬规矩：大标题那一行都写得对，常见问题开一个关一个，正文里没有尖括号。
    assert all(guide.HEADER.match(line) for line in source.splitlines() if line.startswith("## "))
    assert source.count(":::faq ") == sum(line.strip() == ":::" for line in source.splitlines())
    assert "<" not in source.split("-->", 1)[1] and not any(
        ">" in line[1:] for line in source.split("-->", 1)[1].splitlines()
    )
    assert len(book) > 50
    for passage in book:
        assert passage.blocks, passage.name
        assert not any(char in passage.text for char in "{}<>"), passage.name
    joined = "\n".join(passage.text for passage in book)
    # 按钮的名字带着「」，清单里一项的小标题带着【】。
    assert "「拍我的作答」" in joined
    assert "【试卷。】把孩子考过的卷子录进来" in joined
    # 模拟考试只管出卷：使用指导里不提计时、交卷。
    mock = "\n".join(p.text for p in book if p.id == "mocks")
    assert "【卷面。】" in mock and "【导出。】" in mock
    assert "开始计时" not in mock and "交卷" not in mock
    # 页面上现算的两张表，给模型看时填上了真数。
    assert "第 6 档" in guide.filled(next(p for p in book if p.id == "difficulty").text)
    rhythm = next(p for p in book if p.id == "rhythm").text
    assert "一次练习按 20 分钟排题，一天按 30 分钟排" in guide.filled(rhythm)
    # 不设时长上限：页面上不再有“练够了”“到点结束”的说法。
    assert "一天练多少次都行" in rhythm and "练得够多了" not in joined
    # 写死的表一行一项。
    assert "出第 3 档的题：十几到二十几秒" in next(p for p in book if p.id == "waiting").text


def test_a_section_that_no_longer_reads_cleanly_means_no_guide_at_all():
    # 正文里混进了程序里的东西（花括号）：宁可当使用指导是空的，不给模型看半截记号。
    broken = "## 甲 {#a}\n\n还剩 {count} 个\n"
    assert guide.extract(broken) == ()
    bare = "## 甲 {#a}\n"
    assert guide.extract(bare) == ()
    # 没有编号的那一节页面上有，这里不读（开头那张“页面搬家了”的卡片）。
    outside = "## 没有编号\n\n不读。\n\n## 有 {#a}\n\n读。\n"
    assert [passage.text for passage in guide.extract(outside)] == ["读。"]


def test_tables_item_titles_and_buttons_are_read_the_way_they_appear():
    source = (
        "## 甲 {#x}\n\n开头\n\n### 乙\n\n"
        "1. **第一步。**先点[[开始]]。\n\n"
        "| 在做什么 | 多久 |\n| --- | --- |\n| 出题 | 十几秒 |\n\n"
        ":::faq 照片读错了\n确认卡上直接改。\n:::\n"
    )
    faq, passage = guide.extract(source)
    assert (passage.id, passage.title, passage.heading) == ("x", "甲", "乙")
    assert passage.blocks == ("开头", "【第一步。】先点「开始」。", "出题：十几秒")
    assert (faq.heading, faq.question, faq.text) == ("照片读错了", "照片读错了", "确认卡上直接改。")


def test_a_changed_guide_page_is_read_again(tmp_path, monkeypatch):
    source = tmp_path / "guide.md"
    monkeypatch.setattr(guide, "GUIDE_SOURCE", source)
    page = "## 甲 {#a}\n\n正文。\n"  # 大标题那行里有花括号，所以不用 format，直接换字
    source.write_text(page.replace("正文", "第一版"), encoding="utf-8")
    assert [passage.text for passage in guide.load()] == ["第一版。"]
    # 改了内容，修改时间也跟着变。
    before = source.stat()
    source.write_text(page.replace("正文", "第二版"), encoding="utf-8")
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
    assert [passage.text for passage in guide.load()] == ["第二版。"]
    source.unlink()
    assert guide.load() == ()


def test_escaped_marks_grey_paragraphs_and_links_read_like_the_page_shows_them():
    source = (
        "## 甲 {#a}\n\n> 灰字里有个 \\* 号，还有一行 `x^2`。\n\n"
        "| 名字 | 说明 |\n| --- | --- |\n| a \\| b | 第二格 |\n\n"
        "[回到今天](/today)或者看[说明](https://example.com/x)。\n"
    )
    (passage,) = guide.extract(source)
    assert passage.blocks == (
        "灰字里有个 * 号，还有一行 x^2。",
        "a | b：第二格",
        "回到今天或者看说明。",
    )


def test_a_section_marked_with_a_feature_is_only_read_while_the_feature_is_on(
    tmp_path, monkeypatch
):
    """标了 feature= 的节：功能没开，页面上不显示，这里也不读；开着的功能变了，读过的那一份作废。"""
    source = "## 甲 {#a}\n\n一直有的。\n\n## 乙 {#b feature=模拟考试}\n\n开着才有的。\n"
    on = [False]

    def shown(feature: str) -> bool:
        return feature != "模拟考试" or on[0]

    # 平时问的是应用里开着哪些功能（app/plugins.py）。
    monkeypatch.setattr(guide, "_shown", lambda feature: shown(feature))
    assert [passage.text for passage in guide.extract(source)] == ["一直有的。"]
    assert [key for key, _ in guide.outline(source)] == ["a"]
    on[0] = True
    assert [passage.text for passage in guide.extract(source)] == ["一直有的。", "开着才有的。"]
    assert [key for key, _ in guide.outline(source)] == ["a", "b"]
    # 调用方自己说的算：读文件那一条路认的是文件，功能换了以后，之前读过的那一份不能接着用。
    on[0] = False
    assert [passage.text for passage in guide.extract(source, shown=lambda feature: True)] == [
        "一直有的。",
        "开着才有的。",
    ]
    file = tmp_path / "guide.md"
    file.write_text(source, encoding="utf-8")
    monkeypatch.setattr(guide, "GUIDE_SOURCE", file)
    assert [passage.id for passage in guide.load()] == ["a"]
    on[0] = True
    assert [passage.id for passage in guide.load()] == ["a"]  # 文件没变，读的还是旧的
    guide.forget()
    assert [passage.id for passage in guide.load()] == ["a", "b"]


# ---------- 找段落 ----------

# (问法, 该对上的小节, 该对上的小标题；空的是整节)
FIRST = [
    ("密钥在哪里填", "setup", "接上模型"),
    ("怎么接上模型", "setup", "接上模型"),
    ("怎么把孩子的卷子录进来", "parent", "试卷"),
    ("一次练多久", "rhythm", ""),
    ("出题要等多久", "waiting", ""),
    ("怎么拍照效果最好", "photo", ""),
    ("怎么给孩子升年级", "promote", ""),
    ("怎么改孩子的年级", "promote", ""),
    ("难度档位是怎么变的", "difficulty", ""),
    ("周计划怎么定", "today", "周计划"),
    ("错题本怎么复习", "review", "怎么复习"),
    ("补漏诊断是什么", "diagnosis", ""),
    ("试卷讲评从哪里开始", "paper-review", ""),
    ("组合题怎么开", "combo", "怎么开"),
    ("练习暂停了怎么办", "faq", "练习暂停了"),
    ("怎么切换到另一个孩子", "faq", "正在练"),
    ("语文作文能练吗", "later", ""),
    ("能不能把数据导出来", "later", ""),
    ("数据存在哪个目录，怎么备份", "parent", "运行状态"),
    ("档案在哪建", "parent", "学生档案"),
]
SOMEWHERE = [
    ("试卷怎么上传", "parent", "试卷"),
    ("卷子怎么录", "parent", "试卷"),
    ("学科画像的分是怎么算的", "profile", ""),
    ("第6档的题是什么样的", "difficulty", ""),
    ("周报在哪里看", "faq", "没看到周报"),
    ("押题卷怎么出", "exams", ""),
    ("怎么往真题库里加卷子", "exams", ""),
    ("做到一半想问问教练", "practice", ""),
]
NOWHERE = ["股票怎么开户", "python 怎么安装", "比特币能买吗", "附近有什么好吃的"]


@pytest.mark.parametrize(("question", "key", "heading"), FIRST, ids=[row[0] for row in FIRST])
def test_the_passage_that_answers_comes_first(question, key, heading):
    found = guide.search(guide.load(), question)
    assert found, question
    best = found[0]
    assert best.id == key
    assert heading in best.heading


@pytest.mark.parametrize(
    ("question", "key", "heading"), SOMEWHERE, ids=[row[0] for row in SOMEWHERE]
)
def test_the_passage_that_answers_is_among_the_first_few(question, key, heading):
    found = guide.search(guide.load(), question)
    assert any(passage.id == key and heading in passage.heading for passage in found)


@pytest.mark.parametrize("question", NOWHERE, ids=NOWHERE)
def test_asking_about_something_the_guide_never_mentions_finds_nothing(question):
    assert guide.search(guide.load(), question) == []


def test_the_way_a_parent_says_it_matches_the_way_the_guide_writes_it():
    book = guide.load()
    # 家长说“密码”，使用指导里写的是“密钥”。
    assert guide.search(book, "密码在哪填")[0].name == "开始之前 › 接上模型"
    # “周报在哪里看”不会因为“里看”两个字被带到“数据放在哪个目录”那一段去。
    assert guide.search(book, "周报在哪里看")[0].id != "parent"


def test_a_short_follow_up_is_looked_up_together_with_the_question_before():
    book = guide.load()
    # 单问这一句，对不上任何一段：“改”和“错”太常见，“录”只有一个字。
    before = [(passage.id, passage.heading) for passage in guide.search(book, "录错了怎么改")]
    assert ("parent", "试卷") not in before
    after = guide.search(book, "录错了怎么改", before="怎么把孩子的卷子录进来")
    assert ("parent", "试卷") in [(passage.id, passage.heading) for passage in after]


def test_at_most_a_handful_of_passages_within_a_budget():
    found = guide.search(guide.load(), "孩子")
    assert 0 < len(found) <= guide.FOUND
    assert sum(len(guide.filled(passage.text)) for passage in found) <= guide.BUDGET


# ---------- 应用现在的状态 ----------


def test_the_guide_hears_what_is_ready_and_what_waits_not_how_the_children_did(tmp_path):
    app = App(tmp_path)
    child = app.child("陈舟", nickname="小舟", grade=8)
    note = app.client.post(
        "/api/memory",
        json={
            "student_id": child["id"],
            "kind": "fact",
            "text": "只在周三踢完球以后愿意练分数运算",
        },
    )
    assert note.status_code == 201
    with app.container.db.session() as db:
        lines = guide.status(db, model="模型：测试")
    app.close()
    # 只有：模型、载了哪几科、孩子叫什么几年级学哪几科、初始化做到哪。练习里的事一个字都不给。
    assert lines == [
        "模型：测试",
        "知识地图：数学（230 个知识点）已经载入；"
        "语文、英语、物理、化学、生命科学、地理、历史、思想政治还没载入",
        "孩子 小舟：八年级（初二），学数学、语文、英语、物理、化学、生命科学、地理、历史、思想政治"
        "；初始化还差一步：数学：学校讲到哪了",
    ]


# ---------- 把关 ----------


def test_sections_must_exist_and_only_a_few_are_kept():
    proposal = guide.GuideAnswer(reply="去「试卷」。", sections=["parent", "parent", "nope", "faq"])
    checked, notes = guide.check_guide_answer(proposal, known=["parent", "faq", "setup"])
    assert checked.sections == ["parent", "faq"]
    assert checked.reply == "去「试卷」。"
    assert notes == []


def test_links_are_dropped_and_the_parent_is_told():
    proposal = guide.GuideAnswer(reply="看这里 https://example.com/how-to 。", sections=[])
    checked, notes = guide.check_guide_answer(proposal, known=[])
    assert checked.reply == "看这里 。"
    assert notes == ["回答里的链接没放出来：这里只讲使用指导里写着的，不给网址。"]


def test_a_reply_that_labels_the_child_is_thrown_out():
    proposal = guide.GuideAnswer(reply="你家孩子很聪明，点「练这个」就行。", sections=[])
    checked, notes = guide.check_guide_answer(proposal, known=[])
    assert checked.reply == ""
    assert notes == ["这句回答里带着评价孩子的话，没放出来。"]


def test_an_overlong_reply_is_cut():
    proposal = guide.GuideAnswer(reply="字" * 1600, sections=[])
    checked, notes = guide.check_guide_answer(proposal, known=[])
    assert checked.reply == "字" * guide.REPLY_MAX + "……"
    assert notes == ["回答太长，后面的略去了。"]


# ---------- 问答 ----------


async def test_with_a_model_the_guide_answers_from_what_was_found():
    desk, provider = desk_with(reply("在左侧栏“家长”里点「试卷」。", "parent", "nope"))
    answer = await desk.ask(status=["模型：已经接上"], question="怎么把孩子的卷子录进来")
    assert answer["fallback"] is False and answer["notes"] == []
    assert answer["reply"] == "在左侧栏“家长”里点「试卷」。"
    assert answer["sections"] == [{"id": "parent", "title": "家长看哪里"}]
    assert [passage["heading"] for passage in answer["passages"]][0] == "试卷"
    system, user = provider.seen[0]
    asked = text_of(user)
    # 它只看得到：有哪些小节、状态、找到的几段、这一问。
    assert "向导" in text_of(system)
    assert "parent：家长看哪里" in asked
    assert "## 应用现在的状态（程序查出来的）\n- 模型：已经接上" in asked
    assert "【家长看哪里 › 试卷】（parent）\n【试卷。】把孩子考过的卷子录进来" in asked
    assert "## 这次的问题\n怎么把孩子的卷子录进来" in asked
    # 答的是“这个怎么用”，答错了家长白忙一场：用最高档思考。
    assert provider.thinking_seen == [Thinking(enabled=True, effort="high")]
    assert thinking_for(GUIDE) == Thinking(enabled=True, effort="high")


async def test_without_a_model_the_passages_stand_in():
    calls: list = []

    async def spy(*args, **options):  # pragma: no cover - 调到了就是错
        calls.append(args)
        raise AssertionError("没接模型时不该调模型")

    provider = ScriptedProvider([])
    provider.chat = spy  # type: ignore[method-assign]
    desk = guide.Desk(provider=None)
    answer = await desk.ask(status=[], question="怎么把孩子的卷子录进来")
    assert calls == []
    assert answer["fallback"] is True
    assert answer["reply"].startswith("现在还没接上模型，没法用话回答。")
    assert [passage["heading"] for passage in answer["passages"]][0] == "试卷"
    assert answer["sections"][0] == {"id": "parent", "title": "家长看哪里"}


@pytest.mark.parametrize(
    ("replies", "errors"),
    [
        ([], [LLMError("密钥不对")]),
        (["这不是 JSON"], None),
        ([js({"reply": "", "sections": []})], None),
    ],
    ids=["接口报错", "没按格式回话", "回了个空的"],
)
async def test_when_the_model_fails_or_says_nothing_the_passages_stand_in(replies, errors):
    desk, _ = desk_with(*replies, errors=errors)
    answer = await desk.ask(status=[], question="怎么把孩子的卷子录进来")
    assert answer["fallback"] is True
    assert answer["reply"].startswith("模型刚才没回上来，没法用话回答。")
    assert answer["sections"][0] == {"id": "parent", "title": "家长看哪里"}


async def test_when_nothing_matches_the_model_is_asked_and_points_nowhere():
    desk, _ = desk_with(reply("使用指导里没写到开户这一条。"))
    answer = await desk.ask(status=[], question="股票怎么开户")
    assert answer["fallback"] is False
    assert answer["passages"] == [] and answer["sections"] == []
    assert answer["reply"] == "使用指导里没写到开户这一条。"


async def test_a_follow_up_carries_what_was_asked_before():
    desk, provider = desk_with(
        reply("点「试卷」。"), reply("点「参考解答不对？改一改」。"), reply("看学段。")
    )
    first = await desk.ask(status=[], question="怎么把孩子的卷子录进来")
    await desk.ask(status=[], question="录错了怎么改？", thread=first["thread_id"])
    asked = text_of(provider.seen[1][1])
    assert "## 刚才的问答（旧的在前）\n家长：怎么把孩子的卷子录进来\n向导：点「试卷」。" in asked
    # 追问时上一段“试卷”也给了它：这六个字单看对不上。
    assert "【家长看哪里 › 试卷】" in asked
    # 另起一段不带上一段。
    await desk.ask(status=[], question="一次练多久")
    assert "刚才的问答" not in text_of(provider.seen[2][1])


async def test_blank_and_overlong_questions_are_refused():
    desk, provider = desk_with()
    with pytest.raises(guide.GuideError, match="先写下你想问的"):
        await desk.ask(status=[], question="   ")
    with pytest.raises(guide.GuideError, match="问题太长了"):
        await desk.ask(status=[], question="问" * (guide.QUESTION_MAX + 1))
    assert provider.seen == []


async def test_old_and_surplus_conversations_are_forgotten():
    clock = [utcnow()]
    desk, _ = desk_with(reply("好。"), now=lambda: clock[0])
    first = await desk.ask(status=[], question="密钥在哪里填")
    for extra in range(guide.THREADS_KEPT):
        await desk.ask(status=[], question=f"第 {extra} 个问题")
    # 放得太久的另起一段，不接着旧话。
    clock[0] += guide.THREAD_LIFE + timedelta(minutes=1)
    fresh = await desk.ask(status=[], question="那第二步呢", thread=first["thread_id"])
    assert fresh["thread_id"] != first["thread_id"]
    # 留着的对话不超过上限。
    assert len(desk._threads) <= guide.THREADS_KEPT


# ---------- 接口 ----------


def test_a_parent_asks_over_http_without_a_model(tmp_path):
    app = App(tmp_path)  # 测试的应用用的是模拟模型
    app.child("陈舟")
    response = app.client.post("/api/usage/ask", json={"text": "怎么把孩子的卷子录进来"})
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["fallback"] is True and answer["notes"] == []
    assert "现在还没接上模型" in answer["reply"]
    assert len(answer["thread_id"]) == 12
    assert [passage["heading"] for passage in answer["passages"]][0] == "试卷"
    assert answer["sections"][0] == {"id": "parent", "title": "家长看哪里"}
    assert app.provider.seen == []

    # 空的、太长的：说给家长听的一句话。
    blank = app.client.post("/api/usage/ask", json={"text": "  "})
    assert (blank.status_code, blank.json()) == (422, {"detail": "先写下你想问的"})
    long = app.client.post("/api/usage/ask", json={"text": "问" * 301})
    assert (long.status_code, long.json()) == (422, {"detail": "问题太长了，写在 300 字以内"})
    app.close()


def test_asking_over_http_with_a_model_leaves_no_decision_row(tmp_path):
    app = App(tmp_path)
    app.child("陈舟")
    # 这一台按“接了模型”算：向导出场。
    app.container.desk = desk_with(reply("在“开始使用”里做，四步。", "first"))[0]
    response = app.client.post("/api/usage/ask", json={"text": "第一次用先做什么"})
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["fallback"] is False
    assert answer["reply"] == "在“开始使用”里做，四步。"
    assert answer["sections"] == [{"id": "first", "title": "第一次用：初始化"}]
    # 问怎么用是家长的事，不属于哪个孩子：不进决策日志，记录页上不会多出“档案 null”的行。
    with app.container.db.session() as db:
        assert db.scalars(select(DecisionRow)).all() == []
    app.close()


def test_the_desk_is_shared_and_rebuilt_with_the_model(container):
    # 测试的配置里没有密钥：按模拟模型算，向导不出场。
    assert container.get_desk().provider is None
    assert container.get_desk() is container.get_desk()
    container.llm = ScriptedProvider([])
    container.rebuild_llm()
    assert container.get_desk() is not None
