# 作者: Niles Yang，商用必究
"""各家接口的脾气：和 OpenAI 的标准有哪些不一样。

照接口地址的主机名和模型名认出来，不靠人填。

这里写的都是各家公开文档里查到的（2026 年 12 月，智谱开放平台 docs.bigmodel.cn 的
“对话补全”接口参考、GLM-5.4 模型页和“深度思考”说明）。换了模型、文档改了，改这里一处。
"""

from __future__ import annotations

from dataclasses import dataclass

from app import entries

# 同时最多发这么多路：接口那头的并发上限各家不同，应用里自己先限住。
DEFAULT_CONCURRENCY = 24
# 智谱的接口没查到公开的并发数（按账号等级定），先按低的来：
# 挤到限流比慢更糟（见 invoke 里等限流的那一段）。
GLM_CONCURRENCY = 5


@dataclass(frozen=True)
class Dialect:
    """一家接口（或一个模型）和 OpenAI 的标准有哪些不一样。"""

    # 思考关不掉的模型（智谱 GLM-5.4、GLM-5.3 一族）：要“不要思考”的调用只能降到最低一档。
    thinking_always_on: bool = False
    # 应用里的思考强度（low、medium、high）怎么发给这家接口；None 是原样发。
    # 写成表的时候，表里没有的档不发，接口按自己的默认。
    efforts: dict[str, str] | None = None
    # 调用方没说思考强度时发哪一档；None 是不发。
    default_effort: str | None = None
    # 依次试的 JSON 模式：schema（按 JSON Schema 要）、object（普通的 JSON 模式）、
    # None（只靠提示词约束）。
    json_modes: tuple[str | None, ...] = ("schema", "object", None)
    # 调用方给的输出上限比它小时抬到它：思考也算输出，给少了正文会被挤空。0 是不抬。
    max_tokens_floor: int = 0
    # 调用方没给上限时传多少；None 是不传，由接口定。
    max_tokens_default: int | None = None
    # 同时最多发几路（环境变量里没写明时用它）。
    concurrency: int = DEFAULT_CONCURRENCY
    # 给家长看的说明：这个口和别处有什么不一样，探测时摆在能力那一栏。
    notes: tuple[str, ...] = ()
    # 平时的调用（出题、批改、解题）也用流式收：这些模型的思考关不掉、想得久，
    # 一口气等整段回答会在超时上被掐掉（见 OpenAICompatProvider._answer）。
    stream: bool = False


_PLAIN = Dialect()

# GLM-5.4、GLM-5.3 一族只认这三档，写别的会报错；默认是 max，最慢最贵，所以每一档都明说。
# 应用里的 medium 发成 high：只有三档，往低了发怕出题、批改变粗，这个取舍是我定的，可以改。
_ALWAYS_ON_EFFORTS = {
    "none": "low",
    "minimal": "low",
    "low": "low",
    "medium": "high",
    "high": "high",
    "xhigh": "max",
    "max": "max",
}
_GLM_JSON = ("object", None)
# 智谱的接口（对话补全）只认普通的 JSON 模式，没有按 JSON Schema 要的那一种。
_NO_SCHEMA = "不支持按 JSON Schema 输出：按普通的 JSON 模式要，格式靠提示词约束。"
# 输出上限：思考也算输出，给小了难题想到一半就被截成空的。glm-5.4、5.3 一族和 5.2，接口的最大值是
# 131072（128K，接口自己默认 65536），就给到这儿——用户定的。
_GLM_MAX_TOKENS = 131072
# 更早的模型上限参差（4.5 一族 98304，再往前的更小），照旧给 32768。
_GLM_OLD_MAX_TOKENS = 32768

_ALWAYS_ON = Dialect(
    thinking_always_on=True,
    efforts=_ALWAYS_ON_EFFORTS,
    default_effort="high",
    json_modes=_GLM_JSON,
    max_tokens_floor=1024,
    max_tokens_default=_GLM_MAX_TOKENS,
    concurrency=GLM_CONCURRENCY,
    stream=True,
    notes=(
        "这个模型的思考关不掉：原来“不要思考”的调用按最低一档想，小调用的输出上限抬到 1024。",
        _NO_SCHEMA,
    ),
)
# GLM-5.2：思考能关，七档强度都认。
_GLM_5_2 = Dialect(
    json_modes=_GLM_JSON,
    max_tokens_default=_GLM_MAX_TOKENS,
    concurrency=GLM_CONCURRENCY,
    stream=True,
    notes=(_NO_SCHEMA,),
)
# 智谱更早的模型：思考能关，没有思考强度这个参数。
_GLM_OLDER = Dialect(
    efforts={},
    json_modes=_GLM_JSON,
    max_tokens_default=_GLM_OLD_MAX_TOKENS,
    concurrency=GLM_CONCURRENCY,
    stream=True,
    notes=(_NO_SCHEMA,),
)


def dialect_for(base_url: str, model: str) -> Dialect:
    """按接口地址的主机名和模型名认出这家接口的脾气。认不出的按 OpenAI 的标准来。"""
    if not entries.is_glm(base_url):
        return _PLAIN
    name = model.strip().lower()
    if name.startswith(("glm-5.4", "glm-5.3")):
        return _ALWAYS_ON
    if name.startswith("glm-5.2"):
        return _GLM_5_2
    return _GLM_OLDER
