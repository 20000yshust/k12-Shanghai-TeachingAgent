"""密钥只存在本机，按这个顺序找：环境变量、backend/.env、macOS 钥匙串。永远不进代码和数据目录。

backend/.env 两种写法都认：
    sk-xxxxxxxx                      直接贴一行密钥
    DEEPSEEK_API_KEY=sk-xxxxxxxx     或者写成"名字=密钥"，名字也认 TUTOR_LLM_API_KEY
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from app.config import BACKEND_DIR

ENV_NAMES = ("TUTOR_LLM_API_KEY", "DEEPSEEK_API_KEY")
ENV_FILE = BACKEND_DIR / ".env"
KEYCHAIN_SERVICE = "tutor-agent"

SOURCE_ENV = "环境变量"
SOURCE_ENV_FILE = "backend/.env 文件"
SOURCE_KEYCHAIN = "macOS 钥匙串"


def host_of(base_url: str) -> str:
    # 去掉协议头，按接口地址的主机名区分不同服务商的密钥。
    rest = base_url.split("://", 1)[-1]
    return rest.split("/", 1)[0] or base_url


def key_from_environment() -> str | None:
    for name in ENV_NAMES:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def key_from_env_file(path: Path | None = None) -> str | None:
    path = path or ENV_FILE
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    entries = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not entries:
        return None
    _harden(path)
    if len(entries) == 1 and "=" not in entries[0]:
        return entries[0]
    for entry in entries:
        name, separator, value = entry.removeprefix("export ").partition("=")
        if separator and name.strip() in ENV_NAMES:
            return _unquote(value.strip()) or None
    return None


def resolve_key(
    environment_key: str | None, base_url: str, env_file: Path | None = None
) -> tuple[str | None, str | None]:
    """返回 (密钥, 来源)。"""
    if environment_key:
        return environment_key, SOURCE_ENV
    from_file = key_from_env_file(env_file)
    if from_file:
        return from_file, SOURCE_ENV_FILE
    from_chain = from_keychain(base_url)
    if from_chain:
        return from_chain, SOURCE_KEYCHAIN
    return None, None


def keychain_available() -> bool:
    return shutil.which("security") is not None


def from_keychain(base_url: str) -> str | None:
    if not keychain_available():
        return None
    result = _security(
        "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", host_of(base_url), "-w"
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def set_key(base_url: str, key: str) -> None:
    if not keychain_available():
        raise RuntimeError("这台机器上没有 security 命令，无法写入钥匙串")
    result = _security(
        "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", host_of(base_url), "-w", key
    )
    if result.returncode != 0:
        raise RuntimeError(f"写入钥匙串失败：{result.stderr.strip()}")


def delete_key(base_url: str) -> bool:
    if not keychain_available():
        return False
    result = _security("delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", host_of(base_url))
    return result.returncode == 0


def redact(text: str, key: str | None) -> str:
    """输出任何可能带到密钥的文字之前先过一遍。"""
    return text.replace(key, "***") if key else text


def _security(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["security", *args], capture_output=True, text=True, check=False)


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _harden(path: Path) -> None:
    # 密钥文件只该由本人读。
    try:
        path.chmod(0o600)
    except OSError:
        pass
