# 作者: Niles Yang，商用必究
"""把画法算成图：每个点算出坐标，每条线、每个符号算出位置，再交给 svg.py 画。

算不下去（两条线平行没有交点、用了没定义的点、说的长度和算出来的对不上）就报 FigureError，
话是给画图员看的，它照着改一次。
"""

from __future__ import annotations

import ast
import math
import operator
import re

from . import symbols
from .prims import LIGHT, Built, FigureError, Prim, Pt
from .schema import Element, Figure

NAME = r"[A-Za-z][0-9]?"


# ---------- 向量 ----------


def _sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


def _unit(v: Pt) -> Pt:
    length = math.hypot(*v)
    if length < 1e-12:
        raise FigureError("有两个点是同一个点，定不出方向")
    return (v[0] / length, v[1] / length)


def _deg(v: Pt) -> float:
    return math.degrees(math.atan2(v[1], v[0]))


# ---------- 点 ----------


def _resolve(points: dict) -> dict[str, Pt]:
    """把每个点算出坐标。点可以用别的点来定义，先后不要紧。"""
    done: dict[str, Pt] = {}
    busy: list[str] = []

    def one(name: str) -> Pt:
        if name in done:
            return done[name]
        if name not in points:
            raise FigureError(f"没定义的点 {name}")
        if name in busy:
            raise FigureError(f"点 {name} 的做法又用到了它自己")
        busy.append(name)
        spec = points[name]
        if isinstance(spec, (list, tuple)):
            if len(spec) != 2:
                raise FigureError(f"点 {name} 的坐标要写成 [x, y]")
            done[name] = (float(spec[0]), float(spec[1]))
        else:
            if len(spec) != 1:
                raise FigureError(f"点 {name} 只写一种做法")
            how, args = next(iter(spec.items()))
            try:
                done[name] = _make(how, args, one)
            except IndexError as error:
                raise FigureError(f"点 {name} 的“{how}”用的东西不够") from error
            except (TypeError, ValueError) as error:
                if isinstance(error, FigureError):
                    raise
                raise FigureError(f"点 {name} 的“{how}”写法不对：{error}") from error
        busy.remove(name)
        return done[name]

    for name in points:
        one(name)
    return done


def _make(how: str, args: list, one) -> Pt:
    def p(at: int) -> Pt:
        if isinstance(args[at], str):
            return one(args[at])
        if isinstance(args[at], (list, tuple)) and len(args[at]) == 2:
            return (float(args[at][0]), float(args[at][1]))
        raise FigureError("这里要写点的名字，或者直接写坐标 [x, y]")

    def n(at: int) -> float:
        return float(args[at])

    if how == "mid":
        a, b = p(0), p(1)
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    if how == "foot":
        return symbols.foot(p(0), p(1), p(2))
    if how == "cross":
        return symbols.cross(p(0), p(1), p(2), p(3))
    if how == "on":
        a, b = p(0), p(1)
        u = _unit(_sub(b, a))
        return (a[0] + u[0] * n(2), a[1] + u[1] * n(2))
    if how == "turn":
        a, b = p(0), p(1)
        u = _unit(_sub(b, a))
        angle = math.radians(n(2))
        turned = (
            u[0] * math.cos(angle) - u[1] * math.sin(angle),
            u[0] * math.sin(angle) + u[1] * math.cos(angle),
        )
        return (a[0] + turned[0] * n(3), a[1] + turned[1] * n(3))
    if how == "polar":
        o, angle = p(0), math.radians(n(2))
        return (o[0] + n(1) * math.cos(angle), o[1] + n(1) * math.sin(angle))
    if how == "mirror":
        q = symbols.foot(p(0), p(1), p(2))
        return (2 * q[0] - p(0)[0], 2 * q[1] - p(0)[1])
    if how == "shift":
        a = p(0)
        return (a[0] + n(1), a[1] + n(2))
    if how == "rotate":
        a, o, angle = p(0), p(1), math.radians(n(2))
        v = _sub(a, o)
        return (
            o[0] + v[0] * math.cos(angle) - v[1] * math.sin(angle),
            o[1] + v[0] * math.sin(angle) + v[1] * math.cos(angle),
        )
    if how == "center":
        return symbols.circumcenter(p(0), p(1), p(2))
    if how == "mix":
        a, b, t = p(0), p(1), n(2)
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    raise FigureError(f"没有“{how}”这种做法")


