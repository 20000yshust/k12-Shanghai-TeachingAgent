# 作者: Niles Yang，商用必究
"""题库和练习卷。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from app.container import get_container, get_db
from app.db.models import KnowledgePoint, Question, Student
from app.harness import bank, drawing, qtypes, worksheets
from app.harness import subjects as subject_book
from app.harness.sessions import EngineError
from app.routers.practice import perform
from app.schemas import RetireIn, SheetFillIn, TagsIn, WorksheetIn, iso_z

# ---------- 题库 ----------
# 题库：给家长抽检用，改标签、下架。

questions_router = APIRouter(prefix="/api/questions", tags=["questions"])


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


@questions_router.get("")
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


@questions_router.get("/{question_id}/figures/{name}")
def question_figure(question_id: int, name: str, db: Session = Depends(get_db)) -> Response:
    """题目配的图。

    name 是 question（题目图）、solution（完整的解答图）、solution-3（解答图画到第 3 步）。
    """
    svg = drawing.svg(db.get(Question, question_id), name.removesuffix(".svg"))
    if svg is None:
        raise HTTPException(status_code=404, detail="这道题没有这张图")
    return Response(
        content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"}
    )


@questions_router.get("/tags")
def tags(db: Session = Depends(get_db)) -> list[dict]:
    """题库里在用的题挂了哪些标签，各有多少道。"""
    return bank.tally(db)["tags"]


@questions_router.get("/overview")
def overview(db: Session = Depends(get_db)) -> dict:
    """题库总览：公共的、贡献出来的、只留在自己题库里的各有多少。"""
    return bank.tally(db)


@questions_router.patch("/{question_id}")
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


@questions_router.post("/{question_id}/retire")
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


# ---------- 练习卷 ----------
# 练习卷：家长针对薄弱点开一张，题目在后台出。

worksheets_router = APIRouter(prefix="/api", tags=["worksheets"])


def _student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=404, detail="没有这个学生档案")
    return student


@worksheets_router.get("/students/{student_id}/weak")
def weak(
    student_id: int, subject: str = Query(default="math"), db: Session = Depends(get_db)
) -> list[dict]:
    """这一科的薄弱点，最该先练的在前。只按记录说。"""
    return worksheets.weak_points(db, _student(db, student_id), subject)


@worksheets_router.get("/students/{student_id}/qtypes")
def question_types(
    student_id: int, subject: str = Query(default="math"), db: Session = Depends(get_db)
) -> dict:
    """这一科、这个学段能勾的题型（预备班到初三是中考的，高一以上是高考的），照卷面上的先后排。"""
    return worksheets.types_of(_student(db, student_id), subject)


def _start(request: Request, db: Session, sheet) -> dict:
    """后台开始出题，把这张卷子现在的样子给界面。"""
    container = get_container(request)
    answer = worksheets.view(db, sheet)
    container.get_maker().start(container.get_engine().runtime, sheet.id)
    return answer


@worksheets_router.get("/worksheets")
def listing(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="")
) -> list[dict]:
    """一个孩子的练习卷，新开的在前。说了 subject 就只看那一科的。"""
    _student(db, student_id)
    sheets = worksheets.sheet_ids_of(db, student_id)
    return [
        worksheets.view(db, sheet) for sheet in sheets if not subject or sheet.subject == subject
    ]


@worksheets_router.post("/worksheets", status_code=202)
async def create(payload: WorksheetIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """家长开一张练习卷。题目后台出，拿着编号来问进度。"""
    student = _student(db, payload.student_id)
    subject = payload.subject or subject_book.of_student(db, student)[0]
    try:
        sheet = worksheets.create(
            db,
            student,
            subject=subject,
            kp_ids=payload.kp_ids,
            per_kp=payload.per_kp,
            tier_mode=payload.tier_mode,
            qtype_counts=payload.qtypes,
            combo_size=payload.combo_size,
            combo_count=payload.combo_count,
        )
    except (worksheets.SheetError, qtypes.QTypeError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return _start(request, db, sheet)


@worksheets_router.post("/worksheets/{sheet_id}/fill", status_code=202)
async def fill(
    sheet_id: int, payload: SheetFillIn, request: Request, db: Session = Depends(get_db)
) -> dict:
    """练习卷做完了，一键回填：录成一份卷子入库（错题本、学生模型、报告都照卷子走）。
    主观题带了作答的按采分点批。回卷子的全貌。"""
    engine = get_container(request).get_engine()
    try:
        paper_id = engine.start_fill(sheet_id, payload.model_dump())
    except EngineError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return await perform(
        get_container(request),
        paper_id,
        "intake",
        lambda: engine.fill_sheet(sheet_id, payload.model_dump()),
        check=engine.check_paper,
        view=engine.paper_view,
    )


@worksheets_router.get("/worksheets/{sheet_id}")
def read(
    sheet_id: int, db: Session = Depends(get_db), student_id: int | None = Query(default=None)
) -> dict:
    sheet = worksheets.get(db, sheet_id, student_id=student_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail="没有这张练习卷")
    return worksheets.view(db, sheet)


@worksheets_router.post("/worksheets/{sheet_id}/resume", status_code=202)
async def resume(sheet_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """接着出：没出出来的、还没轮到的重新排队。"""
    sheet = worksheets.get(db, sheet_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail="没有这张练习卷")
    if not worksheets.resume(db, sheet):
        raise HTTPException(status_code=409, detail="这张练习卷正在出，或者已经出好了")
    return _start(request, db, sheet)


@worksheets_router.delete("/worksheets/{sheet_id}", status_code=204)
async def drop(sheet_id: int, request: Request, db: Session = Depends(get_db)) -> None:
    sheet = worksheets.get(db, sheet_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail="没有这张练习卷")
    worksheets.remove(db, sheet)
    # 起后台任务要在事件循环里：这几个接口是 async 的。
    await get_container(request).get_maker().cancel(sheet_id)


# 按应用里挂载的先后排。两个中间隔着别的模块，main.py 里一个个点名，不整段接。
ROUTERS = (questions_router, worksheets_router)
