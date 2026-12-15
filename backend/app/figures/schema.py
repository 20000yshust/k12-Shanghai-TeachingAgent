# 作者: Niles Yang，商用必究
"""画图员交的画法：一张图由哪些点、哪些线和符号组成。

模型只写“怎么画”（点在哪、过哪一点向哪条直线作垂线、哪里放一个电阻），坐标全由程序算，
它不用自己算数。这里只定格式；算坐标在 build.py，画出来在 svg.py。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Number = float | int

KINDS = ("geometry", "graph", "circuit", "forces", "optics", "apparatus")


class Element(BaseModel):
    """图上的一样东西。what 说它是哪一种，其余只填这一种用得上的。"""

    what: Literal[
        "seg",
        "line",
        "ray",
        "arrow",
        "wire",
        "circle",
        "poly",
        "angle",
        "tick",
        "part",
        "text",
        "plot",
        "axes",
        "ground",
    ] = Field(
        default="seg",
        description=(
            "seg 线段；line 直线（两头都伸出去）；ray 射线；arrow 带箭头的线（向量、力、光线）；"
            "wire 电线、导管这类折线；circle 圆；poly 多边形；angle 角（画角弧，直角画小方块）；"
            "tick 等长记号；part 一个符号（电路元件、受力、光具、化学仪器）；text 一处标注；"
            "plot 函数图象；axes 坐标轴（graph 已经自带，要自己摆就在 pts 里写原点）；ground 地面"
        ),
    )
    pts: list[list[Number] | str] = Field(
        default_factory=list,
        description=(
            '用到的点，每个写点的名字（如 "A"）或者直接给坐标 [x, y]。'
            "seg、line、ray、arrow 是两个点；"
            "angle 是 [边上一点, 顶点, 边上另一点]；poly 至少三个点；ground 是线段两端；"
            "wire 是折线依次经过的点；circle 第一个是圆心，第二个是圆上一点；"
            "tick 每两个点是一条线段，几条线段画同样的记号；"
            "part 在电路里是元件的两端，在别的图里是它所在的位置（底边中点）"
        ),
    )
    name: str = Field(
        default="", description="part 画的符号叫什么（电路元件、光具、化学仪器的名字）"
    )
    label: str = Field(
        default="", description="标注的文字：长度、角度、力的名称、元素符号、元件名称"
    )
    r: Number | None = Field(default=None, description="圆的半径；不给就是圆心到第二个点的距离")
    n: int = Field(default=1, description="tick 画几道")
    dash: bool = Field(default=False, description="画成虚线：辅助线、法线、看不见的线都画虚线")
    step: int = Field(default=0, description="解答图里第几步加上的，从 1 起；题目图里就有的不填")
    why: str = Field(default="", description="这一步做了什么，一句话（给提示用）")
    at: int | None = Field(
        default=None,
        description=(
            "解答里的东西对应解答的第几步（解答里那一行的编号）；页面上那一步的文字后面摆这一步的图"
        ),
    )
    at: int | None = Field(
        default=None,
        description=(
            "解答里的东西对应解答的第几步（解答里那一行的编号）；页面上那一步的文字后面摆这一步的图"
        ),
    )
    side: str = Field(
        default="",
        description="标注放在点的哪一边：up、down、left、right，可以组合，如 left-up",
    )
    expr: str = Field(
        default="",
        description=(
            "plot 的函数式，自变量用 x：乘方写成 x^2，根号写 sqrt(x)，只能有四则运算、乘方和 "
            "sin cos tan sqrt abs ln log exp"
        ),
    )
    x0: Number | None = Field(default=None, description="plot 从 x0 画到 x1")
    x1: Number | None = Field(default=None)
    liquid: Number = Field(
        default=-1, description="仪器里液面在多高（0 到 1）；小于 0 就是没有液体"
    )
    w: Number = Field(default=1, description="符号多宽")
    fill: bool = Field(default=False, description="多边形里面铺一层淡颜色")


class Figure(BaseModel):
    """一张图的画法。draw 是题目图里就有的；aux 是解答的时候才加上的，分几步。"""

    kind: Literal["geometry", "graph", "circuit", "forces", "optics", "apparatus"] = Field(
        default="geometry",
        description=(
            "geometry 平面几何；graph 函数图象（带坐标轴）；circuit 电路图；forces 受力示意图；"
            "optics 光路图；apparatus 实验装置图、微观粒子示意图"
        ),
    )
    points: dict[str, list[Number] | dict[str, list]] = Field(
        default_factory=dict,
        description=(
            '几何图里的点。直接给坐标："A": [0, 4]；或者写做法："D": {"foot": ["A", "B", "C"]}。'
            "做法有：mid [A,B] 中点；foot [P,A,B] 过 P 向直线 AB 作垂线的垂足；"
            "cross [A,B,C,D] 直线 AB 和直线 CD 的交点；on [A,B,d] 直线 AB 上从 A 朝 B 走 d；"
            "turn [A,B,角,d] 从 A 出发，方向是 AB 转过这个角（逆时针为正），走 d："
            "先写角，后写距离；"
            "polar [O,r,角] 以 O 为心、离 O 距离 r，方向是从右起逆时针转过的角：先写距离，后写角，"
            '如 {"polar": ["O", 3, 45]} 是离 O 三格、在 45° 方向；'
            "mirror [P,A,B] P 关于直线 AB 的对称点；shift [P,dx,dy] 平移；"
            "rotate [P,O,角] P 绕 O 逆时针转；center [A,B,C] 外心；"
            "mix [A,B,t] 分点，t 在 0 到 1 之间"
        ),
    )
    draw: list[Element] = Field(default_factory=list, description="题目图里就有的")
    aux: list[Element] = Field(
        default_factory=list,
        description="解答的时候才加上的：辅助线、受力、光路、等效电路。每一样都写 step 和 why",
    )
    facts: list[str] = Field(
        default_factory=list,
        description=(
            "这张图里成立的、题目给了的数量关系，一样一条，写成：AB=5；AB=AC；∠BAC=90°；"
            "AD⊥BC；AB∥CD。程序会照你给的点算一遍，对不上的话这张图作废"
        ),
    )