# ---------- 函数式 ----------

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sqrt": math.sqrt,
    "abs": abs,
    "ln": math.log,
    "log": math.log10,
    "exp": math.exp,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def _prepare(expr: str) -> str:
    """改成 Python 认的写法：乘方写成 **，2x、2(x+1)、x(x-1) 里省掉的乘号补上。"""
    text = expr.replace("^", "**").replace("×", "*").replace("÷", "/").replace("π", "pi")
    text = re.sub(r"(?<=[\d.)])(?=[A-Za-z(])", "*", text)
    return re.sub(r"[A-Za-z_]\w*(?=\()", _keep, text)


def _keep(found: re.Match) -> str:
    return found.group(0) if found.group(0) in _FUNCS else found.group(0) + "*"


def _compile(expr: str):
    """把“x^2-2x-3”这样的函数式变成能代 x 的函数。只认四则、乘方和几个函数，别的都不要。"""
    try:
        tree = ast.parse(_prepare(expr), mode="eval")
    except SyntaxError as error:
        raise FigureError(f"函数式“{expr}”读不懂") from error

    def value(node: ast.AST, x: float) -> float:
        if isinstance(node, ast.Expression):
            return value(node.body, x)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id == "x":
                return x
            if node.id in _CONSTS:
                return _CONSTS[node.id]
            raise FigureError(f"函数式里有不认识的字母 {node.id}，自变量只能用 x")
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](value(node.left, x), value(node.right, x))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](value(node.operand, x))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCS
            and len(node.args) == 1
            and not node.keywords
        ):
            return _FUNCS[node.func.id](value(node.args[0], x))
        raise FigureError("函数式里只能有四则运算、乘方和 sin cos tan sqrt abs ln log exp 这些")

    return lambda x: value(tree, x)


