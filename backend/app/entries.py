# 作者: Niles Yang，商用必究
"""三个接入口：接口地址、模型名、密钥写在 .env 里叫什么。

界面上“模型接入”照它列，后端的默认值也从它来。

一处定义，前后端共用：界面不自己抄一份地址和模型名，免得两边对不上。
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    base_url: str
    model: str
    # 这个口的密钥在 backend/.env 里的变量名（界面上“保存密钥”也写这个名字）。
    key: str
    # 一句话说明，界面上给家长看的。
    note: str


GLM = "glm"
GLM_CODING = "glm-coding"
DEEPSEEK = "deepseek"
GLM_HOST = "open.bigmodel.cn"
CODING_MARK = "/api/coding/"

ENTRIES: tuple[Entry, ...] = (
    Entry(
        GLM,
        "智谱 GLM",
        "https://open.bigmodel.cn/api/paas/v4",
        "glm-5.3-flash",
        "ZHIPU_API_KEY",
        "智谱开放平台的标准接口，按量付费：glm-5.3-flash 输入 0.8 元、输出 2.8 元每百万 token，"
        "没有空闲时段的折扣。",
    ),
    Entry(
        GLM_CODING,
        "智谱 GLM 编程套餐",
        "https://open.bigmodel.cn/api/coding/paas/v4",
        "glm-5.3-flash",
        "ZHIPU_CODING_API_KEY",
        "编程套餐（Coding Plan）的密钥走这个口。套餐只许在指定的编程工具里用，"
        "这一档留着做测试，不给孩子平时用。",
    ),
    Entry(
        DEEPSEEK,
        "DeepSeek",
        "https://api.deepseek.com",
        "deepseek-flash",
        "DEEPSEEK_API_KEY",
        "按量付费，晚上和周末是空闲价，比智谱 GLM 便宜得多。",
    ),
)
DEFAULT = ENTRIES[0]


def host_of(base_url: str) -> str:
    # 去掉空白与协议头，按接口地址的主机名区分不同服务商的密钥。主机名不分大小写。
    cleaned = base_url.strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned if "://" in cleaned else f"https://{cleaned}")
    return (parsed.netloc.rsplit("@", 1)[-1] or cleaned.split("/", 1)[0]).lower()


def is_glm(base_url: str) -> bool:
    return host_of(base_url) == GLM_HOST


def coding_plan(base_url: str) -> bool:
    """是不是智谱编程套餐的接口。

    它和标准接口的主机名相同、密钥互不通用，靠路径里的 /api/coding/ 分辨。
    """
    if not is_glm(base_url):
        return False
    cleaned = base_url.strip()
    parsed = urlparse(cleaned if "://" in cleaned else f"https://{cleaned}")
    return CODING_MARK in f"{parsed.path}/"


def match(base_url: str) -> Entry | None:
    """这个地址是不是三个口里的一个（大小写、末尾的斜杠不计较）。

    不是就返回 None：自己搭的网关之类。
    """
    cleaned = base_url.strip().rstrip("/").lower()
    if not cleaned:
        return None
    for entry in ENTRIES:
        if entry.base_url.lower() == cleaned:
            return entry
    return None
