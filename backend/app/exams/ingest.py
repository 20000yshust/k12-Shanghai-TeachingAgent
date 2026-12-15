# 作者: Niles Yang，商用必究
"""把粘贴进来的一份卷子（纯文字）按大题、题号切开，存进题库。

上海不公开发布试卷，网上流传的文字版东一份西一份。家长看到一份，复制文字贴进来：
- 大题认“一、”“二、”开头的行；大题里第一道题前面的话是共用的材料；
- 题目认“1.”“2.”开头的行，题号得接着往上走（换了一则材料以后从头再来的也算）；
- 一道题后面、下一道题前面的行都算这道题的；“（一）阅读下文”这种小标题后面的是下一篇的材料；
- 分数认题目里的“（5分）”；考点这里认不出来，留空，想标的在存下的文件里写。

切出来的先给家长看一眼，点头了才存进数据目录的 exams 文件夹（升级应用不会冲掉）。
"""

from __future__ import annotations

import re

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.exams import loader
from app.exams.dump import dump_paper
from app.exams.schema import KINDS, Paper, Question, Section
from app.harness import subjects

HEAD = re.compile(r"^([一二三四五六七八九十]+)、(.+)$")
# 题号后面不能紧跟数字：一行从“2.5 米”开头的不算第 2 题。
NUMBER = re.compile(r"^(\d{1,2})\s*[.．、](?!\d)\s*(\S.*)$")
SUB = re.compile(r"^[（(][一二三四五六七八九十]+[)）]")
SCORE = re.compile(r"[（(][^（）()]{0,10}?(\d+)\s*分[^（）()]{0,10}[)）]")
WHOLE = re.compile(r"本题|共|满分")
FIGURE = re.compile(r"如[右下左上]?图|图中|下图|图\s?\d|〔图〕")
KIND = (("选择", "choice"), ("填空", "fill"), ("解答", "solve"))
LEAST = 3


class Draft(BaseModel):
    """家长贴进来的一份卷子。"""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(pattern=r"^[a-z][a-z_]*$")
    stage: str = Field(pattern=r"^(中考|高考)$")
    year: int = Field(ge=2010, le=2100)
    season: str = Field(default="", max_length=4)  # 春考、秋考；中考留空
    title: str = Field(default="", max_length=80)
    kind: str = KINDS[1]
    source: str = Field(default="", max_length=200)
    quality: str = Field(default="", max_length=300)
    complete: bool = True
    text: str = Field(min_length=20)


class IngestError(Exception):
    """这份卷子切不开、存不了。话是给家长听的。"""


def whats_wrong(draft: Draft) -> str:
    """卷头里填得不对的地方；没有就返回空。"""
    if draft.subject not in subjects.DEFAULT_ORDER:
        return "这一科题库里不收"
    if draft.kind not in KINDS:
        return "卷子的来历只有两种：公开转录、回忆版"
    if draft.stage == "中考" and draft.season.strip():
        return "中考没有春考、秋考之分，“哪一份”留空"
    return ""


def _lines(text: str) -> list[str]:
    out = []
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if line:
            # 一行里接着写下一道题的（“……。3. 在乎山水之间也。”）拆成两行。
            out += re.split(r"(?<=[。）])\s*(?=\d{1,2}[.．、](?!\d)\s*[^\d\s])", line)
    return out


def _score(stem: str) -> float:
    found = SCORE.findall(stem)
    if not found:
        return 0
    # 写了“本题共 12 分”的照它算；没写的小问分值加起来。
    whole = [int(score) for score in found if WHOLE.search(stem)]
    return float(max(whole) if whole else sum(int(score) for score in found))


