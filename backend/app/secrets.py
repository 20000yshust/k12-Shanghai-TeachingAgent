"""密钥只存在本机，按这个顺序找：环境变量、backend/.env、macOS 钥匙串。永远不进代码和数据目录。

backend/.env 几种写法都认：
    sk-xxxxxxxx                      直接贴一行密钥：当是 DeepSeek 的
    （设置里填的是自己搭的网关地址时，直接贴的那一行也发给它。）
    DEEPSEEK_API_KEY=sk-xxxxxxxx     写明是哪一家的。智谱的写 ZHIPU_API_KEY=…（GLM_API_KEY 也认）
    TUTOR_LLM_API_KEY=sk-xxxxxxxx    不限哪一家：设置里填的是哪个地址就发给谁

密钥只发给它自己那一家的接口地址：DeepSeek 的密钥不会被发到智谱去。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from app.config import BACKEND_DIR

ENV_NAMES = ("ZHIPU_API_KEY", "GLM_API_KEY", "TUTOR_LLM_API_KEY", "DEEPSEEK_API_KEY")
ENV_FILE = BACKEND_DIR / ".env"
KEYCHAIN_SERVICE = "tutor-agent"
# 直接贴一行密钥的代称。
BARE = "(直接贴的一行)"
# 哪个名字的密钥发给哪一家（接口地址的主机名）。TUTOR_LLM_API_KEY 和直接贴的那一行不限哪一家。
HOSTS = {
    "DEEPSEEK_API_KEY": "api.deepseek.com",
    "ZHIPU_API_KEY": "open.bigmodel.cn",
    "GLM_API_KEY": "open.bigmodel.cn",
}
EVERYONE = "TUTOR_LLM_API_KEY"
KNOWN_HOSTS = set(HOSTS.values())

SOURCE_ENV = "环境变量"
SOURCE_ENV_FILE = "backend/.env 文件"
SOURCE_KEYCHAIN = "macOS 钥匙串"


def host_of(base_url: str) -> str:
    # 去掉空白与协议头，按接口地址的主机名区分不同服务商的密钥。
    cleaned = base_url.strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned if "://" in cleaned else f"https://{cleaned}")
    return parsed.netloc.rsplit("@", 1)[-1] or cleaned.split("/", 1)[0]


def key_name_for_host(base_url: str) -> str:
    """根据接口地址挑选保存到 .env 里的变量名。"""
    host = host_of(base_url)
    if host == HOSTS["DEEPSEEK_API_KEY"]:
        return "DEEPSEEK_API_KEY"
    if host == HOSTS["ZHIPU_API_KEY"]:
        return "ZHIPU_API_KEY"
    return EVERYONE


def save_key_to_env(key: str, *, base_url: str = "", path: Path | None = None) -> str:
    """把密钥写进 backend/.env（按服务商分开变量名，不泄露进数据目录或前端）。"""
    cleaned = key.strip()
    if not cleaned:
        raise ValueError("密钥不能为空")
    target = path or ENV_FILE
    var_name = key_name_for_host(base_url)
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    out: list[str] = []
    replaced = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(f"{var_name}="):
            out.append(f"{var_name}={cleaned}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{var_name}={cleaned}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return var_name


def serves(name: str, base_url: str) -> bool:
    """这个名字的密钥能不能发给这个接口地址。自己搭的网关（不认识的主机名）不挑。"""
    host = host_of(base_url)
    if name in (EVERYONE, BARE):
        if host in KNOWN_HOSTS and host != HOSTS["DEEPSEEK_API_KEY"]:
            return name == EVERYONE
        return True
    return HOSTS.get(name) == host


def env_name_of(key: str) -> str:
    """一把来自环境变量的密钥是从哪个变量来的；认不出来就当是不限哪一家的那一种。"""
    for name in ENV_NAMES:
        if os.environ.get(name) == key:
            return name
    return EVERYONE


def key_from_env_file(path: Path | None = None, base_url: str = "") -> str | None:
    """backend/.env 里发给这个接口地址的密钥：先找写明是这一家的，再找不限哪一家的。"""
    path = path or ENV_FILE
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    entries = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not entries:
        return None
    _harden(path)
    named: dict[str, str] = {}
    for entry in entries:
        name, separator, value = entry.removeprefix("export ").partition("=")
        if separator and name.strip() in ENV_NAMES:
            named.setdefault(name.strip(), _unquote(value.strip()))
    if len(entries) == 1 and "=" not in entries[0]:
        named.setdefault(BARE, entries[0])
    host = host_of(base_url)
    if base_url and host in KNOWN_HOSTS and host != HOSTS["DEEPSEEK_API_KEY"]:
        # 别家的接口：DeepSeek 的密钥不发给它。
        named.pop("DEEPSEEK_API_KEY", None)
    for name in (*ENV_NAMES, BARE):
        if name in named and (not base_url or serves(name, base_url)):
            return named[name] or None
    return None


def resolve_key(
    environment_key: str | None, base_url: str, env_file: Path | None = None
) -> tuple[str | None, str | None]:
    """返回 (密钥, 来源)。"""
    if environment_key and serves(env_name_of(environment_key), base_url):
        return environment_key, SOURCE_ENV
    from_file = key_from_env_file(env_file, base_url)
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
