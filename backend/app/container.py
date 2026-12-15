# 作者: Niles Yang，商用必究
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from fastapi import Request
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Database
from app.exams import loader as exams
from app.harness.guide import Desk
from app.harness.invoke import Runtime
from app.harness.sessions import Engine
from app.harness.store import DbDecisionLog
from app.harness.worksheets import Maker
from app.llm.base import LLMProvider
from app.llm.registry import CapabilityCache, ResolvedLlm, build_provider, resolve
from app.llm.usage import DbCallRecorder
from app.settings_store import LlmUserSettings, SettingsStore

DATABASE_FILE = "tutor.db"
SETTINGS_FILE = "settings.json"
CAPABILITIES_FILE = "capabilities.json"


@dataclass
class Container:
    """一个应用实例用到的全部长期对象。测试里可以为每个用例新建一个，互不影响。"""

    settings: Settings
    db: Database
    store: SettingsStore
    capabilities: CapabilityCache
    llm: LLMProvider | None = None
    engine: Engine | None = None
    desk: Desk | None = None  # 问怎么用
    maker: Maker | None = None  # 给家长出的练习卷出题
    # 测试里改成 True：动作原地跑完再回话。平时动作放到后台跑，界面马上拿到当前状态。
    inline_actions: bool = False
    # 出题员和验题员的答案写法不同时，请不请核对员判（见 harness.pipelines._second_opinion）。
    # 测试里关着：剧本里没有核对员的话。用的是模拟模型（没接模型）时也不请。
    judge_answers: bool = True
    # 孩子正等着的那道题，第一稿同时出几份（见 harness.invoke.Runtime.draft_lanes）。
    # 用的是模拟模型时只能是 1：它的回话是按剧本对号的，多出几份对不上。
    draft_lanes: int = 1

    @classmethod
    def create(cls, settings: Settings | None = None) -> Container:
        settings = settings or Settings()
        data_dir = settings.data_dir
        # 家长后来收进来的真题卷放在数据目录的 exams 里。
        exams.configure(Path(data_dir))
        defaults = LlmUserSettings(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            embedding_model=settings.llm_embedding_model,
        )
        return cls(
            settings=settings,
            db=Database.sqlite(Path(data_dir) / DATABASE_FILE),
            store=SettingsStore(Path(data_dir) / SETTINGS_FILE, defaults),
            capabilities=CapabilityCache(Path(data_dir) / CAPABILITIES_FILE),
            draft_lanes=settings.draft_lanes,
        )

    def resolve_llm(self) -> ResolvedLlm:
        return resolve(self.settings, self.store)

    def get_llm(self) -> LLMProvider:
        if self.llm is None:
            self.llm = self._build_llm()
        return self.llm

    def rebuild_llm(self) -> LLMProvider:
        """设置变了、或者刚存好密钥之后调用。"""
        self.llm = self._build_llm()
        self.engine = None  # 引擎里握着旧的模型接口，跟着重建
        self.desk = None  # 向导也是
        return self.llm

    def get_engine(self) -> Engine:
        """练习引擎。整个进程只有一个：它管着每个会话一次只做一件事。"""
        if self.engine is None:
            real = self.resolve_llm().provider_name != "mock"
            self.engine = Engine(
                Runtime(
                    provider=self.get_llm(),
                    db=self.db.session_factory,
                    log=DbDecisionLog(self.db.session_factory),
                    data_dir=Path(self.settings.data_dir),
                    judge_answers=self.judge_answers and real,
                    draft_lanes=self.draft_lanes if real else 1,
                ),
                stock_next=self.settings.stock_next,
            )
        return self.engine

    def get_desk(self) -> Desk:
        """问怎么用的引擎。整个进程只有一个：它记着每段对话刚才问了什么，追问才接得上。"""
        if self.desk is None:
            # 用的是模拟模型时向导不出场：只给使用指导里相关的段落，不白花调用。
            mock = self.resolve_llm().provider_name == "mock"
            self.desk = Desk(provider=None if mock else self.get_llm())
        return self.desk

    def get_maker(self) -> Maker:
        """给练习卷出题的。整个进程只有一个：记着哪几张卷子正在出。"""
        if self.maker is None:
            self.maker = Maker()
        return self.maker

    def _build_llm(self) -> LLMProvider:
        resolved = self.resolve_llm()
        return build_provider(
            resolved,
            recorder=DbCallRecorder(self.db.session_factory),
            timeout=self.settings.llm_timeout_seconds,
            concurrency=self.settings.concurrency_for(resolved.base_url, resolved.model),
        )


# ---------- 接口里取容器和数据库会话 ----------


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_db(request: Request) -> Iterator[Session]:
    with get_container(request).db.session() as session:
        yield session