def _sample(fn, x0: float, x1: float) -> list[list[Pt]]:
    """按函数式取样。断开的地方（分母是 0、跳到很大）分成几段。"""
    count = 260
    step = (x1 - x0) / count
    finite: list[float] = []
    raw: list[tuple[float, float]] = []
    for at in range(count + 1):
        x = x0 + step * at
        try:
            y = fn(x)
        except (ValueError, OverflowError, ZeroDivisionError):
            y = math.nan
        if not math.isfinite(y):
            y = math.nan
        else:
            finite.append(y)
        raw.append((x, y))
    if len(finite) < 8:
        raise FigureError("这个函数式在这个范围里几乎画不出东西")
    finite.sort()
    low, high = finite[len(finite) // 33], finite[-1 - len(finite) // 33]
    span = max(high - low, 1.0)
    runs: list[list[Pt]] = []
    for x, y in raw:
        if math.isnan(y) or not low - span * 0.3 < y < high + span * 0.3:
            continue
        if runs and abs(y - runs[-1][-1][1]) > span * 0.9 and abs(step) < span * 0.9:
            runs.append([])
        if not runs or not runs[-1]:
            runs.append([(x, y)])
        else:
            runs[-1].append((x, y))
    return [run for run in runs if len(run) > 1]


# ---------- 画 ----------


def _offset(side: str, distance: float) -> tuple[float, float]:
    """标注往哪边挪多少像素。往上为正。"""
    dx = dy = 0.0
    for word in side.replace("_", "-").split("-"):
        if word == "up":
            dy += distance
        elif word == "down":
            dy -= distance
        elif word == "left":
            dx -= distance
        elif word == "right":
            dx += distance
    return dx, dy


def _gather(figure: Figure, points: dict[str, Pt]) -> list[tuple[Element, int]]:
    """题目图里的东西在前（第 0 步），解答里加上的按步数排在后。"""
    rows = [(element, 0) for element in figure.draw]
    rows += [(element, max(1, element.step)) for element in figure.aux]
    return sorted(rows, key=lambda row: row[1])


def build(figure: Figure) -> Built:
    labelled = figure.kind in ("geometry", "graph")
    points = _resolve(figure.points)
    rows = _gather(figure, points)
    facts: list[str] = []
    prims: list[Prim] = []

    def at(given, what: str) -> Pt:
        if isinstance(given, str):
            if given not in points:
                raise FigureError(f"{what}用到了没定义的点 {given}")
            return points[given]
        if not isinstance(given, (list, tuple)) or len(given) != 2:
            raise FigureError(f"{what}的点要写成 [x, y]")
        return (float(given[0]), float(given[1]))

    def where(element: Element, count: int) -> list[Pt]:
        if len(element.pts) < count:
            raise FigureError(f"{element.what} 至少要 {count} 个点")
        return [at(point, element.what) for point in element.pts[:count]]

    def named(a, b) -> str | None:
        return f"{a}{b}" if isinstance(a, str) and isinstance(b, str) else None

    def line(a: Pt, b: Pt, element: Element, step: int, **more) -> Prim:
        return Prim("line", [a, b], dash=element.dash, step=step, **more)

    def text_at(point: Pt, element: Element, step: int, label: str, size: float = 1.0) -> None:
        dx, dy = _offset(element.side, 15 if element.side else 0)
        prims.append(
            Prim(
                "text",
                [point],
                text=label,
                step=step,
                dx=dx,
                dy=dy,
                italic=len(label) == 1 and label.isascii() and label.isalpha(),
                size=size,
            )
        )

    # 图的大小先估一个：角弧、等长记号这些按它定大小。
    box_points = list(points.values()) + [
        at(point, "图")
        for element, _ in rows
        for point in element.pts
        if not isinstance(point, str)
    ]
    curves: dict[int, list[list[Pt]]] = {}
    for number, (element, _) in enumerate(rows):
        if element.what == "plot":
            if element.x0 is None or element.x1 is None or not element.expr:
                raise FigureError("plot 要有函数式 expr，还要有 x0、x1")
            lo, hi = sorted((float(element.x0), float(element.x1)))
            curves[number] = _sample(_compile(element.expr), lo, hi)
            box_points += [point for run in curves[number] for point in run]
    if not box_points:
        raise FigureError("图里没有东西")
    xs, ys = [p[0] for p in box_points], [p[1] for p in box_points]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    # 角弧、等长记号、角的标注离顶点多远：照图里一条边大概多长定，不照整张图的大小。
    # 并排画了几个小图形的时候整张图很宽，照它定，弧线和标注会比小图形还大，飘得到处都是
    # （真实模型画三个图形的物理题时出过）。没有线段的图（函数图象、电路）照旧。
    edges = sorted(
        length
        for element, _ in rows
        if element.what in ("seg", "poly")
        for length in _edge_lengths(element, at)
        if length > 1e-9
    )
    local = min(span, max(1.6 * edges[len(edges) // 2], 0.08 * span)) if edges else span
    for number, (element, step) in enumerate(rows):
        what = element.what
        if what == "seg":
            a, b = where(element, 2)
            prims.append(line(a, b, element, step))
            if name := named(element.pts[0], element.pts[1]):
                facts.append(f"{name}={math.dist(a, b):.4g}")
        elif what == "line":
            a, b = where(element, 2)
            d = _sub(b, a)
            a, b = (
                (a[0] - 0.22 * d[0], a[1] - 0.22 * d[1]),
                (b[0] + 0.22 * d[0], b[1] + 0.22 * d[1]),
            )
            prims.append(line(a, b, element, step))
        elif what == "ray":
            a, b = where(element, 2)
            d = _sub(b, a)
            prims.append(line(a, (a[0] + 1.3 * d[0], a[1] + 1.3 * d[1]), element, step))
        elif what == "arrow":
            a, b = where(element, 2)
            prims.append(line(a, b, element, step, arrow="end"))
            if element.label:
                tip = (b[0], b[1])
                text_at(tip, element, step, element.label)
        elif what == "wire":
            path = where(element, 2) + [at(point, "wire") for point in element.pts[2:]]
            if figure.kind == "circuit" and any(
                abs(a[0] - b[0]) > 1e-9 and abs(a[1] - b[1]) > 1e-9
                for a, b in zip(path, path[1:], strict=False)
            ):
                raise FigureError("电线要横平竖直，拐弯的地方写出那个点")
            prims.append(Prim("line", path, dash=element.dash, step=step, wire=True))
        elif what == "circle":
            center, edge = where(element, 2)
            radius = float(element.r) if element.r is not None else math.dist(center, edge)
            if radius <= 1e-9:
                raise FigureError("圆的半径要大于 0")
            prims.append(Prim("circle", [center], r=radius, dash=element.dash, step=step))
            if element.label:
                text_at(edge, element, step, element.label)
        elif what == "poly":
            prims.append(
                Prim(
                    "poly",
                    where(element, 3),
                    fill=LIGHT if element.fill else "",
                    dash=element.dash,
                    step=step,
                )
            )
        elif what == "ground":
            a, b = where(element, 2)
            prims.append(Prim("line", [a, b], step=step, thick=True))
            prims += symbols.hatch(a, b, span)
        elif what == "angle":
            a, vertex, c = where(element, 3)
            prims += symbols.angle(a, vertex, c, local)
            degree = abs(_deg(_sub(c, vertex)) - _deg(_sub(a, vertex)))
            degree = min(degree, 360 - degree)
            if element.label:
                first, second = _deg(_sub(a, vertex)), _deg(_sub(c, vertex))
                middle = math.radians(first + ((second - first + 540) % 360 - 180) / 2)
                away = 0.09 * local * 1.65
                text_at(
                    (vertex[0] + away * math.cos(middle), vertex[1] + away * math.sin(middle)),
                    element,
                    step,
                    element.label,
                )
            if names := [point for point in element.pts if isinstance(point, str)]:
                if len(names) == 3:
                    # pts 是 [边上一点, 顶点, 边上另一点]：名字照这个次序报，顶点在中间。
                    facts.append(f"∠{names[0]}{names[1]}{names[2]}={degree:.4g}°")
        elif what == "tick":
            ends = where(element, 2)
            for a, b in zip(ends, ends[1:], strict=False):
                prims += symbols.tick(a, b, element.n, local)
        elif what == "part":
            spots = element.model_copy(update={"pts": [at(point, "符号") for point in element.pts]})
            prims += symbols.part(figure.kind, spots, span, step)
        elif what == "text":
            places = [at(point, "text") for point in element.pts]
            spot = (
                places[0]
                if len(places) == 1
                else ((places[0][0] + places[1][0]) / 2, (places[0][1] + places[1][1]) / 2)
            )
            text_at(spot, element, step, element.label)
        elif what == "plot":
            for run in curves[number]:
                prims.append(Prim("line", run, dash=element.dash, step=step))
        elif what == "axes":
            # 函数图象自己带一套照图的大小摆的坐标轴（见下面 graph 那一段），画图员再写一个就重了
            # （真实模型上出过：图上两根 y 轴、两个原点）：那一种不理。
            if figure.kind != "graph":
                # 没给点就当原点（真实模型上出过：画图员写了 axes 不给点，为这一条重画了一稿）。
                origin = where(element, 1)[0] if element.pts else (0.0, 0.0)
                prims += symbols.axes(origin, span)
    if figure.kind == "graph":
        prims = symbols.axes((0, 0), span, box=(min(xs), max(xs), min(ys), max(ys))) + prims
    if figure.kind == "circuit":
        prims += symbols.junctions(prims)

    # 几何图、函数图里用到的点都标上名字：画一个小点，名字放在背离图中心的一边。
    # 解答里才出现的点，跟着它第一次被用到的那一步出现。
    if labelled:
        first: dict[str, int] = {}
        for element, step in rows:
            for name in element.pts:
                if isinstance(name, str):
                    first[name] = min(step, first.get(name, step))
        named = {
            element.pts[0]
            for element, _ in rows
            if element.what == "text" and len(element.pts) == 1 and isinstance(element.pts[0], str)
        }
        center = (
            (
                sum(points[name][0] for name in first) / len(first),
                sum(points[name][1] for name in first) / len(first),
            )
            if first
            else (0.0, 0.0)
        )
        for name, step in first.items():
            spot = points[name]
            prims.append(Prim("dot", [spot], r=2.3, step=step))
            if name in named:
                continue
            if figure.kind == "graph" and name == "O" and not math.hypot(*spot):
                continue  # 函数图象自带的坐标轴已经在原点标了 O，别再标一回
            away = _sub(spot, center)
            length = math.hypot(*away) or 1.0
            dx, dy = 12 * away[0] / length, 12 * away[1] / length
            if abs(dx) < 4:
                dx = 0.0
            prims.append(Prim("text", [spot], text=name, dx=dx, dy=dy, italic=True, step=step))

    if not prims:
        raise FigureError("图里没有东西")
    unchecked: list[str] = []
    reworded: list[str] = []
    problems = []
    for claim in figure.facts:
        try:
            word = _check(claim, points)
            other = _other_reading(claim, points) if word else None
        except FigureError:
            # 说法里的点图上没有：核不了，也不算画错（以前整张图作废，退回去重画）。
            # 记下来交给调用方。
            unchecked.append(claim)
            continue
        if other:
            # 角的说法写错了顶点，换个顶点读正好对得上：按对得上的读，不算画错（真实模型上出过：
            # 十七条说法里错这一条，整稿被打回重画了五分钟）。记下来交给调用方。
            reworded.append(f"{claim.strip()} 应是 {other}")
        elif word:
            problems.append(word)
    if problems:
        raise FigureError("；".join(problems))
    done: dict[int, list[str]] = {}
    placed: dict[int, int] = {}  # 每一步对应解答的第几步：画图员写了的才记
    for element, step in rows:
        if step > 0:
            done.setdefault(step, []).append(element.why or _describe(element))
            if element.at and step not in placed:
                placed[step] = max(1, int(element.at))
    order = sorted(done)
    steps = ["；".join(done[step]) for step in order]
    ats = [placed.get(step) for step in order]
    shown = "、".join(_describe(element) for element, step in rows if step == 0) or "（没有画东西）"
    return Built(prims, facts, steps, shown, ats, unchecked, reworded)


def _describe(element: Element) -> str:
    names = "".join(point for point in element.pts if isinstance(point, str))
    what = {
        "seg": "线段",
        "line": "直线",
        "ray": "射线",
        "arrow": "箭头",
        "wire": "折线",
        "circle": "圆",
        "poly": "多边形",
        "angle": "角",
        "tick": "等长记号",
        "text": "标注",
        "plot": "函数图象",
        "axes": "坐标轴",
        "ground": "地面",
    }.get(element.what, element.name or "符号")
    return f"{what}{names}" + (f"({element.label})" if element.label else "")


# ---------- 核对画图员说的数量关系 ----------

_LENGTH = re.compile(rf"^\s*({NAME})\s*({NAME})\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*$")
_EQUAL = re.compile(rf"^\s*({NAME})\s*({NAME})\s*=\s*({NAME})\s*({NAME})\s*$")
_ANGLE = re.compile(rf"^\s*∠\s*({NAME})\s*({NAME})\s*({NAME})\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*°?\s*$")
_SLANT = re.compile(rf"^\s*({NAME})\s*({NAME})\s*([⊥∥|])\s*({NAME})\s*({NAME})\s*$")


def _distance(points: dict[str, Pt], a: str, b: str) -> float:
    if a not in points or b not in points:
        raise FigureError(f"核对 {a}{b} 的时候找不到这两个点")
    return math.dist(points[a], points[b])


def _other_reading(claim: str, points: dict[str, Pt]) -> str | None:
    """一条角的说法对不上：换个顶点读它（画图员把顶点写错了，比如想写 ∠E3A3O3=180°，
    写成了 ∠E3O3A3）。有读得通的回那个写法，没有回 None。"""
    found = _ANGLE.match(claim)
    if not found:
        return None
    a, tip, c, said = found.groups()
    for reading in (f"∠{a}{c}{tip}={said}°", f"∠{tip}{a}{c}={said}°"):
        if not _check(reading, points):
            return reading
    return None


def _other_ways(spec: dict) -> list[dict]:
    """一个按角度定的点还能怎么写：距离和角度写反了的对调，镜像到另一边，转到对面。"""
    ((kind, args),) = spec.items()
    if kind == "polar" and len(args) == 3:
        degree = float(args[2])
        return [
            _swapped(spec),
            *(
                {"polar": [args[0], args[1], turn]}
                for turn in (-degree, 180 - degree, 180 + degree)
            ),
        ]
    if kind == "turn" and len(args) == 4:
        return [
            {"turn": [args[0], args[1], -float(args[2]), args[3]]},
            _swapped(spec),
        ]
    return []


def _swapped(spec):
    """polar、turn 把距离和角度写反了的时候，对调以后的写法；别的原样。"""
    if not isinstance(spec, dict):
        return spec
    ((kind, args),) = spec.items()
    if kind == "polar" and len(args) == 3:
        return {"polar": [args[0], args[2], args[1]]}
    if kind == "turn" and len(args) == 4:
        return {"turn": [args[0], args[1], args[3], args[2]]}
    return spec


def _written(spec: dict) -> str:
    """一个按角度定的点是怎么写的（给记事看）。"""
    ((kind, args),) = spec.items()
    if kind == "polar":
        return f"距离 {float(args[1]):g}、角 {float(args[2]):g}°"
    return f"转 {float(args[2]):g}°、走 {float(args[3]):g}"


def straighten(figure: Figure) -> tuple[Figure, list[str]] | None:
    """画图员把点摆错了：摆到了镜像的那一边（∠AOB 该是 45°，它摆成了 135°），
    或者把 polar 的距离和角度写反了（真实模型上出过好多回：写成 [O, 135, 3.5]，
    本意是距离 3.5、角 135°）。把按角度定的点换个写法试，
    图画得出来、说法都对得上的那一个就是它要画的。
    退回去重画一稿要几十秒到几分钟。

    回摆正以后的画法和改了什么；怎么换都对不上回 None（调用方照旧带着原因重画）。
    """

    def faults(points: dict) -> int:
        """这样摆有几处对不上：坐标算不出来、图上画不出来（两个点重合）、说法对不上。全对是 0。"""
        try:
            resolved = _resolve(points)
            build(figure.model_copy(update={"points": points, "facts": []}))
        except FigureError:
            return len(figure.facts) + 1
        count = 0
        for claim in figure.facts:
            try:
                word = _check(claim, resolved)
            except FigureError:
                continue  # 核不了的说法不算
            count += bool(word) and _other_reading(claim, resolved) is None
        return count

    points: dict = dict(figure.points)
    now = faults(points)
    if now == 0:
        return None  # 图画得出来、说法都对得上：没有什么要摆正的
    turned: list[str] = []
    # 先试“一反全反”：距离和角度常常是整稿都写反的，一个一个对调，中途没有一个说法变得对得上。
    names = [name for name, spec in points.items() if _swapped(spec) is not spec]
    if names:
        whole = {name: _swapped(spec) for name, spec in points.items()}
        count = faults(whole)
        if count < now:
            points, now = whole, count
            turned.append("距离和角度写反了，对调了：" + "、".join(names))
    for _ in range(8):  # 最多改八个点
        if now == 0:
            break
        best: tuple[int, str, dict, dict, dict] | None = None
        for name, spec in points.items():
            if not isinstance(spec, dict):
                continue
            for other in _other_ways(spec):
                tried = {**points, name: other}
                count = faults(tried)
                if best is None or count < best[0]:
                    best = (count, name, spec, other, tried)
        if best is None or best[0] >= now:
            break
        now, name, spec, other, points = best
        turned.append(f"{name} 从{_written(spec)}改成{_written(other)}")
        if now == 0:
            break
    if now or not turned:
        return None
    return figure.model_copy(update={"points": points}), turned


def _edge_lengths(element: Element, at) -> list[float]:
    """一条线段、一个多边形的每条边有多长（照图上的坐标）。"""
    spots = [at(point, element.what) for point in element.pts]
    if element.what == "poly":
        spots = [*spots, spots[0]]
    return [math.dist(a, b) for a, b in zip(spots, spots[1:], strict=False)]


def _spot(points: dict[str, Pt], name: str) -> Pt:
    """facts 里说到的一个点。没有这个点就报给画图员，不让核对这一步崩掉。"""
    if name not in points:
        raise FigureError(f"facts 里的 {name} 不是这张图上的点（points 里没有它）")
    return points[name]


def _check(claim: str, points: dict[str, Pt]) -> str:
    """一条说法和算出来的对不对得上。对得上返回空，对不上返回给画图员看的话。"""
    if not points:
        return ""
    if found := _LENGTH.match(claim):
        a, b, said = found.group(1), found.group(2), float(found.group(3))
        got = _distance(points, a, b)
        if abs(got - said) > 0.02 * max(1.0, abs(said)):
            return f"你说 {claim.strip()}，照你给的点算出来 {a}{b}={got:.4g}"
        return ""
    if found := _EQUAL.match(claim):
        one, two = (
            _distance(points, found.group(1), found.group(2)),
            _distance(points, found.group(3), found.group(4)),
        )
        if abs(one - two) > 0.02 * max(1.0, one):
            return f"你说 {claim.strip()}，照你给的点算出来一边是 {one:.4g}，另一边是 {two:.4g}"
        return ""
    if found := _ANGLE.match(claim):
        tip, a, c, said = found.group(2), found.group(1), found.group(3), float(found.group(4))
        got = symbols.angle_degree(_spot(points, a), _spot(points, tip), _spot(points, c))
        if abs(got - said) > 0.6:
            return f"你说 {claim.strip()}，照你给的点算出来是 {got:.4g}°"
        return ""
    if found := _SLANT.match(claim):
        pairs = [(found.group(1), found.group(2)), (found.group(4), found.group(5))]
        first = _sub(_spot(points, pairs[0][1]), _spot(points, pairs[0][0]))
        second = _sub(_spot(points, pairs[1][1]), _spot(points, pairs[1][0]))
        if found.group(3) == "⊥":
            if abs(first[0] * second[0] + first[1] * second[1]) > 1e-6 * max(
                1.0, math.hypot(*first) * math.hypot(*second)
            ):
                return f"你说 {claim.strip()}，照你给的点算出来这两条线不垂直"
        elif abs(first[0] * second[1] - first[1] * second[0]) > 1e-6 * max(
            1.0, math.hypot(*first) * math.hypot(*second)
        ):
            return f"你说 {claim.strip()}，照你给的点算出来这两条线不平行"
        return ""
    return ""
