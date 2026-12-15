# 作者: Niles Yang，商用必究
"""符号库：电路元件、受力、光具、化学仪器，和几处要算的几何（垂足、交点、角弧、等长记号）。

坐标都是题目自己的单位；只有等长记号、角弧、剖面线这些的长短按图的大小（span）定。
"""

from __future__ import annotations

import math

from .prims import LIGHT, WATER, FigureError, Prim, Pt

ALIAS = {
    "电源": "battery",
    "电池": "battery",
    "电阻": "resistor",
    "定值电阻": "resistor",
    "滑动变阻器": "rheostat",
    "开关": "switch",
    "灯": "lamp",
    "灯泡": "lamp",
    "小灯泡": "lamp",
    "电流表": "ammeter",
    "电压表": "voltmeter",
    "电动机": "motor",
}
CIRCUIT = ("battery", "resistor", "rheostat", "switch", "lamp", "ammeter", "voltmeter", "motor")
OPTICS = ("mirror", "lens", "ray", "normal", "block", "focus", "source", "screen")
FORCES = ("body", "force", "ramp", "pulley")
GEAR = (
    "test_tube",
    "flask",
    "flask_round",
    "beaker",
    "lamp",
    "jar",
    "cylinder",
    "trough",
    "funnel",
    "stand",
    "stopper",
    "tube",
    "atom",
    "arrow",
)
# 微观示意图里原子的颜色，按元素符号。
ATOMS = {
    "H": "#f6f6f6",
    "O": "#e74c3c",
    "C": "#343434",
    "N": "#2f7fe0",
    "S": "#e6b800",
    "Cl": "#2bb673",
    "Na": "#a05ac8",
    "K": "#8e9aa6",
    "Ca": "#9aa7b0",
    "Mg": "#22b8a6",
    "Al": "#c4ccd3",
    "Zn": "#4a6076",
    "Fe": "#e07b39",
    "Cu": "#c9652a",
    "Ba": "#7fa650",
    "Mn": "#b04a7a",
}


def _sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


def _unit(v: Pt) -> Pt:
    length = math.hypot(*v)
    if length < 1e-12:
        raise FigureError("有两个点是同一个点，定不出方向")
    return (v[0] / length, v[1] / length)


def _shift(p: Pt, d: Pt, t: float) -> Pt:
    return (p[0] + d[0] * t, p[1] + d[1] * t)


def _line(a: Pt, b: Pt, **more) -> Prim:
    return Prim("line", [a, b], **more)


# ---------- 要算的几何 ----------


def foot(p: Pt, a: Pt, b: Pt) -> Pt:
    d = _sub(b, a)
    if math.hypot(*d) < 1e-12:
        raise FigureError("作垂线的那条直线，两个点是同一个点")
    t = ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / (d[0] ** 2 + d[1] ** 2)
    return (a[0] + t * d[0], a[1] + t * d[1])


def cross(a: Pt, b: Pt, c: Pt, d: Pt) -> Pt:
    r, s = _sub(b, a), _sub(d, c)
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-9 * max(1.0, math.hypot(*r) * math.hypot(*s)):
        raise FigureError("要找交点的两条直线是平行的，没有交点")
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    return (a[0] + t * r[0], a[1] + t * r[1])


