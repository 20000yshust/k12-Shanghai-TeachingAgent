# 作者: Niles Yang，商用必究
"""把一份卷子写成题库的 YAML 文件：题目用竖线块，一行一行看得清、改得动。"""

from __future__ import annotations

from collections.abc import Iterable

from app.exams.schema import Paper


def num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def scalar(value: bool | str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    # 引号里换行写成空格，两头的空格去掉。
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return '"' + text.strip() + '"'


def block(text: str, pad: str) -> str:
    text = text.strip("\n")
    if not text.strip():
        return ' ""'
    lines = [line.rstrip() for line in text.split("\n")]
    # 结尾没有换行的用 |-，竖线块读回来才和写出去的一样。
    marker = "|-" if not text.endswith("\n") else "|"
    return " " + marker + "\n" + "\n".join((pad + line).rstrip() for line in lines)


def listed(items: Iterable[str]) -> str:
    return "[" + ", ".join(scalar(item) for item in items) + "]"


def dump_paper(paper: Paper) -> str:
    out = [
        f"stage: {scalar(paper.stage)}",
        f"subject: {scalar(paper.subject)}",
        f"year: {paper.year}",
        f"season: {scalar(paper.season)}",
        f"title: {scalar(paper.title)}",
        f"kind: {scalar(paper.kind)}",
        f"source: {scalar(paper.source)}",
        f"quality: {scalar(paper.quality)}",
        f"minutes: {paper.minutes}",
        f"total: {num(paper.total)}",
        f"complete: {scalar(paper.complete)}",
        "answer_text:" + block(paper.answer_text, " " * 2),
        "sections:",
    ]
    for section in paper.sections:
        out += [
            f"  - name: {scalar(section.name)}",
            f"    note: {scalar(section.note)}",
            "    material:" + block(section.material, " " * 6),
            "    questions:",
        ]
        for question in section.questions:
            out += [
                f"      - number: {question.number}",
                f"        qtype: {scalar(question.qtype)}",
                f"        score: {num(question.score)}",
                "        kps: " + listed(question.kps),
                f"        figure: {scalar(question.figure)}",
                "        lead:" + block(question.lead, " " * 10),
                "        stem:" + block(question.stem, " " * 10),
                "        answer:" + block(question.answer, " " * 10),
                "        solution:" + block(question.solution, " " * 10),
            ]
    return "\n".join(out) + "\n"
