# 作者: Niles Yang，商用必究
"""密钥只存在本机，按这个顺序找：环境变量、backend/.env、macOS 钥匙串。永远不进代码和数据目录。

backend/.env 几种写法都认：
    ZHIPU_CODING_API_KEY=xxxx          智谱编程套餐的密钥：只发给编程套餐的接口地址
    ZHIPU_API_KEY=xxxx                 智谱标准接口的密钥（GLM_API_KEY 也认）：
                                       只发给标准接口的地址
    DEEPSEEK_API_KEY=sk-xxxx           DeepSeek 的密钥：只发给 DeepSeek
    TUTOR_LLM_API_KEY=xxxx             不限哪一家：设置里填的是哪个地址就发给谁
    sk-xxxx                            直接贴一行：当是 DeepSeek 的（填的是自己搭的网关地址时，
                                       这一行也发给它）

三个接入口见 app/entries.py。密钥只发给它自己那个口的地址：DeepSeek 的密钥不会被发到智谱去，
编程套餐的密钥也不会被发到标准接口去。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from app import entries
from app.config import BACKEND_DIR

ENV_NAMES = (
    "ZHIPU_API_KEY",
    "GLM_API_KEY",
    "ZHIPU_CODING_API_KEY",
    "TUTOR_LLM_API_KEY",
    "DEEPSEEK_API_KEY",
)
ENV_FILE = BACKEND_DIR / ".env"
KEYCHAIN_SERVICE = "tutor-agent"
# 直接贴一行密钥的代称。
BARE = "(直接贴的一行)"
# 编程套餐那一把的名字。它和 ZHIPU_API_KEY 的主机名相同，靠接口地址里的路径分开。
CODING = entries.ENTRIES[1].key
# 哪个名字的密钥发给哪一家（接口地址的主机名）。TUTOR_LLM_API_KEY 和直接贴的那一行不限哪一家。
HOSTS = {
    "DEEPSEEK_API_KEY": "api.deepseek.com",
    "ZHIPU_API_KEY": entries.GLM_HOST,
    "GLM_API_KEY": entries.GLM_HOST,
    CODING: entries.GLM_HOST,
}
EVERYONE = "TUTOR_LLM_API_KEY"
KNOWN_HOSTS = set(HOSTS.values())

SOURCE_ENV = "环境变量"
SOURCE_ENV_FILE = "backend/.env 文件"
SOURCE_KEYCHAIN = "macOS 钥匙串"


def host_of(base_url: str) -> str:
    return entries.host_of(base_url)


def key_name_for_host(base_url: str) -> str:
    """根据接口地址挑保存到 .env 里的变量名。"""
    found = entries.match(base_url)
    if found is not None:
        return found.key
    host = host_of(base_url)
    if host == HOSTS["DEEPSEEK_API_KEY"]:
        return "DEEPSEEK_API_KEY"
    if host == HOSTS["ZHIPU_API_KEY"]:
        return CODING if entries.coding_plan(base_url) else "ZHIPU_API_KEY"
    return EVERYONE


def save_key_to_env(key: str, *, base_url: str = "", path: Path | None = None) -> str:
    """把密钥写进 backend/.env（按接入口分开变量名，不泄露进数据目录或前端）。"""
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
    if host == HOSTS["ZHIPU_API_KEY"]:
        # 智谱的两个口主机名相同、密钥互不通用：按路径分。
        coding = entries.coding_plan(base_url)
        if name == CODING:
            return coding
        if name in ("ZHIPU_API_KEY", "GLM_API_KEY"):
            return not coding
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


def environment_key_for(base_url: str) -> str | None:
    """环境变量里发给这个接口地址的密钥：几个名字里谁设了、又正是发给这个口的，就用谁。"""
    for name in ENV_NAMES:
        value = os.environ.get(name)
        if value and serves(name, base_url):
            return value
    return None


def key_from_env_file(path: Path | None = None, base_url: str = "") -> str | None:
    """backend/.env 里发给这个接口地址的密钥：先找写明是这个口的，再找不限哪一家的。"""
    path = path or ENV_FILE
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    entries_ = [
        line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")
    ]
    if not entries_:
        return None
    _harden(path)
    named: dict[str, str] = {}
    for entry in entries_:
        name, separator, value = entry.removeprefix("export ").partition("=")
        if separator and name.strip() in ENV_NAMES:
            named.setdefault(name.strip(), _unquote(value.strip()))
    if len(entries_) == 1 and "=" not in entries_[0]:
        named.setdefault(BARE, entries_[0])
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
    # 交给它的那一把不是发给这个口的（环境里同时有 DeepSeek 和智谱的密钥时会这样）：
    # 看看别的名字下有没有。
    other = environment_key_for(base_url)
    if other:
        return other, SOURCE_ENV
    from_file = key_from_env_file(env_file, base_url)
    if from_file:
        return from_file, SOURCE_ENV_FILE
    from_chain = from_keychain(base_url)
    if from_chain:
        return from_chain, SOURCE_KEYCHAIN
    return None, None


def keychain_available() -> bool:
    return shutil.which("security") is not None


def keychain_account(base_url: str) -> str:
    """钥匙串里这个口的密钥记在哪个名下。智谱编程套餐的口和标准口主机名相同，编程套餐那把名下多一段路径。"""
    host = host_of(base_url)
    if host == HOSTS["ZHIPU_API_KEY"] and entries.coding_plan(base_url):
        return f"{host}/api/coding"
    return host


def from_keychain(base_url: str) -> str | None:
    if not keychain_available():
        return None
    result = _security(
        "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", keychain_account(base_url), "-w"
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def set_key(base_url: str, key: str) -> None:
    if not keychain_available():
        raise RuntimeError("这台机器上没有 security 命令，无法写入钥匙串")
    result = _security(
        "add-generic-password",
        "-U",
        "-s",
        KEYCHAIN_SERVICE,
        "-a",
        keychain_account(base_url),
        "-w",
        key,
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
