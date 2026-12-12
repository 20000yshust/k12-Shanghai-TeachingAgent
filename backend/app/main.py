from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app import APP_VERSION
from app.config import REPO_ROOT, Settings
from app.container import Container
from app.harness import subjects as subject_book
from app.harness import weekly
from app.harness import worksheets as sheet_book
from app.harness.sessions import recover_interrupted
from app.harness.store import sweep_orphan_uploads
from app.llm.types import LLMError
from app.routers import (
    confirmations,
    decisions,
    explore,
    extensions,
    files,
    kb,
    llm,
    memory,
    meta,
    mistakes,
    onboarding,
    papers,
    parent,
    questions,
    recommendations,
    reports,
    sessions,
    settings,
    students,
    system,
    tutoring,
    usage,
    weeks,
    worksheets,
)

ROUTERS = (
    system.router,
    settings.router,
    llm.router,
    students.router,
    meta.router,
    kb.router,
    questions.router,
    parent.router,
    mistakes.router,
    weeks.router,
    onboarding.router,
    papers.router,
    reports.router,
    tutoring.router,
    usage.router,
    worksheets.router,
    memory.router,
    sessions.router,
    confirmations.router,
    decisions.router,
    files.router,
    extensions.router,
    explore.router,
    recommendations.router,
)


def frontend_dist(settings: Settings) -> Path | None:
    """构建好的界面在哪。没构建过就当没有：接口照常提供，界面用开发服务器看。"""
    path = settings.frontend_dist or REPO_ROOT / "frontend" / "dist"
    return path if (path / "index.html").is_file() else None


def build_app(settings: Settings | None = None) -> FastAPI:
    """应用工厂。启动：uvicorn "app.main:build_app" --factory --port 8000"""
    container = Container.create(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        container.db.initialise()
        # 上次关应用时没跑完的流程记成中断，会话放回能接着练的状态。
        recover_interrupted(container.db.session_factory)
        # 上次关应用时还没出完的练习卷：标成停了一半，家长想出就接着出。
        sheet_book.recover(container.db.session_factory)
        # 知识库跟着数据文件走：新装的学科补上，数据文件改过的重新载入。
        if container.settings.autoload_kb:
            with container.db.session_factory() as db:
                subject_book.sync_at_start(db)
        # 漏掉的补上：过日子的每日计划收掉、今天的排好；前几周没写的周报和记忆巩固放后台做。
        with container.db.session_factory() as db:
            weekly.catch_up(db, container.get_engine)
        # 传了却没用上的图片顺手清掉。清不干净也不耽误开机。
        try:
            with container.db.session_factory() as db:
                sweep_orphan_uploads(db, Path(container.settings.data_dir))
        except OSError as error:
            logging.getLogger(__name__).warning("清理没用的上传件失败：%s", error)
        yield
        if container.engine is not None:
            await container.engine.close()
        if container.maker is not None:
            await container.maker.close()

    app = FastAPI(title="课外辅导 Agent", version=APP_VERSION, lifespan=lifespan)
    app.state.container = container
    app.add_middleware(
        CORSMiddleware,
        allow_origins=container.settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(LLMError)
    async def on_llm_error(_request: Request, error: LLMError) -> JSONResponse:
        # 模型接口的问题一律 502/503：不是前端的错，重试可能有用。
        return JSONResponse(
            status_code=503 if error.retryable else 502,
            content={"detail": str(error), "retryable": error.retryable},
        )

    for router in ROUTERS:
        app.include_router(router)

    # 界面：构建好的单页应用由后端一起提供，启动时只需要起这一个进程。
    # 这条要放在所有接口之后，不然会把接口也接走。
    dist = frontend_dist(container.settings)
    if dist is not None:
        root = dist.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def frontend(path: str) -> FileResponse:
            if path == "api" or path.startswith("api/"):
                raise HTTPException(status_code=404, detail="没有这个接口")
            candidate = (root / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(root):
                # 文件名带内容指纹，内容变了名字就变，可以放心让浏览器一直存着。
                return FileResponse(
                    candidate, headers={"Cache-Control": "max-age=31536000, immutable"}
                )
            # 其余路径都回首页，由界面自己认出是哪一页。
            return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})

    return app
