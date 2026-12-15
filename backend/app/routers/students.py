# 作者: Niles Yang，商用必究
"""学生：档案、初始化、家长总览。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.container import get_container, get_db
from app.db.models import Student
from app.harness import combos as combo_book
from app.harness import monthly, onboarding, parent, planning, progress, promotion, student_model
from app.harness import profile as profile_book
from app.harness import subjects as subject_book
from app.llm.usage import utcnow
from app.schemas import (
    ProgressIn,
    PromoteIn,
    PromotionOut,
    StudentCreate,
    StudentRead,
    StudentUpdate,
)

# ---------- 学生档案 ----------
# 学生档案：建档、改档案、成长路线图、档位变化、学科画像、升年级、今天的计划。

students_router = APIRouter(prefix="/api/students", tags=["students"])


def _read(db: Session, student: Student) -> StudentRead:
    """一个孩子的档案，带上他学的每一科，和要不要提醒家长升年级。"""
    return StudentRead.of(
        student,
        subjects=subject_book.of_student(db, student),
        promotion=PromotionOut(
            to_grade=student.grade + 1 if promotion.can_promote(student) else None,
            due=promotion.reminding(student),
        ),
    )


def _get_student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return student


@students_router.get("", response_model=list[StudentRead])
def list_students(db: Session = Depends(get_db)) -> list[StudentRead]:
    students = db.scalars(
        select(Student).where(Student.archived_at.is_(None)).order_by(Student.id)
    ).all()
    return [_read(db, student) for student in students]


@students_router.post("", response_model=StudentRead, status_code=status.HTTP_201_CREATED)
def create_student(payload: StudentCreate, db: Session = Depends(get_db)) -> StudentRead:
    student = Student(**payload.model_dump())
    db.add(student)
    db.commit()
    db.refresh(student)
    return _read(db, student)


@students_router.get("/{student_id}", response_model=StudentRead)
def read_student(student_id: int, db: Session = Depends(get_db)) -> StudentRead:
    return _read(db, _get_student(db, student_id))


@students_router.patch("/{student_id}", response_model=StudentRead)
def update_student(
    student_id: int, payload: StudentUpdate, db: Session = Depends(get_db)
) -> StudentRead:
    student = _get_student(db, student_id)
    fields = payload.model_dump(exclude_unset=True)
    for field, value in fields.items():
        setattr(student, field, value)
    db.commit()
    db.refresh(student)
    if "subject_weights" in fields:
        # 改了哪一科主攻：这两周还没定的周计划照新的份数重排（见 planning.redraft_open_weeks）。
        planning.redraft_open_weeks(db, student)
    return _read(db, student)


@students_router.delete("/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_student(student_id: int, db: Session = Depends(get_db)) -> None:
    """只归档，不真删。学生的作答和记忆是攒出来的，不能一键没了。"""
    student = _get_student(db, student_id)
    student.archived_at = utcnow()
    db.commit()


@students_router.get("/{student_id}/roadmap")
def roadmap(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)
) -> dict:
    """成长路线图：这一科本年级每一章、每个知识点到哪一步了。由代码按练习记录和进度标。
    不说学科就是孩子学的第一科。"""
    student = _get_student(db, student_id)
    return progress.roadmap(db, student, subject=subject or subject_book.of_student(db, student)[0])


@students_router.get("/{student_id}/tier-changes")
def tier_changes(student_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """最近的档位变化：每一次升档、降档都有是谁定的、为什么。各科的混在一起，每一条带着是哪一科。"""
    rows = student_model.tier_history(db, student_id=_get_student(db, student_id).id)
    for row in rows:
        row["subject"] = subject_book.of_kp(db, row["kp_id"])
        row["subject_name"] = subject_book.name(row["subject"])
    return rows


@students_router.get("/{student_id}/combos")
def combos(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)
) -> list[dict]:
    """推荐几组可以搭在一起练组合题的知识点。由代码按先修关系和课本顺序找，不问模型。
    不说学科就是孩子学的第一科。"""
    student = _get_student(db, student_id)
    return combo_book.suggest(db, student, subject or subject_book.of_student(db, student)[0])


@students_router.get("/{student_id}/profile")
def profile(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)
) -> dict:
    """学科画像：这一科现在什么水平（0–100，100 是清北水平）、能力六边形、增长曲线。

    全由代码按记录算，练完一次、录完一份卷子，再打开就是新的。不说学科就只给每一科的分。
    """
    student = _get_student(db, student_id)
    if subject and subject not in subject_book.known():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学科")
    record = profile_book.load(db, student)
    if not subject:
        return profile_book.overview(db, student, record=record)
    return profile_book.view(db, student, subject=subject, record=record)


@students_router.get("/{student_id}/promotion")
def promotion_view(student_id: int, db: Session = Depends(get_db)) -> dict:
    """升年级之前先看：会变什么、留着什么、开学先补什么。看了不算升。"""
    return promotion.preview(db, _get_student(db, student_id))


@students_router.post("/{student_id}/promote")
async def promote(
    request: Request, student_id: int, payload: PromoteIn, db: Session = Depends(get_db)
) -> dict:
    """给孩子升年级：归档上一学年、写衔接报告、换成新年级、重排计划。

    记忆的年度归档要问模型，放后台做，不耽误这一下。测试把它改成原地跑完再回话。
    """
    student = _get_student(db, student_id)
    try:
        move, report = promotion.promote(
            db,
            student,
            to_grade=payload.to_grade,
            subjects=payload.subjects,
            note=payload.note,
        )
    except promotion.PromotionError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    container = get_container(request)
    engine = container.get_engine()
    archive = promotion.archive_memory(engine.runtime, student.id, facts=report.narrative)
    if container.inline_actions:
        await archive
    else:
        engine.launch(archive)
    return {
        "move": {
            "id": move.id,
            "from_grade": move.from_grade,
            "to_grade": move.to_grade,
            "created_at": move.created_at.isoformat(),
        },
        "report_id": report.id,
        "student": _read(db, student),
    }


@students_router.post("/{student_id}/promotion/undo")
def undo_promotion(student_id: int, db: Session = Depends(get_db)) -> StudentRead:
    """撤回上一次升年级。升完已经练过、标过新年级进度的撤不回。"""
    student = _get_student(db, student_id)
    try:
        promotion.undo(db, student)
    except promotion.PromotionError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    return _read(db, student)


@students_router.get("/{student_id}/today")
def today(student_id: int, db: Session = Depends(get_db)) -> dict:
    """今天的计划：到期的复习、报告点名的重点、正在学的、练得少的。由代码按记录排，存在库里。

    上面记着做完了哪几件，所以练完回来还是同一张单子。
    """
    student = _get_student(db, student_id)
    view = planning.day_view(db, student, planning.ensure_day(db, student))
    # 刚过完的那个月，教练写了信：最上面给个入口（见 monthly.latest_letter）。
    view["letter"] = monthly.latest_letter(db, student_id)
    return view


# ---------- 初始化 ----------
# 初始化：做到哪一步了；家长说学校讲到哪了；初始化做完了开始正常用。

onboarding_router = APIRouter(prefix="/api/students/{student_id}", tags=["onboarding"])


@onboarding_router.get("/onboarding")
def view(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)
) -> dict:
    """初始化做到哪一步了。一科一份：不说学科就是孩子学的第一科。"""
    try:
        return onboarding.view(db, _get_student(db, student_id), subject=subject)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error


@onboarding_router.put("/progress")
def set_progress(student_id: int, payload: ProgressIn, db: Session = Depends(get_db)) -> dict:
    """家长说学校讲到哪了：本年级哪几章学过了、哪一章正在学。"""
    student = _get_student(db, student_id)
    try:
        progress.set_progress(
            db, student, subject=payload.subject, states=payload.chapters, note=payload.note
        )
    except progress.ProgressError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    return onboarding.view(db, student, subject=payload.subject)


@onboarding_router.post("/onboarding/finish")
def finish(student_id: int, db: Session = Depends(get_db)) -> dict:
    """初始化做完了，开始正常用。"""
    student = _get_student(db, student_id)
    onboarding.finish(db, student)
    return {"student": StudentRead.of(student), **onboarding.view(db, student)}


# ---------- 家长总览 ----------
# 家长总览：每个孩子今天用了多久、这一周练了多少、有什么在等着家长。

parent_router = APIRouter(prefix="/api/parent", tags=["parent"])


@parent_router.get("")
def overview(db: Session = Depends(get_db), day: date | None = Query(default=None)) -> dict:
    """家长总览：每个孩子今天用了多久、这一周练了多少、有什么在等着家长。不说是哪一天就是今天。"""
    return parent.overview(db, day=day)


# 按应用里挂载的先后排。三个中间隔着别的模块，main.py 里一个个点名，不整段接。
ROUTERS = (students_router, parent_router, onboarding_router)