def circumcenter(a: Pt, b: Pt, c: Pt) -> Pt:
    den = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(den) < 1e-9:
        raise FigureError("三个点在一条直线上，画不出外接圆")
    a2, b2, c2 = a[0] ** 2 + a[1] ** 2, b[0] ** 2 + b[1] ** 2, c[0] ** 2 + c[1] ** 2
    return (
        (a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / den,
        (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / den,
    )


def angle_degree(a: Pt, vertex: Pt, c: Pt) -> float:
    first = math.degrees(math.atan2(a[1] - vertex[1], a[0] - vertex[0]))
    second = math.degrees(math.atan2(c[1] - vertex[1], c[0] - vertex[0]))
    gap = abs(second - first) % 360
    return min(gap, 360 - gap)


def _arc(center: Pt, radius: float, start: float, sweep: float, count: int = 22) -> list[Pt]:
    return [
        (
            center[0] + radius * math.cos(math.radians(start + sweep * at / count)),
            center[1] + radius * math.sin(math.radians(start + sweep * at / count)),
        )
        for at in range(count + 1)
    ]


def _ring(center: Pt, radius: float, count: int = 56) -> list[Pt]:
    return _arc(center, radius, 0, 360, count)[:-1]


def angle(a: Pt, vertex: Pt, c: Pt, span: float) -> list[Prim]:
    """角的记号：直角画小方块，别的画一道弧。"""
    one, two = _unit(_sub(a, vertex)), _unit(_sub(c, vertex))
    degree = angle_degree(a, vertex, c)
    if abs(degree - 90) < 0.6:
        side = 0.065 * span
        corner = (vertex[0] + (one[0] + two[0]) * side, vertex[1] + (one[1] + two[1]) * side)
        return [Prim("line", [_shift(vertex, one, side), corner, _shift(vertex, two, side)])]
    start = math.degrees(math.atan2(one[1], one[0]))
    other = math.degrees(math.atan2(two[1], two[0]))
    sweep = (other - start) % 360
    if sweep > 180:
        start, sweep = other, 360 - sweep
    return [Prim("line", _arc(vertex, 0.085 * span, start, sweep))]


def tick(a: Pt, b: Pt, count: int, span: float) -> list[Prim]:
    """线段中点的等长记号：一道、两道、三道。"""
    u = _unit(_sub(b, a))
    n = (-u[1], u[0])
    half = 0.022 * span
    gap = 0.03 * span
    middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    return [
        _line(
            _shift(_shift(middle, u, (at - (count - 1) / 2) * gap), n, -half),
            _shift(_shift(middle, u, (at - (count - 1) / 2) * gap), n, half),
        )
        for at in range(max(1, count))
    ]


def hatch(a: Pt, b: Pt, span: float) -> list[Prim]:
    """地面下面的斜线。"""
    u = _unit(_sub(b, a))
    length = math.dist(a, b)
    step = 0.055 * span
    return [
        _line(
            _shift(a, u, at * step),
            _shift(_shift(a, u, at * step), (-0.6, -1.0), 0.04 * span),
            light=True,
        )
        for at in range(int(length / step) + 1)
    ]


def axes(
    origin: Pt, span: float, box: tuple[float, float, float, float] | None = None
) -> list[Prim]:
    """坐标轴，箭头在各自主方向的那头。原点离图太远的时候，轴画在图的左下角，不标 O。"""
    x0, x1, y0, y1 = box or (origin[0] - span, origin[0] + span, origin[1] - span, origin[1] + span)
    wide, high = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
    pad = 0.07
    x0, x1, y0, y1 = x0 - wide * pad, x1 + wide * pad, y0 - high * pad, y1 + high * pad
    true = x0 <= origin[0] <= x1 and y0 <= origin[1] <= y1
    spot = origin if true else (x0 + wide * 0.04, y0 + high * 0.04)
    prims = [
        Prim("line", [(x0, spot[1]), (x1, spot[1])], arrow="end"),
        Prim("line", [(spot[0], y0), (spot[0], y1)], arrow="end"),
        Prim("text", [(x1, spot[1])], text="x", italic=True, dx=-10, dy=13),
        Prim("text", [(spot[0], y1)], text="y", italic=True, dx=12, dy=-10),
    ]
    if true:
        prims.append(Prim("text", [spot], text="O", italic=True, dx=-10, dy=-11))
    return prims


def _on(tip: Pt, a: Pt, b: Pt) -> bool:
    """tip 是不是落在线段 ab 的中间（两头不算）。"""
    u, v = _sub(b, a), _sub(tip, a)
    length = math.hypot(*u)
    if length < 1e-9:
        return False
    along = (v[0] * u[0] + v[1] * u[1]) / length
    return 1e-6 < along < length - 1e-6 and abs(u[0] * v[1] - u[1] * v[0]) / length < 1e-6


def junctions(prims: list[Prim]) -> list[Prim]:
    """电路里线接上的地方画一个点：三根以上碰在一处，或者一根线的头落在另一根线上。

    十字交叉过去的（一头都不落在这）算不接，不画点。
    """
    wires = [(prim.pts, prim.step) for prim in prims if prim.kind == "line" and prim.wire]
    ends: dict[tuple[float, float], int] = {}
    for pts, step in wires:
        for tip in (pts[0], pts[-1]):
            key = (round(tip[0], 6), round(tip[1], 6))
            ends[key] = min(step, ends.get(key, step))
    dots: list[Prim] = []
    for spot, step in ends.items():
        tip = (spot[0], spot[1])
        met = sum(1 for pts, _ in wires for end in (pts[0], pts[-1]) if math.dist(end, tip) < 1e-6)
        lands = any(_on(tip, a, b) for pts, _ in wires for a, b in zip(pts, pts[1:], strict=False))
        if met >= 3 or lands:
            dots.append(Prim("dot", [tip], r=3.1, step=step))
    return dots


# ---------- 电路 ----------


def _circuit(name: str, a: Pt, b: Pt, step: int) -> list[Prim]:
    length = math.dist(a, b)
    if length < 1e-9:
        raise FigureError("电路元件的两端不能是同一个点")
    u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    n = (-u[1], u[0])

    def p(t: float, s: float = 0.0) -> Pt:
        return (a[0] + (u[0] * t + n[0] * s) * length, a[1] + (u[1] * t + n[1] * s) * length)

    def bar(t0: float, t1: float, s0: float = 0.0, s1: float = 0.0, **more) -> Prim:
        return _line(p(t0, s0), p(t1, s1), step=step, **more)

    def leads(t0: float, t1: float) -> list[Prim]:
        return [bar(0, t0, wire=True), bar(t1, 1, wire=True)]

    if name == "battery":
        # 长的是正极，短而粗的是负极。
        return [
            bar(0, 0.42),
            bar(0.58, 1),
            bar(0.42, 0.42, -0.17, 0.17),
            bar(0.58, 0.58, -0.06, 0.06, thick=True),
            Prim("text", [p(0.42, 0.25)], text="+", step=step, size=0.85),
        ]
    if name == "resistor":
        return leads(0.28, 0.72) + [
            Prim("poly", [p(0.28, -0.1), p(0.72, -0.1), p(0.72, 0.1), p(0.28, 0.1)], step=step)
        ]
    if name == "rheostat":
        return leads(0.26, 0.74) + [
            Prim("poly", [p(0.26, -0.1), p(0.74, -0.1), p(0.74, 0.1), p(0.26, 0.1)], step=step),
            bar(0.44, 0.62, 0.34, 0.13, arrow="end"),
        ]
    if name == "switch":
        return [
            bar(0, 0.3, wire=True),
            bar(0.7, 1, wire=True),
            bar(0.3, 0.68, 0.0, 0.2),
            Prim("dot", [p(0.3)], r=2.6, step=step),
            Prim("dot", [p(0.7)], r=2.6, step=step),
        ]
    if name == "lamp":
        center = p(0.5)
        radius = 0.15 * length
        return leads(0.35, 0.65) + [
            Prim("circle", [center], r=radius, step=step),
            Prim(
                "line",
                [
                    (center[0] - radius * 0.7, center[1] - radius * 0.7),
                    (center[0] + radius * 0.7, center[1] + radius * 0.7),
                ],
                step=step,
            ),
            Prim(
                "line",
                [
                    (center[0] - radius * 0.7, center[1] + radius * 0.7),
                    (center[0] + radius * 0.7, center[1] - radius * 0.7),
                ],
                step=step,
            ),
        ]
    if name in ("ammeter", "voltmeter", "motor"):
        return leads(0.34, 0.66) + [
            Prim("circle", [p(0.5)], r=0.16 * length, step=step),
            Prim(
                "text",
                [p(0.5)],
                text={"ammeter": "A", "voltmeter": "V", "motor": "M"}[name],
                step=step,
            ),
        ]
    raise FigureError(f"电路图里没有“{name}”这种元件")


# ---------- 受力、光路 ----------


def _optics(name: str, element, a: Pt, b: Pt, step: int) -> list[Prim]:
    if name == "mirror":
        # 镜面后面画剖面线。从 a 走到 b，右手一边是后面；要反过来写 side: left。
        u = _unit(_sub(b, a))
        n = (u[1], -u[0]) if element.side != "left" else (-u[1], u[0])
        length = math.dist(a, b)
        step_by = 0.055 * length
        return [_line(a, b, step=step, thick=True)] + [
            _line(
                _shift(a, u, at * step_by),
                _shift(_shift(a, u, at * step_by), n, 0.035 * length),
                step=step,
                light=True,
            )
            for at in range(int(length / step_by) + 1)
        ]
    if name == "lens":
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        convex = element.side != "concave"
        return [
            _line(*((middle, a) if convex else (a, middle)), step=step, arrow="end"),
            _line(*((middle, b) if convex else (b, middle)), step=step, arrow="end"),
        ]
    if name == "ray":
        return [_line(a, b, step=step, arrow="middle")]
    if name == "normal":
        return [_line(a, b, step=step, dash=True)]
    if name == "block":
        corners = [tuple(map(float, point)) for point in element.pts if not isinstance(point, str)]
        if len(corners) < 3:
            raise FigureError("block（玻璃砖这些）至少要三个顶点")
        return [Prim("poly", corners, fill=LIGHT, step=step)]
    if name in ("focus", "source"):
        return [Prim("dot", [a], r=2.6, step=step)] + (
            [Prim("text", [a], text=element.label, step=step, dx=12, dy=10, italic=True)]
            if element.label
            else []
        )
    if name == "screen":
        return [_line(a, b, step=step, thick=True)]
    raise FigureError(f"光路图里没有“{name}”这种东西")


def _forces(name: str, element, a: Pt, b: Pt, step: int) -> list[Prim]:
    if name == "body":
        wide = float(element.w)
        high = wide * 0.62
        return [
            Prim(
                "poly",
                [
                    (a[0] - wide / 2, a[1] - high / 2),
                    (a[0] + wide / 2, a[1] - high / 2),
                    (a[0] + wide / 2, a[1] + high / 2),
                    (a[0] - wide / 2, a[1] + high / 2),
                ],
                fill="#f3f3f3",
                step=step,
            )
        ]
    if name == "force":
        u = _unit(_sub(b, a))
        return [_line(a, b, step=step, arrow="end")] + (
            [
                Prim(
                    "text",
                    [b],
                    text=element.label,
                    step=step,
                    dx=9 * u[0],
                    dy=9 * u[1] + (0 if abs(u[1]) > 0.7 else 11),
                    italic=True,
                )
            ]
            if element.label
            else []
        )
    if name == "ramp":
        corners = [tuple(map(float, point)) for point in element.pts if not isinstance(point, str)]
        if len(corners) < 3:
            raise FigureError("ramp（斜面）至少要三个顶点")
        return [Prim("poly", corners, fill="#f3f3f3", step=step)]
    if name == "pulley":
        return [
            Prim("circle", [a], r=float(element.r or 0.5), step=step),
            Prim("dot", [a], r=2.2, step=step),
        ]
    raise FigureError(f"受力图里没有“{name}”这种东西")


# ---------- 化学仪器 ----------


def _clip(corners: list[Pt], level: float) -> list[Pt]:
    """多边形留在液面下面的那一块。"""
    out: list[Pt] = []
    for one, two in zip(corners, corners[1:] + corners[:1], strict=False):
        inside_one, inside_two = one[1] <= level, two[1] <= level
        if inside_one:
            out.append(one)
        if inside_one != inside_two:
            t = (level - one[1]) / (two[1] - one[1])
            out.append((one[0] + (two[0] - one[0]) * t, level))
    return out


def _liquid(outline: list[Pt], bottom: float, top: float, how: float, step: int) -> list[Prim]:
    if how < 0 or how > 1:
        return []
    polygon = _clip(outline, bottom + how * (top - bottom))
    return [Prim("poly", polygon, fill=WATER, step=step)] if len(polygon) >= 3 else []


def _vessel(name: str, x: float, y: float, w: float, how: float, step: int) -> list[Prim]:
    """口朝上的容器：轮廓是一条折线，液体是轮廓留在液面下面的那一块。how 是液面在多高（0 到 1）。"""
    if name == "flask":  # 锥形瓶
        neck, top = 0.14 * w, y + 1.7 * w
        outline = [
            (x - neck, top),
            (x - neck, y + 1.05 * w),
            (x - 0.42 * w, y + 0.08 * w),
            (x + 0.42 * w, y + 0.08 * w),
            (x + neck, y + 1.05 * w),
            (x + neck, top),
        ]
    elif name == "flask_round":  # 圆底烧瓶
        neck, top = 0.14 * w, y + 1.55 * w
        opening = math.degrees(math.acos(neck / (0.5 * w)))  # 瓶颈和圆身相接的地方
        outline = [
            (x - neck, top),
            (x - neck, y + 0.5 * w + 0.5 * w * math.sin(math.radians(opening))),
            *_arc((x, y + 0.5 * w), 0.5 * w, 180 - opening, 180 + 2 * opening),
            (x + neck, y + 0.5 * w + 0.5 * w * math.sin(math.radians(opening))),
            (x + neck, top),
        ]
    elif name == "beaker":  # 烧杯
        top = y + 1.1 * w
        outline = [(x - 0.5 * w, top), (x - 0.5 * w, y), (x + 0.5 * w, y), (x + 0.5 * w, top)]
    elif name == "jar":  # 集气瓶
        top = y + 1.3 * w
        outline = [(x - 0.4 * w, top), (x - 0.4 * w, y), (x + 0.4 * w, y), (x + 0.4 * w, top)]
    elif name == "cylinder":  # 量筒
        top = y + 3 * w
        outline = [(x - 0.22 * w, top), (x - 0.22 * w, y), (x + 0.22 * w, y), (x + 0.22 * w, top)]
    else:  # trough 水槽：多半有水，不说就画到八成
        top = y + 0.7 * w
        outline = [(x - 0.8 * w, top), (x - 0.8 * w, y), (x + 0.8 * w, y), (x + 0.8 * w, top)]
        how = 0.8 if how < 0 else how
    return [Prim("line", outline, step=step), *_liquid(outline, y, top, how, step)]


def _gear(name: str, element, a: Pt, b: Pt, step: int) -> list[Prim]:
    """一样化学仪器。a 是它的位置（底边中点），w 是多宽。"""
    x, y = a
    w = max(float(element.w), 1e-6)
    how = float(element.liquid)
    if name == "test_tube":  # 试管：底下是半圆，口上一道边
        radius, top = w / 2, y + 2.8 * w
        side = _arc((x, y + radius), radius, 180, 180)
        outline = [(x - radius, top), *side, (x + radius, top)]
        return [
            Prim("line", outline, step=step),
            _line((x - radius - 0.08 * w, top), (x + radius + 0.08 * w, top), step=step),
            *_liquid(outline, y, top, how, step),
        ]
    if name in ("flask", "flask_round", "beaker", "jar", "cylinder", "trough"):
        return _vessel(name, x, y, w, how, step)
    if name == "lamp":  # 酒精灯：灯身、灯芯、火焰
        body = [
            (x - 0.45 * w, y),
            (x - 0.36 * w, y + 0.55 * w),
            (x - 0.13 * w, y + 0.55 * w),
            (x - 0.13 * w, y + 0.8 * w),
            (x + 0.13 * w, y + 0.8 * w),
            (x + 0.13 * w, y + 0.55 * w),
            (x + 0.36 * w, y + 0.55 * w),
            (x + 0.45 * w, y),
        ]
        return [
            Prim("line", body, step=step),
            _line((x - 0.45 * w, y), (x + 0.45 * w, y), step=step),
            _line((x, y + 0.8 * w), (x, y + 0.95 * w), step=step),
            Prim("circle", [(x, y + 1.22 * w)], r=0.13 * w, step=step),
        ]
    if name == "funnel":  # 漏斗
        return [
            Prim(
                "line",
                [(x - 0.4 * w, y + 1.2 * w), (x, y + 0.4 * w), (x + 0.4 * w, y + 1.2 * w)],
                step=step,
            ),
            _line((x - 0.4 * w, y + 1.2 * w), (x + 0.4 * w, y + 1.2 * w), step=step),
            _line((x, y + 0.4 * w), (x, y), step=step),
        ]
    if name == "stand":  # 铁架台：底座、立杆、铁夹
        return [
            _line((x - 0.9 * w, y), (x + 0.9 * w, y), step=step, thick=True),
            _line((x - 0.75 * w, y), (x - 0.75 * w, y + 3.4 * w), step=step, thick=True),
            _line((x - 0.75 * w, y + 2.4 * w), (x + 0.55 * w, y + 2.4 * w), step=step, thick=True),
        ]
    if name == "stopper":  # 橡皮塞
        corners = [
            (x - 0.17 * w, y),
            (x - 0.13 * w, y + 0.22 * w),
            (x + 0.13 * w, y + 0.22 * w),
            (x + 0.17 * w, y),
        ]
        return [Prim("poly", corners, fill="#d9c7a8", step=step)]
    if name == "tube":  # 导管：依次经过的点
        path = [tuple(map(float, point)) for point in element.pts if not isinstance(point, str)]
        if len(path) < 2:
            raise FigureError("tube（导管）要写出它依次经过的点")
        return [Prim("line", path, step=step)]
    if name == "atom":  # 一个原子：圆面按元素符号上色，里面写符号
        letter = element.label.strip() or "X"
        radius = float(element.r or 0.32 * w)
        key = letter.capitalize() if len(letter) > 1 else letter.upper()
        color = ATOMS.get(key, "#cfd8e3")
        return [
            Prim("circle", [a], r=radius, fill=color, step=step),
            Prim("text", [a], text=letter, step=step, dx=-radius * 0.2 if len(letter) > 1 else 0),
        ]
    if name == "arrow":  # 一个箭头：气体进去、出来
        return [_line(a, b, step=step, arrow="end")] + (
            [
                Prim(
                    "text",
                    [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)],
                    text=element.label,
                    step=step,
                    dy=13,
                    size=0.9,
                )
            ]
            if element.label
            else []
        )
    raise FigureError(f"装置图里没有“{name}”这种仪器")


def part(kind: str, element, span: float, step: int) -> list[Prim]:
    """一样符号。电路、光路、受力用的是两端；化学仪器用的是位置（底边中点）。"""
    name = ALIAS.get(element.name, element.name)
    points = [point for point in element.pts if not isinstance(point, str)]

    def pair(what: str, both: bool = True) -> tuple[Pt, Pt]:
        if not points or (both and len(points) < 2):
            raise FigureError(f"{what} 要写出两头的位置，各写成 [x, y]")
        a = (float(points[0][0]), float(points[0][1]))
        b = (float(points[1][0]), float(points[1][1])) if len(points) > 1 else a
        return a, b

    if kind == "circuit" and name in CIRCUIT:
        a, b = pair(f"电路元件 {name}")
        return _circuit(name, a, b, step)
    if kind == "optics" and name in OPTICS:
        a, b = pair(name, both=name not in ("focus", "source"))
        return _optics(name, element, a, b, step)
    if kind == "forces" and name in FORCES:
        a, b = pair(name, both=name == "force")
        return _forces(name, element, a, b, step)
    if kind == "apparatus" and name in GEAR:
        a, b = pair(name, both=name == "arrow")
        return _gear(name, element, a, b, step)
    raise FigureError(f"{kind} 这种图里没有“{element.name}”这种符号")
