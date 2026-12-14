"""学科包与学段配置。

学科包定义"怎么分析"：知识怎么组织、错因分类、掌握度模型、批改方式、交互组件、提示词。
学段配置定义"节奏和交互"：单次时长、家长参与、语气。两者互相独立。
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from string import Template
from typing import Literal

import yaml
from pydantic import BaseModel, Field, PrivateAttr

from app.files import files_in

PACKS_DIR = Path(__file__).resolve().parent
SUBJECTS_DIR = PACKS_DIR / "subjects"
# 各科共用的提示词。学科特有的说法（公式怎么写、有哪些题型）在学科包的 notes 里，填进去。
SHARED_DIR = SUBJECTS_DIR / "_shared"
SHARED_PROMPTS = SHARED_DIR / "prompts"
STAGES_FILE = PACKS_DIR / "stages.yaml"

KnowledgeStructure = Literal["chain", "network", "block", "skill"]
MasteryModel = Literal["kp_tier", "skill_level", "accumulation"]


class DifficultyTier(BaseModel):
    id: int
    name: str
    note: str = ""  # 这一档的题长什么样，出题员、验题员、标注员都看它


class ErrorType(BaseModel):
    id: str
    name: str
    description: str = ""


class GradingConfig(BaseModel):
    method: str
    auto_check: str | None = None


class ExploreStyle(BaseModel):
    """课外探索怎么玩：填进教练的岗位说明。"""

    playstyle: str = ""


class SubjectNotes(BaseModel):
    """这一科的题和作答怎么写、怎么读。填进各科共用的提示词，提示词本身不用每个学科抄一遍。"""

    # 公式、符号、外文怎么写。出题、解题、批改、读图都用它。
    writing: str = ""
    # 课本没直接讲、但顺着课内知识想得出来的方法，举两个例子。
    beyond: str = ""
    # 有哪些题型。标注员从里面选。
    question_types: str = ""
    # 什么样的题算容易。标注员判断难度档时用。
    easy: str = "一步就能做出来的题"
    # 教练回话时怎么写，接在“reply 用自然的中文”后面。
    reply_style: str = ""
    # 出题员自己出的题，默认算哪一种题型。理科是解答题，文科是填空题。
    plain_type: str = "解答题"


class SubjectPack(BaseModel):
    id: str
    name: str
    knowledge_structure: KnowledgeStructure
    mastery_model: MasteryModel
    difficulty_tiers: list[DifficultyTier] = Field(min_length=1)
    error_types: list[ErrorType] = Field(min_length=1)
    grading: GradingConfig
    interaction: list[str] = []
    # 写小结时值得多看一眼的地方（各科不一样），填进记忆管理员的提示词。
    memory_guide: list[str] = []
    # 难度取向，填进教练的岗位说明。这个应用按拔高定位，给学有余力的学生用。
    orientation: str = ""
    explore: ExploreStyle = ExploreStyle()
    notes: SubjectNotes = SubjectNotes()
    # 只写要换掉的提示词；没写的用各科共用的那一份。
    prompts: dict[str, str] = {}

    _dir: Path = PrivateAttr()

    def error_type_ids(self) -> list[str]:
        return [item.id for item in self.error_types]

    def error_type_name(self, error_type_id: str) -> str:
        for item in self.error_types:
            if item.id == error_type_id:
                return item.name
        return error_type_id

    def tier_name(self, tier: int) -> str:
        for item in self.difficulty_tiers:
            if item.id == tier:
                return item.name
        return f"第 {tier} 档"

    def tier_note(self, tier: int) -> str:
        """这一档的题长什么样。"""
        for item in self.difficulty_tiers:
            if item.id == tier:
                return item.note
        return ""

    def tier_names(self) -> list[str]:
        return [item.name for item in self.difficulty_tiers]

    @property
    def top_tier(self) -> int:
        return self.difficulty_tiers[-1].id

    def tier_lines(self) -> str:
        """全部档位和含义，一行一档。"""
        return "\n".join(f"{item.id}：{item.name}——{item.note}" for item in self.difficulty_tiers)

    def prompt_path(self, prompt_key: str) -> Path:
        """一份提示词在哪个文件里：学科包自己写了的用自己的，其余用各科共用的。"""
        if prompt_key in self.prompts:
            return self._dir / self.prompts[prompt_key]
        return SHARED_PROMPTS / f"{prompt_key}.md"

    def render(self, prompt_key: str, **params: str) -> str:
        """读出一份提示词并填入参数。参数写成 $名字，这样提示词里的花括号不受影响。

        学科的名字、怎么写公式、有哪些题型，这些由学科包自己带进去；调用方另外给的照给的。
        """
        path = self.prompt_path(prompt_key)
        if not path.is_file():
            raise KeyError(f"学科包 {self.id} 没有 {prompt_key} 的提示词")
        text = path.read_text(encoding="utf-8")
        built_in = {
            "subject_name": self.name,
            "writing": self.notes.writing,
            "beyond": self.notes.beyond,
            "question_types": self.notes.question_types,
            "easy": self.notes.easy,
            "reply_style": self.notes.reply_style,
        }
        return Template(text).substitute(**{**built_in, **params})


@cache
def load_subject_pack(subject_id: str) -> SubjectPack:
    directory = SUBJECTS_DIR / subject_id
    path = directory / "pack.yaml"
    if not path.is_file():
        raise KeyError(f"没有这个学科包：{subject_id}")
    pack = SubjectPack.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    pack._dir = directory
    return pack


def prompt_keys() -> list[str]:
    """各科共用的提示词有哪些。"""
    return sorted(path.stem for path in files_in(SHARED_PROMPTS, "*.md"))


def list_subject_packs() -> list[str]:
    return sorted(
        path.parent.name
        for path in files_in(SUBJECTS_DIR, "*/pack.yaml")
        if not path.parent.name.startswith("_")
    )


class MinutesRange(BaseModel):
    min: int
    max: int


class StageConfig(BaseModel):
    id: str
    name: str
    grades: list[int]
    # 排计划用的量：一次练习按多久排题、一天按多久排。不是时长上限，练超了不拦。
    session_minutes: MinutesRange
    daily_limit_minutes: int
    parent_involvement: str
    report_cadence: str
    student_autonomy: str
    tone: str
    rhythm: str = ""
    interaction: str = ""
    explore_style: str = ""  # 这个学段探索时怎么带，填进教练的岗位说明
    # 画像分的尺子怎么叫：满分是哪个水平、85 分叫什么、95 分那条线叫什么。
    # 高中说清北，初中说竞赛拓展。
    scale_top: str = "清北水平"
    scale_excellent: str = "优秀"
    scale_line: str = "清北线"


@cache
def load_stages() -> tuple[StageConfig, ...]:
    data = yaml.safe_load(STAGES_FILE.read_text(encoding="utf-8"))
    return tuple(StageConfig.model_validate(item) for item in data["stages"])


def stage_for_grade(grade: int) -> StageConfig:
    for stage in load_stages():
        if grade in stage.grades:
            return stage
    raise ValueError(f"年级 {grade} 不在预备班到高三的范围内")
