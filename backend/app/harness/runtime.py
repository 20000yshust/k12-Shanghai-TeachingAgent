"""引擎跑起来要用的东西。测试里换成剧本模型、内存日志和不等待的 sleep。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.harness.invoke import DecisionLog, Sleep
from app.llm.base import LLMProvider


@dataclass(frozen=True)
class Runtime:
    """模型接口、数据库、决策日志、数据目录。整个引擎只通过这里拿外部东西。"""

    provider: LLMProvider
    db: sessionmaker[Session]
    log: DecisionLog
    data_dir: Path
    sleep: Sleep = asyncio.sleep
    # 出题员和验题员的答案比不出一致时，要不要请核对员再看一遍。平时开着。
    judge_answers: bool = True
