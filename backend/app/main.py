# 作者: Niles Yang，商用必究
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app import APP_VERSION, plugins
from app.config import REPO_ROOT, Settings
from app.container import Container
from app.harness import monthly, weekly
from app.harness import subjects as subject_book
from app.harness import worksheets as sheet_book
from app.harness.sessions import SWEEP_EVERY, idle_sessions, recover_interrupted
from app.harness.store import sweep_orphan_uploads
from app.llm.types import LLMError
from app.routers import (
    exams,
    extras,
    kb,
    mobile,
    mocks,
    papers,
    practice,
    questions,
    records,
    students,
    system,
    weeks,
)


# 挂上应用的先后，和合并路由文件之前一模一样：接口文档里路径的先后跟着它，
# 路径有重叠时也是先挂的先接。连着的几段用模块的 ROUTERS 整段接上；
# 被别的模块隔开的（启动元数据、问怎么用、解题辅导、家长页……）在这里一个个点名。
def _owned(routers, feature: str = "") -> list[tuple[APIRouter, str]]:
    """几段接口属于哪个功能（见 app/plugins.py）：功能关着的时候整段不挂。"""
    mine = routers if isinstance(routers, tuple) else (routers,)
    return [(router, feature) for router in mine]


ROUTES: tuple[tuple[APIRouter, str], ...] = (
    *_owned(mobile.ROUTERS, "mobile"),
    *_owned(system.ROUTERS),
    *_owned(students.students_router),
    *_owned(system.meta_router),
    *_owned(kb.router),
    *_owned(questions.questions_router),
    *_owned(students.parent_router),
    *_owned(records.mistakes_router),
    *_owned(weeks.router),
    *_owned(students.onboarding_router),
    *_owned(papers.papers_router),
    *_owned(mocks.mocks_router, "mocks"),
    *_owned(exams.exams_router, "exams"),
    *_owned(records.reports_router),
    *_owned(practice.help_router),
    *_owned(system.usage_router),
    *_owned(questions.worksheets_router, "sheets"),
    *_owned(records.memory_router),
    *_owned(practice.ROUTERS),
    *_owned(papers.files_router),
    *_owned(extras.ROUTERS, "explore"),
)


def frontend_dist(settings: Settings) -> Path | None:
    """构建好的界面在哪。没构建过就当没有：接口照常提供，界面用开发服务器看。"""
    path = settings.frontend_dist or REPO_ROOT / "frontend" / "dist"
    return path if (path / "index.html").is_file() else None


async def watch_idle(container: Container) -> None:
    """开着应用的时候，隔一阵看一回有没有孩子离开太久的练习，有就替他收尾。"""
    while True:
        await asyncio.sleep(SWEEP_EVERY)
        try:
            with container.db.session_factory() as db:
                left = idle_sessions(db)
            if left:
                await container.get_engine().sweep_idle()
        except Exception as error:  # 看一眼的事，不该把应用带倒
            logging.getLogger(__name__).warning("给离开太久的练习收尾没成：%s", error)


def build_app(settings: Settings | None = None) -> FastAPI:
    """应用工厂。启动：uvicorn "app.main:build_app" --factory --port 8000"""
    container = Container.create(settings)
    # 顶层目录里的功能开关（见 app/plugins.py）：每次建应用时重新认一遍。
    switches = plugins.reload(container.settings.feature_dir or REPO_ROOT)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        container.db.initialise()
        if switches.off or switches.unknown or switches.old_style:
            logging.getLogger("uvicorn.error").info("功能开关：%s", plugins.summary(switches))
        # 上次关应用时没跑完的流程记成中断，会话放回能接着练的状态。
        recover_interrupted(container.db.session_factory)
        # 上次关应用时还没出完的练习卷：标成停了一半，家长想出就接着出。
        sheet_book.recover(container.db.session_factory)
        # 知识库跟着数据文件走：新装的学科补上，数据文件改过的重新载入。
        if container.settings.autoload_kb:
            with container.db.session_factory() as db:
                subject_book.sync_at_start(db)
        # 漏掉的补上：过日子的每日计划收掉、今天的排好；前几周没写的周报和记忆巩固、
        # 过完的月还没写的月报，放后台做。
        with container.db.session_factory() as db:
            weekly.catch_up(db, container.get_engine)
            monthly.catch_up(db, container.get_engine)
        # 孩子直接关了网页、没点结束的练习：离开超过两个小时的，后台替他收尾（写小结、记观察）。
        # 开着应用的时候也每十分钟看一回。
        with container.db.session_factory() as db:
            left = idle_sessions(db)
        if left:
            engine = container.get_engine()
            engine.launch(engine.sweep_idle())
        watcher = asyncio.create_task(watch_idle(container))
        # 传了却没用上的图片顺手清掉。清不干净也不耽误开机。
        try:
            with container.db.session_factory() as db:
                sweep_orphan_uploads(db, Path(container.settings.data_dir))
        except OSError as error:
            logging.getLogger(__name__).warning("清理没用的上传件失败：%s", error)
        yield
        watcher.cancel()
        if container.engine is not None:
            await container.engine.close()
        if container.maker is not None:
            await container.maker.close()

    app = FastAPI(title="课外辅导 Agent", version=APP_VERSION, lifespan=lifespan)
    app.state.container = container
    app.state.switches = switches
    app.add_middleware(
        CORSMiddleware,
        allow_origins=container.settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def lan_guard(request: Request, call_next):
        """监听局域网时，非本机来的请求只放行手机传图的两个地址，其余一律拒绝。

        手机传图关着的时候那两个地址也不放：不然请求会穿过没挂的接口，落到页面那一条上，
        把应用的空页面发给局域网里的别的设备。
        """
        host = request.client.host if request.client else None
        phone_on = "mobile" not in switches.off
        if not mobile.is_local(host) and not (
            phone_on and mobile.allowed_from_remote(request.url.path)
        ):
            return JSONResponse(status_code=403, content={"detail": "只能在这台电脑上使用"})
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def on_bad_number(_request: Request, error: RequestValidationError) -> JSONResponse:
        """地址里的编号不是数字（比如 /api/papers/abc）：回一句人话，页面原样显示。

        别的校验错误（请求体里缺了东西、超了上限）照旧给出明细。
        """
        wrong = error.errors()
        if wrong and all(
            item.get("type") == "int_parsing" and item.get("loc", [""])[0] == "path"
            for item in wrong
        ):
            return JSONResponse(status_code=422, content={"detail": "地址里的编号不是数字"})
        return await request_validation_exception_handler(_request, error)

    @app.exception_handler(LLMError)
    async def on_llm_error(_request: Request, error: LLMError) -> JSONResponse:
        # 模型接口的问题一律 502/503：不是前端的错，重试可能有用。
        return JSONResponse(
            status_code=503 if error.retryable else 502,
            content={"detail": str(error), "retryable": error.retryable},
        )

    for router, feature in ROUTES:
        if not plugins.on(feature):
            continue  # 关着的功能：它那一整段接口不挂，界面上也就调不到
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
