# 作者: Niles Yang，商用必究
"""问怎么用：家长不清楚哪个按钮是干什么的、下一步该做什么，直接问，照“使用指导”回答。

知识只有一份，就是应用里的“使用指导”那一页。这里把它的源码读出来、抽成一段一段的文字；问一句，
先由代码找出最相关的几段，再请“向导”照着这几段回答。所以使用指导改了，这里的回答跟着变，
不会另有一份手册和界面说得不一样。

- 向导报的“依据哪几节”只认使用指导里真有的小节；回复里它自己编的链接去掉；
- 没接模型（用的是模拟模型），或者模型没回上来：照样给出最相关的几段，告诉家长去哪里看；
- 问答不带孩子练习里的内容。告诉模型的只有几行概况：模型接没接上、载了哪几科、
  每个孩子的初始化做到哪、有什么等着家长处理。
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.roles import guide_request
from app.agents.schemas import GuideAnswer
from app.db.models import KnowledgePoint
from app.grades import grade_name
from app.harness import guards, parent
from app.harness import subjects as subject_book
from app.harness.invoke import Fallback, invoke
from app.llm.base import LLMProvider
from app.llm.usage import utcnow
from app.packs import list_subject_packs, load_stages, load_subject_pack

# 使用指导的正文。页面照它显示（frontend/src/components/guideBook.tsx），“问怎么用”照它回答：
# 两边读的是同一份文件，各有一个照同一种写法写的小解析器。写法见那个文件的开头。
GUIDE_SOURCE = Path(__file__).with_name("guide.md")

# 一节的大标题：## 大标题 {#编号 …}。编号后面还可以跟“| 目录里显示的名字”“!目录”“feature=功能名”。
HEADER = re.compile(r"^## (.+?)(?: \{#([a-z0-9-]+)([^}]*)\})?\s*$")
NOTE = re.compile(r"<!--.*?-->\n?", re.S)  # 文件头上给人看的说明
MUTED = re.compile(r"^>-? ")
BULLET = re.compile(r"^- ")
STEP = re.compile(r"^\d+\. ")
OPENER = re.compile(r"^(?:## |### |:::|\||>|- |\d+\. |\{\{)")
# 一项开头的小标题，页面上是粗体：【试卷。】
LEAD = re.compile(r"^【(.+?)】")
LINK = re.compile(r"https?://\S+|www\.\S+", re.I)
# 汉字、中文标点和「」之间不留空格；汉字和字母、数字之间留着。
CJK_GAP = re.compile(
    r"(?<=[\u2018\u2019\u201c\u201d\u2014\u2026\u3000-\u303f\u4e00-\u9fff\uff00-\uffef「」])"
    r"\s+(?=[\u2018\u2019\u201c\u201d\u2014\u2026\u3000-\u303f\u4e00-\u9fff\uff00-\uffef「」])"
)
# 页面上由程序现算的两张表：难度分档、一次练多久。抽文字时先留个记号，给模型看时再填成真的表。
TIER_TABLE, STAGE_TABLE = "〔难度分档表〕", "〔时长表〕"
# 页面上由程序现算的两张表：抽文字时留个记号，给模型看时再填成真的表（见 filled）。
LIVE = {"tiers": TIER_TABLE, "stages": STAGE_TABLE}
# 一块：("p", 样式, 文字) ("h3", 文字) ("list", "ul"或"ol", (各项,)) ("faq", 问题, (几块,))
#      ("table", ((一格, …), …)) ("dynamic", 名字)
Block = tuple


# 问得很短（“那卷子呢？”）时，把上一个问题一起拿来找。
SHORT_QUESTION = 8
# 一段合起来超过这么多字、平均一项不少于这么多字的，拆成一项一段。
SPLIT_AT, SPLIT_EACH = 900, 80
# 最多给向导几段、一共多少字；相关度低于这个的不算对得上。
FOUND, BUDGET, LEAST = 6, 7000, 0.12
# 一段对话记多久、最多记几段；每个对话记最近几轮问答，给追问用。
THREAD_LIFE = timedelta(hours=2)
THREADS_KEPT = 30
TURNS_KEPT = 6
REMEMBERED = 400  # 对话里每条问答记多少字
QUESTION_MAX = 300  # 字
REPLY_MAX = 1500  # 字
SECTION_MOST = 4  # 一条回答最多指几节
SHOWN = 4  # 给家长看的相关段落最多几段
PASSAGE_SHOWN = 500  # 每段最多给看多少字，全的进使用指导里看
# 问法里的虚词：问哪儿、问办法、问行不行的说法。拿去找段落不算数，不然“在哪里”把数据目录那段带出来。
STOP = frozenset(
    {
        "怎么", "什么", "如何", "怎样", "可以", "可不", "能不", "不能", "请问", "一下",
        "在哪", "哪里", "哪儿", "么办", "么样", "会不", "是不", "有没", "这个", "那个",
        "使用", "应用", "软件", "功能",
    }
)  # fmt: skip
# 单独一个字不算数的虚字。“难度档位是怎么变的”里被隔成单身的“的”“变”，“变”要找，“的”不用。
STOP_CHARS = frozenset("的了吗呢啊吧呀是有在和与或及给把被从到就都也还")
# 一个意思的几种说法：家长说“试卷”，使用指导里写的是“卷子”。找的时候对上哪个都算。
SYNONYMS = (
    {"卷子", "试卷"},
    {"密钥", "密码"},
    {"花费", "花钱", "费用", "钱"},
    {"拍照", "照片"},
    {"档案", "建档"},
)


class GuideError(Exception):
    """这一问问不下去。话是给家长听的，界面直接显示。"""


@dataclass(frozen=True)
class Passage:
    """使用指导里的一段：一节里的一小块，或者一条常见问题。"""

    id: str  # 小节的编号，也是页面上锚点的名字
    title: str  # 小节的大标题
    heading: str  # 小标题；常见问题是它的问题；没有就空
    question: str  # 常见问题的问题；别的是空
    blocks: tuple[str, ...]  # 一段一段，或者一项一项

    @property
    def name(self) -> str:
        return (
            f"{self.title} › {self.heading}"
            if self.heading and self.heading != self.title
            else self.title
        )

    @property
    def text(self) -> str:
        if not self.blocks:
            return ""
        if len(self.blocks) == 1:
            return self.blocks[0]
        return "\n".join(f"- {block}" for block in self.blocks)


# ---------- 把使用指导抽成文字 ----------


def plain(markdown: str) -> str:
    """正文里一块的文字，照页面上看到的样子。

    按钮的名字（[[…]]）加上「」；清单里一项开头的粗体是这一项的小标题（页面上是粗体的“试卷。”），
    写成【试卷。】：一眼看得出这一项讲的是什么，拿去找段落也用得上。链接只留文字，反斜杠的转义去掉。
    {subject} 是页面上现在选的那一科，这里说成“这一科”。汉字之间的空格去掉，看着和页面上一样。
    """
    text = re.sub(r"\[\[(.+?)\]\]", lambda found: f"「{found[1].strip()}」", markdown)
    text = re.sub(r"^\s*\*\*(.+?)\*\*", lambda found: f"【{found[1].strip()}】", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\\(.)", r"\1", text)
    text = text.replace("**", "").replace("`", "").replace("{subject}", "这一科")
    return CJK_GAP.sub("", re.sub(r"\s+", " ", text)).strip()


def _cells(line: str) -> tuple[str, ...]:
    """表的一行拆成几格：竖线分开，前面带反斜杠的竖线不算。"""
    cells, current, escaped = [], "", False
    row = line.strip()
    for char in row[1:-1] if row.endswith("|") else row[1:]:
        if escaped:
            current += char
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "|":
            cells.append(current.strip())
            current = ""
        else:
            current += char
    cells.append(current.strip())
    return tuple(cells)


def _blocks(lines: list[str], at: int, stop: Callable[[str], bool]) -> tuple[list[Block], int]:
    """从第 at 行读到 stop 认的那一行（那一行不动），或者读完。空行分开块。"""
    blocks: list[Block] = []
    while at < len(lines) and not stop(lines[at]):
        line = lines[at]
        if not line.strip():
            at += 1
        elif line.startswith("### "):
            blocks.append(("h3", line[4:].strip()))
            at += 1
        elif line.strip() in ("{{tiers}}", "{{stages}}", "{{setup}}"):
            blocks.append(("dynamic", line.strip()[2:-2]))
            at += 1
        elif line.startswith(":::faq "):
            inner, at = _blocks(lines, at + 1, lambda row: row.strip() == ":::")
            at += 1  # 收尾的 :::
            blocks.append(("faq", line[len(":::faq ") :].strip(), tuple(inner)))
        elif line.startswith("|"):
            rows = []
            while at < len(lines) and lines[at].startswith("|"):
                cells = _cells(lines[at])
                if not all(re.fullmatch(r"-{3,}", cell) for cell in cells):
                    rows.append(cells)  # 表头和数据行之间那条横线不算
                at += 1
            blocks.append(("table", tuple(rows)))
        elif MUTED.match(line):
            small = line.startswith(">- ")
            blocks.append(("p", "small" if small else "muted", line[3 if small else 2 :].strip()))
            at += 1
        elif BULLET.match(line) or STEP.match(line):
            kind = "ul" if BULLET.match(line) else "ol"
            items = []
            while at < len(lines) and (
                BULLET.match(lines[at]) if kind == "ul" else STEP.match(lines[at])
            ):
                row = lines[at]
                items.append(row[2:].strip() if kind == "ul" else row.split(". ", 1)[1].strip())
                at += 1
            blocks.append(("list", kind, tuple(items)))
        else:
            # 普通段落：连着的几行算一段，换行算空格。
            row = [line.strip()]
            at += 1
            while (
                at < len(lines)
                and lines[at].strip()
                and not OPENER.match(lines[at])
                and not stop(lines[at])
            ):
                row.append(lines[at].strip())
                at += 1
            blocks.append(("p", "", " ".join(row)))
    return blocks, at


# 一节：(编号, 大标题, 目录里显示的名字, 进不进目录, 要哪个功能才显示, 这一块的内容)。
# 文件最前面的引子编号是空的。
Piece = tuple[str, str, str, bool, str, list[Block]]


def _pieces(source: str) -> list[Piece]:
    lines = NOTE.sub("", source).splitlines()
    lead, at = _blocks(lines, 0, lambda row: row.startswith("## "))
    found: list[Piece] = [("", "", "", False, "", lead)] if lead else []
    while at < len(lines):
        head = HEADER.match(lines[at]) or re.match(r"^## (.*)$", lines[at])
        groups = head.groups()
        title = groups[0].strip()
        key = (groups[1] or "") if len(groups) > 1 else ""
        extra = (groups[2] or "") if len(groups) > 2 else ""
        listed = "!目录" not in extra
        feature = (re.search(r"feature=([^\s}]+)", extra) or ["", ""])[1]
        # 编号后面“| ”后面是目录里显示的名字：和正文的大标题不一样的时候才写。
        label = extra.split("|", 1)[1].strip() if "|" in extra else title
        blocks, at = _blocks(lines, at + 1, lambda row: row.startswith("## "))
        found.append((key, title, label, listed, feature, blocks))
    return found


def outline(source: str, *, shown: Callable[[str], bool] | None = None) -> list[tuple[str, str]]:
    """目录：(编号, 目录里显示的名字)，照页面上的先后。没有编号的、标了 !目录 的不算。"""
    rows = []
    for key, _, label, listed, feature, _ in _pieces(source):
        if not key or not listed:
            continue
        if feature and not (shown(feature) if shown else _shown(feature)):
            continue
        rows.append((key, plain(label)))
    return rows


def _texts(blocks: Sequence[Block]) -> tuple[str, ...]:
    """几块里的文字：一段一项；写死的表一行一项（两格之间用“：”连）；现算的表留个记号。"""
    found: list[str] = []
    for block in blocks:
        if block[0] == "p":
            found.append(block[2])
        elif block[0] == "list":
            found.extend(block[2])
        elif block[0] == "table":
            found.extend("：".join(row) for row in block[1][1:])
        elif block[0] == "dynamic" and block[1] in LIVE:
            found.append(LIVE[block[1]])
    return tuple(text for text in (plain(piece) for piece in found) if text)


def _shown(feature: str) -> bool:
    """标了 feature= 的节算不算：看这个功能开着没有（app/plugins.py）。后面写的是功能的名字。"""
    from app import plugins

    return plugins.named(feature)


def extract(source: str, *, shown: Callable[[str], bool] | None = None) -> tuple[Passage, ...]:
    """使用指导的正文抽成一段一段的文字。一节按小标题切块，常见问题一条一段。

    shown 说哪个功能开着：标了 feature= 的节，功能没开就不算（页面上也不显示它）。
    写坏了、抽不干净（剩下记号的痕迹），宁可当使用指导是空的。测试盯着真的那一份，改坏了会知道。
    """
    found: list[Passage] = []
    for key, raw_title, _, _, feature, blocks in _pieces(source):
        if not key or (feature and not (shown or _shown)(feature)):
            continue
        title = plain(raw_title)
        parts: list[Passage] = []
        # 常见问题一条一段，排在这一节的最前面。
        for block in blocks:
            if block[0] == "faq":
                question = plain(block[1])
                parts.append(Passage(key, title, question, question, _texts(block[2])))
        # 其余的按小标题切块：小标题前面的那一块，然后每个小标题带着它下面的内容。
        pieces: list = [[]]
        for block in blocks:
            if block[0] == "h3":
                pieces += [block[1], []]
            elif block[0] != "faq":
                pieces[-1].append(block)
        if len(pieces) == 1:
            if lead := _texts(pieces[0]):
                parts.append(Passage(key, title, "", "", lead))
        else:
            lead = _texts(pieces[0])
            for at in range(1, len(pieces), 2):
                content = _texts(pieces[at + 1])
                # 小标题前面只有一两句短话（“这一段给孩子看。”）的，并进第一块；
                # 前面自成一块的（一串步骤）单独算。
                if at == 1 and lead and all(len(block) < 80 for block in lead):
                    content = (*lead, *content)
                elif at == 1 and lead:
                    parts.append(Passage(key, title, "", "", lead))
                parts.append(Passage(key, title, plain(pieces[at]), "", content))
        # 一个字都没抽到的不要；留着空段落等于告诉模型这里什么都没写。
        for part in parts:
            if part.blocks:
                found.extend(_split(part))
    if any(_leftover(passage) for passage in found):
        return ()
    return tuple(found)


def _split(part: Passage) -> list[Passage]:
    """一段里每一项都是一大段话（“家长看哪里”的十三项）、合起来太长的，一项算一段：问卷子只给讲卷子的那一项。

    一项都很短的（“要等多久”那张表，一行十几到几十个字）不拆：单看一行说不清是什么。
    """
    if part.question or len(part.text) <= SPLIT_AT or len(part.blocks) < 2:
        return [part]
    if len(part.text) / len(part.blocks) < SPLIT_EACH:
        return [part]
    items = []
    for block in part.blocks:
        lead = LEAD.match(block)
        items.append(
            Passage(
                part.id,
                part.title,
                lead[1].rstrip("。：，") if lead else part.heading,
                "",
                (block,),
            )
        )
    return items


def _leftover(passage: Passage) -> bool:
    """这段里还看得到记号的痕迹，或者一个字都没抽到。"""
    text = " ".join((*passage.blocks, passage.title, passage.heading))
    return any(char in text for char in "{}<>") or not passage.blocks


@lru_cache(maxsize=4)
def _read(path: str, stamp: tuple[int, int]) -> tuple[Passage, ...]:
    try:
        return extract(Path(path).read_text(encoding="utf-8"), shown=_shown)
    except OSError:
        return ()


def load() -> tuple[Passage, ...]:
    """使用指导现在的内容。正文改了，下一次问读到的就是新的。找不到文件就当是空的。"""
    try:
        info = GUIDE_SOURCE.stat()
    except OSError:
        return ()
    return _read(str(GUIDE_SOURCE), (info.st_mtime_ns, info.st_size))


def forget() -> None:
    """开着的功能变了（放进来、拿走一个插件）：标了 feature= 的节跟着变，读过的那一份作废。"""
    _read.cache_clear()


def contents(book: Sequence[Passage]) -> list[tuple[str, str]]:
    """使用指导有哪些小节：(编号, 标题)，照页面上的先后。"""
    seen: dict[str, str] = {}
    for passage in book:
        seen.setdefault(passage.id, passage.title)
    return list(seen.items())


def _tiers() -> str:
    return "\n".join(
        f"{pack.name}："
        + "；".join(f"第 {tier.id} 档 {tier.name}，{tier.note}" for tier in pack.difficulty_tiers)
        for pack in (load_subject_pack(subject) for subject in list_subject_packs())
    )


def _stages() -> str:
    return "\n".join(
        f"{stage.name}（{'、'.join(grade_name(grade) for grade in stage.grades)}）："
        f"一次练习按 {stage.session_minutes.max} 分钟排题，"
        f"一天按 {stage.daily_limit_minutes} 分钟排"
        for stage in load_stages()
    )


def filled(text: str) -> str:
    """段落里留了记号的两张表，填成真表。只有两段带着记号，别的段落不白算一遍。"""
    if TIER_TABLE in text:
        text = text.replace(TIER_TABLE, _tiers())
    if STAGE_TABLE in text:
        text = text.replace(STAGE_TABLE, _stages())
    return text


# ---------- 找相关的段落 ----------


def _grams(text: str) -> set[str]:
    """一段文字里相邻的两个字，加上单个的字。单字是给“卷子怎么录”里被“怎么”隔开的“录”用的。"""
    chars = [char for char in text.lower() if not char.isspace()]
    return set(chars) | {"".join(pair) for pair in zip(chars, chars[1:], strict=False)}


def _needle(question: str) -> set[str]:
    """问题里相邻的两个字。虚词（“怎么”“在哪里”“的”“是”）里的字不和前后的字连成一组：
    “周报在哪里看”只留下“周报”，不然拆出“里看”来，哪一段里有“里看”就算哪一段对得上。

    被虚词隔成单身的那个字（“卷子怎么录”的“录”）自己算一组：短问法里它正是要找的那件事。
    """
    text = "".join(char for char in question.lower() if char.isalnum())
    live = [char not in STOP_CHARS for char in text]
    for word in STOP:
        for found in re.finditer(re.escape(word), text):
            live[found.start() : found.end()] = [False] * len(word)
    pairs = {text[at] + text[at + 1] for at in range(len(text) - 1) if live[at] and live[at + 1]}
    singles = {
        char
        for at, char in enumerate(text)
        if live[at] and (at == 0 or not live[at - 1]) and (at == len(text) - 1 or not live[at + 1])
    }
    return pairs | singles


def _rarity(book: Sequence[Passage]) -> dict[str, int]:
    """问题的每一组字在使用指导的几段里各出现在几段里。

    到处都有的（“孩子”“下一”）说明不了什么；只在一两段里出现的，才是找段落的凭据。
    """
    seen: dict[str, int] = {}
    for passage in book:
        for gram in _grams(
            " ".join((passage.title, passage.heading, passage.question, filled(passage.text)))
        ):
            seen[gram] = seen.get(gram, 0) + 1
    return seen


def _wanted(needle: set[str], rarity: dict[str, int]) -> dict[frozenset[str], float]:
    """要找的几组词，和每组有多要紧。

    问题的每组字归成一组；说法不同、意思一样的（卷子、试卷）并成同一组，对上哪个都算。
    要紧程度看它少见不少见：出现在几段里，就按几的平方根摊薄。一组取其中最要紧的那个；
    使用指导里哪儿都没有的不找。
    """
    merged: list[set[str]] = []
    for gram in sorted(needle):
        group = {gram}
        for words in SYNONYMS:
            if gram in words:
                group |= words
        for existing in merged:
            if existing & group:
                group |= existing
                merged.remove(existing)
        merged.append(group)
    wanted: dict[frozenset[str], float] = {}
    for group in merged:
        weights = [1 / rarity[word] ** 0.5 for word in group if rarity.get(word)]
        if weights:
            wanted[frozenset(group)] = min(weights)
    return wanted


def _score(wanted: dict[frozenset[str], float], passage: Passage) -> float:
    """这个问题和这段有多对得上，0 到 1。

    每组词在大标题、小标题（或者常见问题的问题）里找到算整分，在这一项的开头找到算四分之三，
    只在正文里找到算半分，正文里再出现一次加半分，大标题里正好有这组词再加半分；最后除以
    要找的各组一共多少分。只对上“孩子”“下一”这种到处都有的字，得分很低。
    一项一项分开算，取最高的那一项：正文长的不会因为长而占便宜。
    """
    head = _grams(
        " ".join(part for part in (passage.title, passage.heading, passage.question) if part)
    )
    title = _grams(passage.title)
    best = 0.0
    for block in passage.blocks:
        text = filled(block)
        whole, strong = _grams(text), _grams(text[:24])
        got = 0.0
        for group, weight in wanted.items():
            where = 1.0 if group & head else 0.75 if group & strong else 0.0
            if group & whole:
                where += 0.5
            if group & title:
                where += 0.5
            got += weight * where
        best = max(best, got)
    return best / sum(wanted.values())


def search(
    book: Sequence[Passage], question: str, *, before: str = "", limit: int = FOUND
) -> list[Passage]:
    """和这个问题最相关的几段，最相关的在前。问得短的（“那卷子呢？”）把上一个问题一起拿来找。"""
    whole = question if len(question) > SHORT_QUESTION or not before else f"{before} {question}"
    needle = _needle(whole)
    # 使用指导里一个词都没对上的（问的是别的软件、别的学科），不硬凑段落。
    wanted = _wanted(needle, _rarity(book)) if needle and book else {}
    if not wanted:
        return []
    ranked = sorted(
        ((_score(wanted, passage), at, passage) for at, passage in enumerate(book)),
        key=lambda row: (-row[0], row[1]),
    )
    found: list[Passage] = []
    used = 0
    for score, _, passage in ranked:
        size = len(filled(passage.text))
        if score < LEAST or len(found) >= limit or (found and used + size > BUDGET):
            break
        found.append(passage)
        used += size
    return found


# ---------- 应用现在的状态（只给概况，不给练习里的内容） ----------


def status(db: Session, *, model: str) -> list[str]:
    """给向导看的几行：模型接没接上、载了哪几科、每个孩子的初始化做到哪、有什么等着家长处理。

    只说得出“下一步做什么”要用的：孩子的名字、年级、学哪几科。练习得怎么样一个字都不给。
    """
    lines = [model]
    counts = dict(
        db.execute(
            select(KnowledgePoint.subject, func.count()).group_by(KnowledgePoint.subject)
        ).all()
    )
    known = subject_book.known()
    loaded = [
        f"{subject_book.name(key)}（{counts[key]} 个知识点）" for key in known if counts.get(key)
    ]
    empty = [subject_book.name(key) for key in known if not counts.get(key)]
    if loaded:
        more = f"；{'、'.join(empty)}还没载入" if empty else ""
        lines.append("知识地图：" + "、".join(loaded) + "已经载入" + more)
    else:
        lines.append("知识地图：还一科都没载入，选不了知识点")
    children = parent.overview(db)["children"]
    if not children:
        lines.append("孩子：还没建档案")
    for child in children:
        who = child["nickname"] or child["name"]
        line = f"孩子 {who}：{child['grade_label']}，学{'、'.join(child['subjects'])}"
        if child["setup"]:
            line += f"；初始化还差一步：{child['setup']['next']}"
        lines.append(line)
    for child in children:
        who = child["nickname"] or child["name"]
        lines.extend(f"等你处理：{who}：{todo['text']}" for todo in child["todo"])
    return lines


# ---------- 把关 ----------


def check_guide_answer(
    proposal: GuideAnswer, *, known: Sequence[str]
) -> tuple[GuideAnswer, list[str]]:
    """向导的回答过关。返回过了关的，和几句说给家长听的话（改了什么）。

    依据的小节只认使用指导里真有的；回复里的链接去掉（这里只讲使用指导里写着的，不给网址）；
    太长的截短。评价孩子的那句话不放过：整条换成“没回上来”的说法。
    """
    notes: list[str] = []
    reply = re.sub(r"\s{2,}", " ", LINK.sub("", proposal.reply)).strip()
    if reply != proposal.reply.strip():
        notes.append("回答里的链接没放出来：这里只讲使用指导里写着的，不给网址。")
    if guards.judging_word(reply):
        return GuideAnswer(reply="", sections=[]), ["这句回答里带着评价孩子的话，没放出来。"]
    if len(reply) > REPLY_MAX:
        reply, notes = reply[:REPLY_MAX].rstrip() + "……", [*notes, "回答太长，后面的略去了。"]
    sections = list(dict.fromkeys(key for key in proposal.sections if key in known))[:SECTION_MOST]
    return GuideAnswer(reply=reply, sections=sections), notes


# ---------- 问答 ----------


def _no_model(found: Sequence[Passage], *, why: str) -> str:
    """没用上模型时说的话：没对得上的段落就直说，有就请家长看下面几段。"""
    if not found:
        return (
            "使用指导里没找到和这个问题对得上的段落。"
            "换个说法再问一次，或者打开左侧栏的“使用指导”从头看一遍。"
        )
    return f"{why}没法用话回答。先给你使用指导里和这个问题最相关的几段，下面能直接点开看。"


def _sections(book: Sequence[Passage], keys: Sequence[str], found: Sequence[Passage]) -> list[dict]:
    """这条回答指向使用指导的哪几节：向导报了就用它报的，没报就用找到的。"""
    titles = dict(contents(book))
    chosen = [*keys] if keys else [passage.id for passage in found]
    return [{"id": key, "title": titles[key]} for key in dict.fromkeys(chosen)][:SECTION_MOST]


class Desk:
    """问怎么用的引擎。整个进程只有一个：记着每段对话刚才问了什么，追问才接得上。

    provider 是模型接口；没接模型（用的是模拟模型）时是 None，那时只给相关的段落，不用话回答。
    passages 给了就用它当使用指导（测试用）；不给就读那一页的源码。
    """

    def __init__(
        self,
        *,
        provider: LLMProvider | None,
        passages: Sequence[Passage] | None = None,
        sleep=asyncio.sleep,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self.provider = provider
        self._given = tuple(passages) if passages is not None else None
        self.sleep = sleep
        self._now = now or utcnow
        self._threads: OrderedDict[str, tuple[datetime, list[tuple[str, str]]]] = OrderedDict()

    def book(self) -> tuple[Passage, ...]:
        return self._given if self._given is not None else load()

    async def ask(self, *, status: Sequence[str], question: str, thread: str = "") -> dict:
        """家长问一句。thread 是这段对话的编号，不给或者是新的就另起一段。"""
        question = question.strip()
        if not question:
            raise GuideError("先写下你想问的")
        if len(question) > QUESTION_MAX:
            raise GuideError(f"问题太长了，写在 {QUESTION_MAX} 字以内")
        book = self.book()
        thread, asked = self._conversation(thread)
        previous = next((said for who, said in reversed(asked) if who == "parent"), "")
        found = search(book, question, before=previous)
        if self.provider is None:
            # 没接模型：不白花一次调用，直接给段落。
            reply, fallback, notes, keys = _no_model(found, why="现在还没接上模型，"), True, [], []
        else:
            reply, fallback, notes, keys = await self._answer(
                book, status=status, found=found, asked=asked, question=question
            )
        self._threads[thread] = (
            self._now(),
            [*asked, ("parent", question), ("guide", reply[:REMEMBERED])][-TURNS_KEPT * 2 :],
        )
        self._forget()
        return {
            "thread_id": thread,
            "reply": reply,
            "fallback": fallback,
            "notes": notes,
            "sections": _sections(book, keys, found),
            "passages": [
                {
                    "id": passage.id,
                    "title": passage.title,
                    "heading": passage.heading,
                    "text": filled(passage.text)[:PASSAGE_SHOWN],
                }
                for passage in found[:SHOWN]
            ],
        }

    async def _answer(
        self,
        book: Sequence[Passage],
        *,
        status: Sequence[str],
        found: Sequence[Passage],
        asked: Sequence[tuple[str, str]],
        question: str,
    ) -> tuple[str, bool, list[str], list[str]]:
        """请向导答。没回上来、答的是空的，换成给段落的说法。"""
        if not book:
            return _no_model((), why="我这边没读到使用指导，"), True, [], []
        pack = load_subject_pack(list_subject_packs()[0])
        outcome = await invoke(
            self.provider,
            guide_request(
                pack,
                contents=contents(book),
                status=status,
                passages=[(passage.id, passage.name, filled(passage.text)) for passage in found],
                asked=asked,
                question=question,
            ),
            # 这是家长的事，不属于哪个孩子：调用记录里学生一栏是空的，不进决策日志。
            student_id=None,  # type: ignore[arg-type]
            log=None,
            fallback=Fallback(GuideAnswer(reply="", sections=[]), "向导没回上来"),
            sleep=self.sleep,
        )
        checked, notes = check_guide_answer(
            outcome.value, known=tuple(key for key, _ in contents(book))
        )
        outcome.finalise(checked, [])
        if not checked.reply:
            return _no_model(found, why="模型刚才没回上来，"), True, notes, []
        return checked.reply, outcome.used_fallback, notes, checked.sections

    def _conversation(self, thread: str) -> tuple[str, list[tuple[str, str]]]:
        """这段对话刚才问了什么。编号是新的、或者放得太久了，就另起一段。"""
        kept = self._threads.get(thread) if thread else None
        if kept is not None and self._now() - kept[0] < THREAD_LIFE:
            return thread, list(kept[1])
        fresh = uuid.uuid4().hex[:12]
        self._threads[fresh] = (self._now(), [])
        return fresh, []

    def _forget(self) -> None:
        """放得太久的对话、多出来的对话，不再记着。"""
        now = self._now()
        for thread, (at, _) in list(self._threads.items()):
            if now - at >= THREAD_LIFE:
                del self._threads[thread]
        while len(self._threads) > THREADS_KEPT:
            self._threads.popitem(last=False)