def split(text: str) -> tuple[list[Section], list[str]]:
    """把一份卷子的文字切成大题和题。返回各大题，和没归进任何一道题里的行（卷首的说明之类）。"""
    parts: list[dict] = []
    part: dict | None = None
    question: dict | None = None
    lead: list[str] = []
    seen = 0
    outside: list[str] = []
    for line in _lines(text):
        head = HEAD.match(line)
        if head:
            whole = head.group(2).strip()
            cut = re.search(r"[（(]", whole)
            part = {
                "name": whole[: cut.start()].strip() if cut else whole,
                "note": whole[cut.start() :] if cut else "",
                "material": "",
                "questions": [],
            }
            parts.append(part)
            question, lead, seen = None, [], 0
            continue
        found = NUMBER.match(line)
        number = int(found.group(1)) if found else 0
        if found is not None and part is None and number == 1:
            # 没写大题的卷子：卷首的说明就是这一大题的导语。
            part = {"name": "", "note": "", "material": "\n".join(outside), "questions": []}
            parts.append(part)
            outside = []
        # 题号接着往上走的算新题；走了几道又从 1 来的也算（换了一篇阅读）。
        fresh = (
            found is not None and part is not None and (number > seen or (number == 1 and seen > 1))
        )
        if fresh:
            question = {
                "number": number,
                "stem": found.group(2),
                "lead": "\n".join(lead),
            }
            lead = []
            part["questions"].append(question)
            seen = number
        elif part is None:
            outside.append(line)
        elif part["questions"] == []:
            part["material"] = (part["material"] + "\n" + line).strip()
        elif SUB.match(line) or line.startswith("阅读下文"):
            lead, question = [line], None
        elif question is None:
            lead.append(line)
        else:
            question["stem"] += "\n" + line
    sections = []
    for item in parts:
        if not item["questions"]:
            outside += [line for line in item["material"].split("\n") if line]
            continue
        kind = next((code for word, code in KIND if word in item["name"]), "")
        # 大题后面写着“每题 4 分”的，题里没单独写分值的照它算。
        each = re.search(r"每(?:小)?题\s*(\d+(?:\.\d+)?)\s*分", item["note"])
        questions = []
        for one in item["questions"]:
            stem = one["stem"].strip()
            questions.append(
                Question(
                    number=one["number"],
                    qtype=kind,
                    score=_score(stem) or (float(each.group(1)) if each else 0),
                    figure=bool(FIGURE.search(stem)),
                    lead=one["lead"],
                    stem=stem,
                )
            )
        try:
            sections.append(
                Section(
                    name=item["name"],
                    note=item["note"],
                    material=item["material"],
                    questions=questions,
                )
            )
        except ValidationError:
            raise IngestError(
                f"“{item['name'] or '试题'}”这一大题里题号从头又来了一遍，前面却没有"
                "“（一）”这样的小标题，分不清是哪一篇的题。小标题要单占一行、顶格写。"
            ) from None
    return sections, outside


def _numbered(text: str, pattern: str) -> int:
    found = re.search(pattern, text[:800])
    return int(found.group(1) or found.group(2)) if found else 0


def _head(text: str) -> str:
    """卷首的说明：第一个大题、第一道题前面的那几行（考试时间、满分写在那里）。"""
    out = []
    for line in _lines(text):
        if HEAD.match(line) or NUMBER.match(line):
            break
        out.append(line)
    return "\n".join(out)


def build(draft: Draft) -> tuple[Paper, list[str]]:
    """贴进来的文字变成题库里的一份卷子。切不出三道题就报错。"""
    sections, outside = split(draft.text)
    if sum(len(section.questions) for section in sections) < LEAST:
        raise IngestError(
            "没切出题来：题目的题号要顶格写（1. 2. 3.），一道题另起一行；大题用“一、”“二、”开头。"
        )
    scores = [question.score for section in sections for question in section.questions]
    head = _head(draft.text)
    # 满分：卷首写了的照卷首；没写、可是每道题都认出了分值，就是加起来；再有没认出的只能空着。
    total = float(_numbered(head, r"满分\s*(\d+)|共\s*(\d+)\s*分")) or (
        sum(scores) if all(score > 0 for score in scores) else 0
    )
    paper = Paper(
        stage=draft.stage,
        subject=draft.subject,
        year=draft.year,
        season=draft.season.strip(),
        title=draft.title.strip()
        or f"{draft.year} 年上海{draft.stage}{subjects.name(draft.subject)}卷",
        kind=draft.kind,
        source=draft.source.strip(),
        quality=draft.quality.strip() or "家长自己贴进来存的，没逐题核过。",
        minutes=_numbered(head, r"(\d+)\s*分钟"),
        total=total,
        complete=draft.complete,
        sections=sections,
    )
    return paper, outside


def file_name(paper: Paper) -> str:
    return f"{paper.subject}-{paper.year}{f'-{paper.season}' if paper.season else ''}.yaml"


def preview(draft: Draft) -> dict:
    """切出来的样子，先给家长看。"""
    paper, outside = build(draft)
    return {
        "title": paper.title,
        "count": len(paper.questions),
        "minutes": paper.minutes,
        "total": paper.total,
        "unscored": sum(1 for question in paper.questions if question.score <= 0),
        "outside": outside[:8],
        "sections": [
            {
                "name": section.name,
                "note": section.note,
                "material": section.material[:80],
                "questions": [
                    {
                        "number": question.number,
                        "score": question.score,
                        "qtype": question.qtype,
                        "figure": question.figure,
                        "lead": question.lead[:60],
                        "head": question.stem.split("\n")[0][:40],
                    }
                    for question in section.questions
                ],
            }
            for section in paper.sections
        ],
    }


def save(draft: Draft) -> Paper:
    """存进家长的那一栏（数据目录的 exams）。同一年同一科同一份，这份顶替原来的。"""
    paper, _ = build(draft)
    folder = loader.dump_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name(paper)
    path.write_text(dump_paper(paper), encoding="utf-8")
    try:
        back = Paper.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as error:
        path.unlink(missing_ok=True)
        raise IngestError(f"这份卷子存下来读不回来（{str(error)[:80]}），没有存") from None
    if back != paper:
        path.unlink(missing_ok=True)
        raise IngestError("这份卷子存下来和贴进来的不一样，没有存")
    return paper
