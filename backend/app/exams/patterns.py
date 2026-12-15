# 作者: Niles Yang，商用必究
"""从真题里找规律：每一题常考什么、怎么考。都是程序数的，不问模型。

两样东西合在一起用，页面上分开说清哪样是哪样：
- 题库里的真题（examine）：哪一年第几题考了哪个考点、几道小问、要求做什么。数出来的；
- 历年卷面的排法（notes）：每一处常考什么、常见的考法。人按历年卷面整理的，写在
  app/exams/data/notes/<学科>-<学段>.yaml，题库里收不全的年份靠它补。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.exams import loader
from app.exams.schema import Paper

# 题目要求做的事，按卷面上常见的说法。给押题的卷子说“这一题怎么考”用。
VERBS = (
    "求证",
    "证明",
    "判断",
    "说明理由",
    "说明",
    "分析",
    "概括",
    "比较",
    "评价",
    "翻译",
    "赏析",
    "写出",
    "画出",
    "讨论",
    "计算",
    "求",
)
_PART = re.compile(r"[（(]\s*(\d{1,2})\s*[)）]")
_FIGURE = re.compile(r"如[右下左上]?图|图中|下图|图\s?\d|〔图〕")


@dataclass(frozen=True)
class Seen:
    """题库里某一年卷面上的一道题。"""

    paper: str  # 2026 秋考 / 2026
    number: int  # 卷面上的题号
    section: str  # 在哪一大题
    tags: tuple[str, ...]  # 考点
    parts: int  # 有几道小问（没有小问是 0）
    verbs: str  # 要求做什么：证明、求、说明
    score: float
    figure: bool


@dataclass(frozen=True)
class Hot:
    """一个考点考过几回。"""

    tag: str
    papers: tuple[str, ...]  # 哪几份卷子考过
    count: int  # 一共几道题
    where: str  # 2026 年卷第 24 题、第 22 题


@dataclass(frozen=True)
class Report:
    """一科一个学段的规律：题库里有哪些卷子、考点频次。"""

    subject: str
    stage: str
    papers: tuple[Paper, ...]
    questions: int  # 一共几道题
    labelled: int  # 其中标了考点的
    hot: tuple[Hot, ...]

    @property
    def available(self) -> bool:
        return bool(self.papers)


def paper_label(key: str) -> str:
    """2026秋考 → 2026 年秋考卷；2026 → 2026 年卷。"""
    return f"{key[:4]} 年{key[4:]}卷"


def verbs(stem: str) -> str:
    """这道题要求做什么，按出现的先后，最多三样。

    长的先认（认出“说明理由”就不再算“说明”）；单用一个“求”字只在句子开头才算，“要求”“追求”不算。
    """
    head = stem.split("\n")[0][:120]
    longest = sorted(VERBS, key=len, reverse=True)
    kept, at = [], 0
    while at < len(head) and len(kept) < 3:
        word = next((one for one in longest if head.startswith(one, at)), "")
        alone = word == "求" and at > 0 and head[at - 1] not in "，。；：、并再和"
        if word and not alone and not any(word in one for one in kept):
            kept.append(word)
        at += len(word) or 1
    return "、".join(kept)


def matches(tag: str, name: str) -> bool:
    """考点和知识点对不对得上：谁包含谁就算（“圆”对得上“圆心角”，“解直角三角形”对得上“解直角三角形”）。"""
    one, two = tag.replace(" ", ""), name.replace(" ", "")
    return bool(one and two) and (one in two or two in one)


def _seen(paper: Paper, section, question) -> Seen:
    numbers = [int(found) for found in _PART.findall(question.stem)]
    return Seen(
        paper=paper.key,
        number=question.number,
        section=section.name,
        tags=tuple(question.kps),
        parts=max(numbers) if len(numbers) >= 2 else 0,
        verbs=verbs(question.stem),
        score=question.score,
        figure=question.figure or bool(_FIGURE.search(question.stem)),
    )


def examine(subject: str, stage: str) -> Report:
    """把题库里这一科这个学段的卷子数一遍。"""
    seens: list[tuple[Paper, Seen]] = []
    for paper in loader.papers(subject, stage):
        for _, section, question in paper.walk():
            seens.append((paper, _seen(paper, section, question)))
    counted: dict[str, dict] = {}
    for paper, seen in seens:
        for tag in dict.fromkeys(seen.tags):
            row = counted.setdefault(tag, {"papers": [], "count": 0, "where": []})
            if paper.key not in row["papers"]:
                row["papers"].append(paper.key)
            row["count"] += 1
            row["where"].append(f"{paper_label(paper.key)}第 {seen.number} 题")
    hot = sorted(
        counted.items(), key=lambda row: (-len(row[1]["papers"]), -row[1]["count"], row[0])
    )
    return Report(
        subject=subject,
        stage=stage,
        papers=tuple(paper for paper in loader.papers(subject, stage)),
        questions=len(seens),
        labelled=sum(1 for _, seen in seens if seen.tags),
        hot=tuple(
            Hot(tag, tuple(row["papers"]), row["count"], "、".join(row["where"][:6]))
            for tag, row in hot
        ),
    )


def at(report: Report, at_: int, count: int) -> tuple[Seen, ...]:
    """卷面上第 at_ 道（一共 count 道）在题库里各份卷子里对应的那道题。

    卷面题数一样就是对着的第几道；不一样（哪一年的卷子换了卷面）就按前后位置折算。
    """
    out = []
    for paper in report.papers:
        size = len(paper.questions)
        wanted = (at_ - 1) * size // count
        for index, (_, section, question) in enumerate(paper.walk()):
            if index == wanted:
                out.append(_seen(paper, section, question))
    return tuple(out)


def describe(seen: Seen) -> str:
    """「2026 年卷第 24 题考的是：圆（3 小问：证明、求）」。"""
    where = f"{paper_label(seen.paper)}第 {seen.number} 题"
    if not seen.tags:
        return f"{where}还没标考点"
    said = "、".join(seen.tags[:2])
    if seen.parts:
        said += f"（{seen.parts} 小问" + (f"：{seen.verbs}" if seen.verbs else "") + "）"
    return f"{where}考的是：{said}"


# ---------- 历年卷面的排法（人整理的） ----------


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 大题的名字里含这几个字就对得上（“填空”对得上“填空题（本大题共 11 小题…）”）。
    section: str = Field(min_length=1)
    first: int = Field(ge=1)  # 这一大题里的第几道到第几道
    last: int = Field(ge=1)
    # 常考的考点，多半考的排在前面。写知识地图里的知识点名字，或者名字里的一截。
    topics: list[str] = Field(min_length=1)
    how: str = ""  # 常见的考法：题目的骨架、怎么递进、哪里容易错


class Notes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    stage: str
    basis: str = ""  # 这份排法照什么整理的
    sections: list[Note] = Field(min_length=1)


NOTES_DIR = loader.DATA_DIR / "notes"


def notes(subject: str, stage: str) -> Notes | None:
    """这一科这个学段有没有人整理的排法。"""
    path = NOTES_DIR / f"{subject}-{stage}.yaml"
    if not path.is_file():
        return None
    try:
        return Notes.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as error:
        loader.log.warning("卷面排法读不出来：%s（%s）", path.name, str(error)[:120])
        return None


def note_for(book: Notes | None, section: str, position: int) -> Note | None:
    """卷面上某一大题里的第 position 道，人整理的排法里怎么说。"""
    if book is None:
        return None
    for note in book.sections:
        if note.section in section and note.first <= position <= note.last:
            return note
    return None


def shown(report: Report, book: Notes | None) -> dict:
    """给页面看的：题库里有什么、考点频次、排法是照什么整理的。"""
    return {
        "subject": report.subject,
        "stage": report.stage,
        "available": report.available or book is not None,
        "papers": [
            {
                "year": paper.year,
                "season": paper.season,
                "title": paper.title,
                "kind": paper.kind,
                "complete": paper.complete,
                "count": len(paper.questions),
            }
            for paper in report.papers
        ],
        "questions": report.questions,
        "labelled": report.labelled,
        "hot": [
            {"tag": hot.tag, "papers": list(hot.papers), "count": hot.count, "where": hot.where}
            for hot in report.hot[:30]
        ],
        "notes": book.basis if book is not None else "",
        "rows": [
            {
                "section": note.section,
                "first": note.first,
                "last": note.last,
                "topics": note.topics,
                "how": note.how,
            }
            for note in (book.sections if book is not None else [])
        ],
    }
