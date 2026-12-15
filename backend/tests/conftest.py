# 作者: Niles Yang，商用必究
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import dates, secrets
from app.config import Settings
from app.container import Container
from app.main import build_app


def make_settings(tmp_path, **overrides) -> Settings:
    """一套完全不碰真实环境的配置：临时数据目录，不读 .env。"""
    # 知识库由各个测试自己载入：启动时不自动载入数学的。
    values: dict = {"data_dir": tmp_path / "data", "llm_api_key": None, "autoload_kb": False}
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(autouse=True)
def no_real_secrets(monkeypatch, tmp_path):
    """测试绝不读真实的 backend/.env 和钥匙串，否则会拿着真密钥去调接口。"""
    for name in secrets.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    # 默认的 .env 路径指到一个不存在的文件；显式传路径的测试仍然读真实文件内容。
    monkeypatch.setattr(secrets, "ENV_FILE", tmp_path / "no-such.env")
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: None)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def container(settings) -> Container:
    container = Container.create(settings)
    container.db.initialise()
    return container


@pytest.fixture
def saturday(monkeypatch):
    """把时钟拨到本周周六上午十点。时间照常往前走，写进数据库的时间戳也一起拨。

    排计划的用例认“今天周几”。周日的“明天”在下一周，这一周的计划里没有它；周一到周五
    剩的日子多，重新排出来的周计划会多排一项。固定拨到周六，哪一天跑都是同一个局面。
    这个夹具要写在 container 前面：建档时记下的日期也得是拨过的。
    """
    real = dates._system_clock
    now = real()
    moved = (
        (now - timedelta(days=now.astimezone().weekday() - 5))
        .astimezone()
        .replace(hour=10, minute=0, second=0, microsecond=0)
    )
    offset = now - moved
    monkeypatch.setattr(dates, "_clock", lambda: real() - offset)


@pytest.fixture
def client(settings):
    with TestClient(build_app(settings)) as test_client:
        yield test_client
