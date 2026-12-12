from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import secrets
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
def client(settings):
    with TestClient(build_app(settings)) as test_client:
        yield test_client
