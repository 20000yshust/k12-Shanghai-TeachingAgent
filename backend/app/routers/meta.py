from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import APP_VERSION
from app.deps import get_db
from app.grades import GRADES, grade_label, grade_name
from app.harness import subjects as subject_book
from app.packs import load_stages, load_subject_pack, stage_for_grade
from app.schemas import AVATARS, StageRef

router = APIRouter(prefix="/api/meta", tags=["meta"])


class GradeOption(BaseModel):
    value: int
    label: str = Field(description="界面显示的年级，例如 六年级（预备班）")
    name: str
    stage: StageRef


class StageOut(BaseModel):
    id: str
    name: str
    grades: list[int]
    session_minutes: dict[str, int]
    daily_limit_minutes: int
    # 课外探索一次最多聊多久。也算在 daily_limit_minutes 里。
    explore_minutes: int = 0
    parent_involvement: str
    report_cadence: str
    rhythm: str
    interaction: str


class TierOut(BaseModel):
    id: int
    name: str
    note: str = ""


class ErrorTypeOut(BaseModel):
    id: str
    name: str


class SubjectRef(BaseModel):
    id: str
    name: str
    # 知识库里有哪几个年级的知识点。空的表示这一科的知识库还没载入。
    grades: list[int] = []
    orientation: str = ""
    difficulty_tiers: list[TierOut] = []
    error_types: list[ErrorTypeOut] = []


class BootOut(BaseModel):
    version: str
    grades: list[GradeOption]
    stages: list[StageOut]
    subjects: list[SubjectRef]
    avatars: list[str]


@router.get("/boot", response_model=BootOut)
def boot(db: Session = Depends(get_db)) -> BootOut:
    """界面启动时一次取齐：年级、学段、学科包。"""
    covered = subject_book.grades(db)
    return BootOut(
        version=APP_VERSION,
        grades=[
            GradeOption(
                value=grade,
                label=grade_label(grade),
                name=grade_name(grade),
                stage=StageRef.of(stage_for_grade(grade)),
            )
            for grade in GRADES
        ],
        stages=[
            StageOut(
                id=stage.id,
                name=stage.name,
                grades=stage.grades,
                session_minutes={
                    "min": stage.session_minutes.min,
                    "max": stage.session_minutes.max,
                },
                daily_limit_minutes=stage.daily_limit_minutes,
                explore_minutes=stage.explore_minutes,
                parent_involvement=stage.parent_involvement,
                report_cadence=stage.report_cadence,
                rhythm=stage.rhythm,
                interaction=stage.interaction,
            )
            for stage in load_stages()
        ],
        # 按“语数英理化”的次序给，界面上照这个排。
        subjects=[
            _subject(subject_id, sorted(covered.get(subject_id, set())))
            for subject_id in subject_book.known()
        ],
        avatars=AVATARS,
    )


def _subject(subject_id: str, grades: list[int]) -> SubjectRef:
    """学科包里界面要用的东西：难度分档、错因分类、难度取向、知识库覆盖的年级。"""
    pack = load_subject_pack(subject_id)
    return SubjectRef(
        id=subject_id,
        name=pack.name,
        grades=grades,
        orientation=pack.orientation,
        difficulty_tiers=[
            TierOut(id=tier.id, name=tier.name, note=tier.note) for tier in pack.difficulty_tiers
        ],
        error_types=[ErrorTypeOut(id=item.id, name=item.name) for item in pack.error_types],
    )
