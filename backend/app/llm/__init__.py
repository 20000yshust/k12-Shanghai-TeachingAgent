# 作者: Niles Yang，商用必究
"""模型接口层。

- base：所有接口的统一形态
- openai_compat：OpenAI 兼容协议的实现
- mock：没有密钥时顶替的模拟实现
- probe：实测接口能力
- usage：记录每次调用的用量
"""

from app.llm.base import LLMError, LLMProvider, StructuredOutputError, extract_json
from app.llm.types import Capabilities, ChatResult, JsonFormat, Message, Usage

__all__ = [
    "Capabilities",
    "ChatResult",
    "JsonFormat",
    "LLMError",
    "LLMProvider",
    "Message",
    "StructuredOutputError",
    "Usage",
    "extract_json",
]
