# 作者: Niles Yang，商用必究
"""真题库的一份卷子长什么样。

上海不公开发布中考、高考试卷，网上流传的多是扫描图和回忆版。这里只收文字版：每份卷子一个文件
（app/exams/data/<中考|高考>/<学科>-<年份>.yaml），一道题一条，写明出处和可信程度（kind、quality）。
考点（kps）是知识地图里的知识点名字，或者名字里的一截，押题的时候靠它在知识地图里找知识点。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# 文件里写错的字段名直接报错，不要悄悄忽略。
STRICT = ConfigDict(extra="forbid")

KINDS = ("公开转录", "回忆版")


class Question(BaseModel):
    model_config = STRICT

    number: int = Field(ge=1, le=60)
    # 对着题型目录的代码（choice、fill、solve、theme、material…）；对不上的空着。
    qtype: str = ""
    score: float = Field(default=0, ge=0, le=100)  # 这一题几分；回忆版上看不到的是 0
    kps: list[str] = Field(default_factory=list, max_length=6)
    figure: bool = False  # 原题有图
    # 这一道前面连着的材料（阅读的正文、实验的流程）。印在题号前面。
    lead: str = ""
    stem: str = Field(min_length=1)
    answer: str = ""
    solution: str = ""


class Section(BaseModel):
    model_config = STRICT

    name: str = ""
    note: str = ""  # 大题后面的那一括号（本大题共 6 小题，每小题 4 分，满分 24 分）
    # 第一个问题前面共用的材料（这一大题的导语、主题的背景）。
    material: str = ""
    questions: list[Question] = Field(min_length=1)

    @model_validator(mode="after")
    def _numbers_are_unique(self):
        numbers = [question.number for question in self.questions]
        if len(set(numbers)) != len(numbers):
            raise ValueError("同一大题里有题号重复的题")
        return self


class Paper(BaseModel):
    model_config = STRICT

    stage: Literal["中考", "高考"]
    subject: str = Field(pattern=r"^[a-z][a-z_]*$")
    year: int = Field(ge=2010, le=2100)
    season: str = ""  # 高考写春考、秋考；中考留空
    title: str = Field(min_length=1)
    kind: str = KINDS[1]  # 公开转录 / 回忆版
    source: str = ""  # 从哪里收来的
    quality: str = ""  # 给家长看的实话：哪里可能不准
    minutes: int = Field(default=0, ge=0)  # 考试时长
    total: float = Field(default=0, ge=0)  # 满分
    # 卷子全不全。全的卷子才拿来定模拟卷的卷面结构。
    complete: bool = True
    # 参考答案整段。回忆版的答案常常对不到每一道题，就不硬拆。
    answer_text: str = ""
    sections: list[Section] = Field(min_length=1)

    @property
    def key(self) -> str:
        """哪一年的哪一份：2026 年秋考数学就是 2026秋考。"""
        return f"{self.year}{self.season}"

    @property
    def questions(self) -> list[Question]:
        return [question for section in self.sections for question in section.questions]

    def walk(self) -> Iterator[tuple[int, Section, Question]]:
        """按卷面顺序一道一道过：这道是卷面上第几道（从 1 数）、在哪一大题。"""
        at = 0
        for section in self.sections:
            for question in section.questions:
                at += 1
                yield at, section, question

    @property
    def full_score(self) -> float:
        """各题分数加起来；有的题没写分数（回忆版），就是 0，页面上照实说不知道。"""
        return sum(question.score for question in self.questions)

    def shown(self) -> dict:
        """给页面看的：卷头要说清出处、可信程度，再是各大题。"""
        head = {
            "stage": self.stage,
            "subject": self.subject,
            "year": self.year,
            "season": self.season,
            "title": self.title,
            "kind": self.kind,
            "source": self.source,
            "quality": self.quality,
            "minutes": self.minutes,
            "total": self.total,
            "complete": self.complete,
            "count": len(self.questions),
            "answer_text": self.answer_text,
        }
        sections = [
            {
                "name": section.name,
                "note": section.note,
                "material": section.material,
                "questions": [],
            }
            for section in self.sections
        ]
        for at, section, question in self.walk():
            index = next(i for i, one in enumerate(self.sections) if one is section)
            sections[index]["questions"].append(
                {
                    "at": at,
                    "number": question.number,
                    "qtype": question.qtype,
                    "score": question.score,
                    "kps": question.kps,
                    "figure": question.figure,
                    "lead": question.lead,
                    "stem": question.stem,
                    "answer": question.answer,
                    "solution": question.solution,
                }
            )
        return {**head, "sections": sections}
