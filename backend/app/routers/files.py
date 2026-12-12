from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse

from app.db.models import Artifact, ArtifactKind, Student
from app.deps import get_container
from app.harness import papers
from app.harness.store import add_artifact
from app.uploads import UploadError, is_pdf, save, save_pages

router = APIRouter(prefix="/api/files", tags=["files"])

# 这几种是按页传的：录卷子的每一页，解题辅导时挑题用的那一页。
PAGE_KINDS = (str(ArtifactKind.PAPER_PAGE), str(ArtifactKind.SOURCE_PAGE))


@router.post("")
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
    data = file.file.read()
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


@router.post("/pages")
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
    data = file.file.read()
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


@router.get("/{artifact_id}/guides")
def guides(artifact_id: int, request: Request) -> dict:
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


@router.get("/{artifact_id}")
def serve(artifact_id: int, request: Request) -> FileResponse:
    container = get_container(request)
    with container.db.session() as db:
        artifact = db.get(Artifact, artifact_id)
        if artifact is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个文件")
        return FileResponse(
            Path(container.settings.data_dir) / artifact.path, media_type=artifact.media_type
        )
