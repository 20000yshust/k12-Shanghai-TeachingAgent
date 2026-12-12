from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from app.db.models import KnowledgePoint, Question, Student
from app.deps import get_db
from app.harness import bank
from app.harness import subjects as subject_book
from app.schemas import RetireIn, TagsIn, iso_z

router = APIRouter(prefix="/api/questions", tags=["questions"])


def _kp_names(db: Session) -> dict[str, str]:
    return {kp.id: kp.name for kp in db.scalars(select(KnowledgePoint)).all()}


def _row(db: Session, question: Question, names: dict[str, str]) -> dict:
    """题库里的一道题。owner 是这道题是为哪个孩子录的、出的；shared 说的是别的孩子能不能练到。"""
    owner = db.get(Student, question.owner_id) if question.owner_id is not None else None
    return {
        "id": question.id,
        "stem": question.stem,
        "key_idea": question.key_idea,
        "solution_steps": question.solution_steps,
        "final_answer": question.final_answer,
        "difficulty_tier": question.difficulty_tier,
        "kp_ids": question.kp_ids,
        "kp_names": [names.get(kp_id, kp_id) for kp_id in question.kp_ids],
        "grade": question.grade,
        "status": question.status,
        "retired_reason": question.retired_reason,
        "times_used": question.times_used,
        "verification": question.verification or {},
        "tags": question.tags or [],
        "source": question.source,
        "origin": question.origin,
        # 哪一科的题。出题、录卷子的时候按当时的学科记下的。
        "subject": question.subject,
        "subject_name": subject_book.name(question.subject),
        "owner": {"id": owner.id, "name": owner.name} if owner is not None else None,
        "shared": bank.shared_by(question, db),
        "created_at": iso_z(question.created_at),
    }


@router.get("")
def list_questions(
    db: Session = Depends(get_db),
    status_filter: str | None = Query(default=None, alias="status"),
    kp_id: str = Query(default="", max_length=20),
    tag: str = Query(default="", max_length=bank.TAG_LENGTH),
    source: str = Query(default="", max_length=20),
    tier: int | None = Query(default=None, ge=1, le=10),
    scope: str | None = Query(default=None, pattern="^(public|private)$"),
    student_id: int | None = Query(default=None, gt=0),
    subject: str = Query(default="", max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    """题库，给家长抽检用。

    公共库（谁都能用的）和只留在某个孩子自己题库里的可以分开看：scope=public / private，
    student_id 是看为哪个孩子录的、出的题，subject 是只看哪一科的。
    五科的题混在一起，每道题带着学科。
    """
    conditions = []
    if subject:
        conditions.append(Question.subject == subject)
    if status_filter:
        conditions.append(Question.status == status_filter)
    if kp_id:
        conditions.append(cast(Question.kp_ids, String).like(f'%"{kp_id}"%'))
    if source:
        conditions.append(Question.source == source)
    if tier is not None:
        conditions.append(Question.difficulty_tier == tier)
    if scope == "public":
        conditions.append(bank.public())
    elif scope == "private":
        conditions.append(bank.private())
    if student_id is not None:
        conditions.append(Question.owner_id == student_id)
    if tag:
        # 标签多是中文，库里的中文是转义存的，没法直接搜文本：取出来一对一对地比。题库不大。
        conditions.append(
            Question.id.in_(
                row.id
                for row in db.execute(select(Question.id, Question.tags).where(*conditions)).all()
                if tag in (row.tags or [])
            )
        )
    rows = db.scalars(
        select(Question).where(*conditions).order_by(Question.id.desc()).limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(Question).where(*conditions)) or 0
    names = _kp_names(db)
    return {"rows": [_row(db, question, names) for question in rows], "total": total}


@router.get("/tags")
def tags(db: Session = Depends(get_db)) -> list[dict]:
    """题库里在用的题挂了哪些标签，各有多少道。"""
    return bank.tally(db)["tags"]


@router.get("/overview")
def overview(db: Session = Depends(get_db)) -> dict:
    """题库总览：公共的、贡献出来的、只留在自己题库里的各有多少。"""
    return bank.tally(db)


@router.patch("/{question_id}")
def edit_tags(question_id: int, payload: TagsIn, db: Session = Depends(get_db)) -> dict:
    """改这道题的标签。标签是题库里筛选用的，比如 期中、2025；录卷子时按卷名自动挂过一回。"""
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这道题")
    tags = bank.clean_tags(payload.tags)
    if len(tags) > bank.MAX_TAGS or any(len(tag) > bank.TAG_LENGTH for tag in tags):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"标签最多 {bank.MAX_TAGS} 个，每个不超过 {bank.TAG_LENGTH} 个字",
        )
    # JSON 列要整个换掉才记得住改动。
    question.tags = tags
    db.commit()
    db.refresh(question)
    return _row(db, question, _kp_names(db))


@router.post("/{question_id}/retire")
def retire(question_id: int, payload: RetireIn, db: Session = Depends(get_db)) -> dict:
    """家长发现这道题有问题：下架。以后不再出给任何孩子。"""
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这道题")
    question.status = "retired"
    question.retired_reason = payload.reason.strip() or "家长标为有问题"
    db.commit()
    db.refresh(question)
    return _row(db, question, _kp_names(db))
