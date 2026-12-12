from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.container import Container
from app.db.models import Paper
from app.deps import get_container, get_db
from app.harness import papers
from app.harness.sessions import EngineError
from app.routers.support import perform
from app.schemas import PaperCreateIn, PaperUpdateIn, SolutionIn

router = APIRouter(prefix="/api/papers", tags=["papers"])


class IntakeIn(BaseModel):
    fresh: bool = False  # 从头重读（比如一页都没读出来）


def _engine(container: Container):
    return container.get_engine()


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create(payload: PaperCreateIn, request: Request) -> dict:
    """导入一份卷子。录入在后台跑，界面轮询状态；读完备好书目会停下来等家长核对。"""
    engine = _engine(get_container(request))
    try:
        paper_id = engine.start_paper(
            student_id=payload.student_id,
            artifact_ids=payload.artifact_ids,
            subject=payload.subject,
            title=payload.title,
            exam_date=payload.exam_date,
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return await perform(
        get_container(request),
        paper_id,
        "intake",
        lambda: engine.intake(paper_id),
        check=engine.check_paper,
        view=engine.paper_view,
    )


@router.get("")
def list_them(request: Request, student_id: int = Query(gt=0)) -> list[dict]:
    """一个孩子的卷子，新的在前。"""
    return _engine(get_container(request)).paper_list(student_id)


@router.get("/{paper_id}")
def read(paper_id: int, request: Request) -> dict:
    """一份卷子现在的全貌。"""
    try:
        return _engine(get_container(request)).paper_view(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@router.patch("/{paper_id}")
def update(paper_id: int, payload: PaperUpdateIn, request: Request) -> dict:
    """改标题、考试日期、分数、备注。"""
    engine = _engine(get_container(request))
    try:
        engine.update_paper(
            paper_id,
            title=payload.title,
            exam_date=payload.exam_date,
            total_score=payload.total_score,
            score=payload.score,
            note=payload.note,
        )
        return engine.paper_view(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@router.patch("/{paper_id}/items/{item_id}")
def correct_solution(paper_id: int, item_id: int, payload: SolutionIn, request: Request) -> dict:
    """改一道题的参考解答：录卷子时核对漏了的，之后在这里改。讲评和出变式题都以它为准。"""
    engine = _engine(get_container(request))
    try:
        engine.correct_solution(
            paper_id,
            item_id,
            solution_steps=payload.solution_steps,
            final_answer=payload.final_answer,
            key_idea=payload.key_idea,
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return engine.paper_view(paper_id)


@router.post("/{paper_id}/intake", status_code=status.HTTP_202_ACCEPTED)
async def intake(paper_id: int, payload: IntakeIn, request: Request) -> dict:
    """接着录入（中断或出错之后），或者从头重读。"""
    engine = _engine(get_container(request))
    return await perform(
        get_container(request),
        paper_id,
        "intake",
        lambda: engine.intake(paper_id, fresh=payload.fresh),
        check=engine.check_paper,
        view=engine.paper_view,
    )


@router.get("/{paper_id}/review")
def review(paper_id: int, request: Request) -> dict:
    """一份卷子的讲评：还有哪几道要讲，讲过的每道题上说了什么、做了什么变式题。"""
    try:
        return _engine(get_container(request)).paper_review_view(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@router.delete("/{paper_id}", status_code=status.HTTP_204_NO_CONTENT)
def discard(paper_id: int, request: Request) -> None:
    """扔掉一份没入库的卷子。"""
    try:
        _engine(get_container(request)).discard_paper(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@router.get("/{paper_id}/pages/{number}/guides")
def guides(paper_id: int, number: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """某一页上每一栏里行与行之间的空白（千分比）。界面上拖题目框时照它吸附。"""
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这份卷子")
    pages = papers.pages_of(db, paper)
    if not 1 <= number <= len(pages):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这一页")
    container = get_container(request)
    path = Path(container.settings.data_dir) / pages[number - 1].path
    return {"page": number, "columns": papers.page_guides(path)}
