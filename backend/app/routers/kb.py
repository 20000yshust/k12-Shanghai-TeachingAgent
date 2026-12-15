# 作者: Niles Yang，商用必究
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.container import get_db
from app.db.models import KnowledgePoint, KpGradeRequirement, KpPrerequisite
from app.grades import grade_label
from app.kb import loader
from app.kb.store import by_textbook, chapter_name
from app.kb.store import chapter_number as _number
from app.packs import load_subject_pack
from app.schemas import KpEditIn, iso_z

router = APIRouter(prefix="/api/kb", tags=["kb"])

LEVELS = ("识记", "理解", "掌握", "运用")


def _data(subject: str) -> loader.KbData:
    """一个学科的数据文件。没有这个学科的知识库就回 404。"""
    data = loader.read_subject(subject)
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"没有{subject}的知识库")
    return data


def _kps(db: Session, subject: str = "math") -> list[KnowledgePoint]:
    """一个学科的全部知识点，按年级、再按课本顺序（编号顺序）。"""
    rows = db.scalars(select(KnowledgePoint).where(KnowledgePoint.subject == subject)).all()
    return by_textbook(rows)


def _requirements(db: Session) -> dict[tuple[str, int], KpGradeRequirement]:
    rows = db.scalars(select(KpGradeRequirement)).all()
    return {(row.kp_id, row.grade): row for row in rows}


def _point(kp: KnowledgePoint, required: KpGradeRequirement | None) -> dict:
    return {
        "id": kp.id,
        "name": kp.name,
        "level": required.requirement if required else "",
        "tier_cap": required.tier_cap if required else None,
        "edited": kp.edited_at is not None
        or (required is not None and required.edited_at is not None),
    }


def _detail(db: Session, kp: KnowledgePoint) -> dict:
    required = _requirements(db).get((kp.id, kp.grade))
    prerequisite_ids = set(
        db.scalars(
            select(KpPrerequisite.prerequisite_id).where(KpPrerequisite.kp_id == kp.id)
        ).all()
    )
    # 先修可能在别的年级：按课本顺序排，先学到的在前。
    earlier = sorted(
        (db.get(KnowledgePoint, kp_id) for kp_id in prerequisite_ids),
        key=lambda other: (other.grade, other.id) if other is not None else (0, ""),
    )
    stamps = [stamp for stamp in (kp.edited_at, required.edited_at if required else None) if stamp]
    return {
        **_point(kp, required),
        "grade": kp.grade,
        "grade_label": grade_label(kp.grade),
        "chapter": kp.chapter,
        "strand": kp.strand,
        "description": kp.description,
        # 名和要求，哪样改过都算
        "edited_at": iso_z(max(stamps)) if stamps else None,
        "requires": [
            {"id": other.id, "name": other.name} for other in earlier if other is not None
        ],
    }


@router.get("/meta")
def meta(subject: str = Query(default="math", max_length=20)) -> dict:
    """知识库页顶上的说明：哪个地区的哪套教材、版本说明、难度分档。"""
    data = _data(subject)
    pack = load_subject_pack(data.subject)
    return {
        "subject": data.subject,
        "name": pack.name,
        # 课本上怎么称呼一章：“第 3 章”还是“第 3 单元”。
        "unit": data.unit,
        "region": data.region,
        "textbook": data.textbook,
        "edition_note": " ".join(data.edition_note.split()),
        "sources": data.sources,
        "levels": list(LEVELS),
        "orientation": pack.orientation,
        "difficulty_tiers": [
            {"id": tier.id, "name": tier.name, "note": tier.note} for tier in pack.difficulty_tiers
        ],
    }


@router.get("/tree")
def tree(
    db: Session = Depends(get_db), subject: str = Query(default="math", max_length=20)
) -> list[dict]:
    """一个学科的知识地图：年级 → 章 → 知识点。"""
    requirements = _requirements(db)
    grades: dict[int, dict] = {}
    for kp in _kps(db, subject):
        grade = grades.setdefault(
            kp.grade, {"grade": kp.grade, "name": grade_label(kp.grade), "chapters": {}}
        )
        chapter = grade["chapters"].get(kp.chapter)
        if chapter is None:
            chapter = {
                "label": kp.chapter,
                "name": chapter_name(kp.chapter),
                "number": _number(kp.chapter),
                "strand": kp.strand,
                "points": [],
            }
            grade["chapters"][kp.chapter] = chapter
        chapter["points"].append(_point(kp, requirements.get((kp.id, kp.grade))))
    for grade in grades.values():
        grade["chapters"] = list(grade["chapters"].values())
    return list(grades.values())


@router.get("/kps")
def search(
    db: Session = Depends(get_db),
    q: str = Query(default="", max_length=60),
    subject: str = Query(default="math", max_length=20),
    grade: int | None = Query(default=None, ge=6, le=12),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    """找知识点：按年级筛，按名字或编号搜。"""
    needle = q.strip().lower()
    found = []
    for kp in _kps(db, subject):
        if grade is not None and kp.grade != grade:
            continue
        if needle and needle not in kp.name.lower() and needle not in kp.id.lower():
            continue
        found.append({"id": kp.id, "name": kp.name, "grade": kp.grade, "chapter": kp.chapter})
        if len(found) >= limit:
            break
    return found


@router.get("/kps/{kp_id}")
def read_kp(kp_id: str, db: Session = Depends(get_db)) -> dict:
    kp = db.get(KnowledgePoint, kp_id)
    if kp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个知识点")
    return _detail(db, kp)


@router.patch("/kps/{kp_id}")
def edit_kp(kp_id: str, payload: KpEditIn, db: Session = Depends(get_db)) -> dict:
    """家长校对一个知识点。改过的以后载入数据文件时不再被覆盖。"""
    kp = db.get(KnowledgePoint, kp_id)
    if kp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个知识点")
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="名字不能是空的"
            )
        kp.name = name
    required = None
    if payload.requirement is not None or payload.tier_cap is not None:
        if payload.requirement is not None and payload.requirement not in LEVELS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"要求程度只能是：{'、'.join(LEVELS)}",
            )
        required = db.get(KpGradeRequirement, (kp.id, kp.grade))
        if required is None:
            required = KpGradeRequirement(kp_id=kp.id, grade=kp.grade)
            db.add(required)
        if payload.requirement is not None:
            required.requirement = payload.requirement
        if payload.tier_cap is not None:
            required.tier_cap = payload.tier_cap
    loader.mark_edited(db, kp if payload.name is not None else None, required)
    db.commit()
    db.refresh(kp)
    return _detail(db, kp)


@router.post("/load")
def load(db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)) -> dict:
    """重新载入数据文件。家长改过的不动；文件里删掉的知识点退场（家长改过、还有记录用到的留着）。

    说了 subject 就只载这一个学科，不说就每个学科都载。
    """
    try:
        datas = [loader.read_subject(subject)] if subject else loader.read_all()
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"数据文件有问题：{error}"
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    if subject and datas[0] is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"没有{subject}的知识库")
    if subject:
        report = loader.refresh(db, datas[0])
        loader.remember(db, subject, loader.subject_file(subject))
        return report
    total = loader.sync_all(db, datas)
    for data in datas:
        loader.remember(db, data.subject, loader.subject_file(data.subject))
    return {key: value for key, value in total.items() if key != "subjects"} | {
        "by_subject": total["subjects"]
    }
