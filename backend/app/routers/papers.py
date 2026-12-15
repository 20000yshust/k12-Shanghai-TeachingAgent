# 作者: Niles Yang，商用必究
"""卷子和上传。"""

from __future__ import annotations

from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.container import Container, get_container, get_db
from app.db.models import Artifact, ArtifactKind, Paper, Student
from app.harness import papers
from app.harness.sessions import EngineError
from app.harness.store import add_artifact
from app.routers.practice import perform
from app.schemas import PaperCreateIn, PaperUpdateIn, ReviseIn, SolutionIn
from app.uploads import UploadError, is_pdf, save, save_pages

# ---------- 卷子 ----------
# 卷子：导入、看进度、改标题和参考解答、讲评。

papers_router = APIRouter(prefix="/api/papers", tags=["papers"])


class IntakeIn(BaseModel):
    fresh: bool = False  # 从头重读（比如一页都没读出来）


def _engine(container: Container):
    return container.get_engine()


@papers_router.post("", status_code=status.HTTP_202_ACCEPTED)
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


@papers_router.get("")
def list_them(request: Request, student_id: int = Query(gt=0)) -> list[dict]:
    """一个孩子的卷子，新的在前。"""
    return _engine(get_container(request)).paper_list(student_id)


# 这个要排在 /{paper_id} 前面，不然“overview”会被当成一份卷子的编号。
@papers_router.get("/overview")
def overview(request: Request, student_id: int = Query(gt=0)) -> dict:
    """“试卷”页最上面那块汇总：各科到现在的状况、每一次考试、要家长处理的卷子。"""
    try:
        return _engine(get_container(request)).paper_overview(student_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@papers_router.get("/{paper_id}")
def read(paper_id: int, request: Request) -> dict:
    """一份卷子现在的全貌。"""
    try:
        return _engine(get_container(request)).paper_view(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@papers_router.patch("/{paper_id}")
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


@papers_router.patch("/{paper_id}/items/{item_id}")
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


@papers_router.post("/{paper_id}/items/{item_id}/solve", status_code=status.HTTP_202_ACCEPTED)
async def solve_item(paper_id: int, item_id: int, request: Request) -> dict:
    """让验题员解一道题（老师判对、录卷时先没解的）。解完回卷子的全貌；解不出来回 409 和原因。"""
    engine = _engine(get_container(request))
    try:
        return await engine.solve_paper_item(paper_id, item_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@papers_router.post("/{paper_id}/items/{item_id}/revise")
async def revise(paper_id: int, item_id: int, payload: ReviseIn, request: Request) -> dict:
    """按采分点批过的主观题，学生改了第二稿：再批一遍，两稿都留着（升格）。"""
    engine = _engine(get_container(request))
    try:
        return await engine.revise_paper_item(paper_id, item_id, payload.text)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@papers_router.post("/{paper_id}/intake", status_code=status.HTTP_202_ACCEPTED)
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


@papers_router.get("/{paper_id}/review")
def review(paper_id: int, request: Request) -> dict:
    """一份卷子的讲评：还有哪几道要讲，讲过的每道题上说了什么、做了什么变式题。"""
    try:
        return _engine(get_container(request)).paper_review_view(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@papers_router.delete("/{paper_id}", status_code=status.HTTP_204_NO_CONTENT)
def discard(paper_id: int, request: Request) -> None:
    """扔掉一份没入库的卷子。"""
    try:
        _engine(get_container(request)).discard_paper(paper_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@papers_router.get("/{paper_id}/pages/{number}/guides", name="guides")
def paper_page_guides(
    paper_id: int, number: int, request: Request, db: Session = Depends(get_db)
) -> dict:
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


# ---------- 上传 ----------
# 上传：照片按张传，图片和 PDF 按页传；取回存好的文件。

files_router = APIRouter(prefix="/api/files", tags=["files"])

# 这几种是按页传的：录卷子的每一页，解题辅导时挑题用的那一页。
PAGE_KINDS = (str(ArtifactKind.PAPER_PAGE), str(ArtifactKind.SOURCE_PAGE))


MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def _read_upload(upload: UploadFile, limit: int = MAX_UPLOAD_BYTES) -> bytes:
    """分块读取上传内容，避免超大请求一次性吃光内存。"""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = upload.file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"文件太大，单次最多传 {limit // (1024 * 1024)} MB",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@files_router.post("")
def upload(
    request: Request,
    student_id: int = Form(gt=0),
    kind: str = Form(default=str(ArtifactKind.WORK_PHOTO)),
    file: UploadFile = File(),
) -> dict:
    """上传一张照片：拍的题目，或者拍的手写作答。存好后返回编号，交作业时带上。"""
    container = get_container(request)
    if kind not in (
        str(ArtifactKind.QUESTION_PHOTO),
        str(ArtifactKind.WORK_PHOTO),
        str(ArtifactKind.PAPER_PAGE),
    ):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="照片类型不对")
    with container.db.session() as db:
        student = db.get(Student, student_id)
        if student is None or student.archived_at is not None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    data = _read_upload(file)
    if is_pdf(data):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="这里一次只收一张图。PDF 请用按页上传",
        )
    with container.db.session() as db:
        artifact = add_artifact(
            db,
            kind=kind,
            student_id=student_id,
            **_saved(data, container),
        )
        return {"id": artifact.id, "url": f"/api/files/{artifact.id}", "kind": kind}


@files_router.post("/pages")
def upload_pages(
    request: Request,
    student_id: int = Form(gt=0),
    kind: str = Form(),
    file: UploadFile = File(),
) -> dict:
    """上传一个文件并拆成页：图片是一页，PDF 每页一页。

    按页序返回每一页。录卷子时每一页都收；解题辅导时孩子从这一页上挑出要问的题。
    """
    container = get_container(request)
    if kind not in PAGE_KINDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="这种内容不按页传"
        )
    with container.db.session() as db:
        student = db.get(Student, student_id)
        if student is None or student.archived_at is not None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    data = _read_upload(file)
    try:
        saved = save_pages(data, Path(container.settings.data_dir), max_pages=papers.MAX_PAGES)
    except UploadError as error:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(error)
        ) from error
    with container.db.session() as db:
        pages = [
            add_artifact(db, kind=kind, student_id=student_id, path=relative, media_type=media_type)
            for relative, media_type in saved
        ]
        return {
            "pages": [
                {
                    "id": page.id,
                    "url": f"/api/files/{page.id}",
                    "kind": kind,
                    "page": number,
                }
                for number, page in enumerate(pages, start=1)
            ]
        }


@files_router.get("/{artifact_id}/guides", name="file_guides")
def page_guides(artifact_id: int, request: Request) -> dict:
    """这一页上每一栏里行与行之间的空白（千分比）。界面上拖题目框时照它吸附。"""
    container = get_container(request)
    path = _page_path(container, artifact_id)
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这一页")
    return {"columns": papers.page_guides(path)}


def _saved(data: bytes, container) -> dict:
    """存一张图，存不了就回 415 和一句人话。"""
    try:
        relative, media_type = save(data, Path(container.settings.data_dir))
    except UploadError as error:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(error)
        ) from error
    return {"path": relative, "media_type": media_type}


def _page_path(container, artifact_id: int) -> Path | None:
    """按页传的那一页存在哪。不是这个学生按页传的图，就当没有。"""
    with container.db.session() as db:
        artifact = db.get(Artifact, artifact_id)
        if artifact is None or artifact.kind not in PAGE_KINDS:
            return None
        return Path(container.settings.data_dir) / artifact.path


@files_router.get("/{artifact_id}")
def serve(artifact_id: int, request: Request) -> FileResponse:
    container = get_container(request)
    with container.db.session() as db:
        artifact = db.get(Artifact, artifact_id)
        if artifact is None or not artifact.path:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个文件")
        target = Path(container.settings.data_dir) / artifact.path
        if not target.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
        return FileResponse(target, media_type=artifact.media_type)


# 按应用里挂载的先后排。两个中间隔着别的模块，main.py 里一个个点名，不整段接。
ROUTERS = (papers_router, files_router)
