from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.db import Database
from app.harness.guide import Desk
from app.harness.runtime import Runtime
from app.harness.sessions import Engine
from app.harness.store import DbDecisionLog
from app.harness.worksheets import Maker
from app.llm.base import LLMProvider
from app.llm.cache import CapabilityCache
from app.llm.registry import ResolvedLlm, build_provider, resolve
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

    @classmethod
    def create(cls, settings: Settings | None = None) -> Container:
        settings = settings or Settings()
        data_dir = settings.data_dir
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
            self.engine = Engine(
                Runtime(
                    provider=self.get_llm(),
                    db=self.db.session_factory,
                    log=DbDecisionLog(self.db.session_factory),
                    data_dir=Path(self.settings.data_dir),
                    judge_answers=self.judge_answers and self.resolve_llm().provider_name != "mock",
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
        return build_provider(
            self.resolve_llm(),
            recorder=DbCallRecorder(self.db.session_factory),
            timeout=self.settings.llm_timeout_seconds,
        )
