# 作者: Niles Yang，商用必究
"""画图这一路的公共件：图上的一笔、画好的图、画不下去时的报错。build.py 算，svg.py 画。"""

from __future__ import annotations

from dataclasses import dataclass, field

Pt = tuple[float, float]

LIGHT = "#eef2fb"  # 多边形、玻璃这些里面铺的淡颜色
WATER = "#dceaf8"  # 水、液体
AUX = "#b03a2e"  # 解答里加上的线用的颜色


class FigureError(ValueError):
    """照这个画法画不出来。话是给画图员看的，它照着改。"""


@dataclass
class Prim:
    """图上的一笔。pts 是题目自己的单位，r 是单位长度；dx、dy 是像素，往上为正。"""

    kind: str  # line 折线 | circle | dot | text | poly 铺颜色的多边形
    pts: list[Pt] = field(default_factory=list)
    text: str = ""
    dash: bool = False
    step: int = 0  # 大于 0：解答图里第几步加上的
    fill: str = ""
    r: float = 0.0
    arrow: str = ""  # end | middle
    italic: bool = False
    size: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    thick: bool = False
    wire: bool = False  # 电线：电路里找接头只认它们
    light: bool = False  # 画得细一点、颜色浅一点（刻度、剖面线这些）


@dataclass
class Built:
    prims: list[Prim]
    facts: list[str]  # 程序量出来的：AB=5、∠BAC=90°…给验题员核对
    steps: list[str]  # 解答图每一步做了什么
    shown: str  # 图里画了什么，给验题员看的清单
    ats: list[int | None] = field(default_factory=list)  # 每一步对应解答的第几步；没写的是 None
    unchecked: list[str] = field(default_factory=list)  # 画图员写的说法里核不了的（点不在图上）
    reworded: list[str] = field(default_factory=list)  # 角的说法顶点写错了、换个顶点读对的
