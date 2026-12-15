# 作者: Niles Yang，商用必究
"""题目文字里指图的那一行。

图是应用照画法画的，存不进题目文字：画法另存一栏，题干、解答的最后一步后面各加一行取图的记号。
页面上照记号把图显示出来；发给模型之前把记号去掉，它看不懂，也用不上。
"""

from __future__ import annotations

import re

# 记号指向哪张图：question 题目图；solution 完整的解答图；solution-3 解答图画到第 3 步。
# 图存在题库那道题上（练习、练习卷）或者题目卡上（解题辅导，学生自己带来的题）：两种地址都认。
_NAMED = r"/api/(?:questions|items)/(\d+)/figures/((?:question|solution(?:-\d+)?))\.svg"
MARKER = re.compile(rf"!\[[^\]]*\]\({_NAMED}\)")
# 记号自己占一行的时候，连同前面的换行、两头的空白一起认。
_LINE = re.compile(rf"\n?[ \t]*{MARKER.pattern}[ \t]*(?=\n|$)")


def marker(question_id: int, name: str) -> str:
    return f"![](/api/questions/{question_id}/figures/{name}.svg)"


def item_marker(item_id: int, name: str) -> str:
    """解题辅导的题：图存在题目卡上。记号不存进题目文字，发到页面上的时候现加
    （解答的最后一步后面，见 sessions._with_item_figures）。题目图不进文字，页面照 item.figure
    把它摆到对话框里。
    """
    return f"![](/api/items/{item_id}/figures/{name}.svg)"


def strip(text: str) -> str:
    """去掉题目文字里的指图记号。记号自己占一行的，那一行整个去掉。"""
    return _LINE.sub("", text)
