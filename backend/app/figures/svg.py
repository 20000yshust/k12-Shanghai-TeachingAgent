# 作者: Niles Yang，商用必究
"""把 build.py 算好的图（一笔一笔）画成 SVG。

upto 是解答图只画到第几步，不写就全画。图框按全图算，所以一步一步显示的时候图不会跳。
"""

from __future__ import annotations

import math
import re
from xml.sax.saxutils import escape

from .prims import AUX, Built, FigureError, Prim, Pt

INK = "#111111"
FAINT = "#8a93a3"
OLD = "#d7a8a1"  # 解答图里前几步加的线：一步一步看的时候，比这一步刚加的淡
FONT = "PingFang SC, Hiragino Sans GB, Microsoft YaHei, Helvetica Neue, Arial, sans-serif"
PAD = 30  # 图四周留的空白（像素）
BASE = 15.0  # 字号
_MARK = re.compile(r"([_^])(\{[^{}]*\}|.)")


def _number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _attrs(**attrs) -> str:
    """标签的属性。值为空的（虚线、斜体这些没用的）不写。"""
    return " ".join(
        f'{key.replace("_", "-")}="{value}"'
        for key, value in attrs.items()
        if value not in (None, "")
    )


def _empty(name: str, **attrs) -> str:
    return f"<{name} {_attrs(**attrs)}/>"


def _text_width(text: str, size: float) -> float:
    """一行字大概多宽。汉字、全角符号算一个字宽，别的算半个多一点。"""
    letters = [char for char in text if char not in "_^{}"]
    return sum(1.0 if ord(char) > 0x2E7F else 0.56 for char in letters) * BASE * size


# 字压着别的东西时，依次试这几个位置（像素，往右、往上为正）；都压着就随它去。
_PLACES = (
    (0, 16),
    (0, -16),
    (0, 30),
    (0, -30),
    (16, 12),
    (-16, 12),
    (16, -12),
    (-16, -12),
    (0, 44),
    (0, -44),
)


def _settle_labels(shown: list[Prim], place) -> dict[int, tuple[float, float]]:
    """字别压着别的字、点、线：压住了就换个方向摆。只动字，不动线。

    几个图形并排画的时候名字挨得很近（一条线上两个点离得近，名字就叠在一起），
    真实模型画的图上出过。回每个字最后用的偏移（像素）；没挪的和原来一样。
    """
    held: list[tuple[float, float]] = []  # 点、线在图上的位置（像素），字别压上去
    for prim in shown:
        if prim.kind == "dot" and prim.pts:
            held.append(place(*prim.pts[0]))
        elif prim.kind == "line":
            for a, b in zip(prim.pts, prim.pts[1:], strict=False):
                (ax, ay), (bx, by) = place(*a), place(*b)
                pieces = max(1, int(math.hypot(bx - ax, by - ay) / 6))
                held += [
                    (ax + (bx - ax) * at / pieces, ay + (by - ay) * at / pieces)
                    for at in range(pieces)
                ]
    boxes: list[tuple[float, float, float]] = []  # 已经摆好的字：(中心 x, 中心 y, 半宽)；半高都是 9
    moved: dict[int, tuple[float, float]] = {}
    for prim in shown:
        if prim.kind != "text" or not prim.pts:
            continue
        ax, ay = place(*prim.pts[0])
        half = _text_width(prim.text, prim.size) / 2 + 2

        def free(dx: float, dy: float, ax: float = ax, ay: float = ay, half: float = half) -> bool:
            cx, cy = ax + dx, ay - dy
            if any(abs(cx - bx) < half + bw and abs(cy - by) < 18 for bx, by, bw in boxes):
                return False
            # 自己脚下的点、线不算压（名字就摆在它说的那个点旁边）。
            return all(
                math.hypot(px - ax, py - ay) < 7 or abs(cx - px) >= half + 3 or abs(cy - py) >= 12
                for px, py in held
            )

        for dx, dy in ((prim.dx, prim.dy), *_PLACES):
            if free(dx, dy):
                break
        moved[id(prim)] = (dx, dy)
        boxes.append((ax + dx, ay - dy, half))
    return moved


def _spans(text: str) -> str:
    """下标、上标（H_{2}O、x^2、A_1）画成小一点的字。dy 是相对前一个字挪多少。"""
    out: list[str] = []
    shift = 0.0
    at = 0

    def piece(content: str, dy: float, small: bool = False) -> None:
        if not content:
            return
        if dy == 0 and not small:
            out.append(escape(content))
        else:
            more = ' font-size="0.72em"' if small else ""
            out.append(f'<tspan dy="{dy:.2f}em"{more}>{escape(content)}</tspan>')

    for found in _MARK.finditer(text):
        piece(text[at : found.start()], -shift)
        body = found.group(2)
        shift = 0.25 if found.group(1) == "_" else -0.42
        piece(body[1:-1] if body.startswith("{") else body, shift, small=True)
        at = found.end()
    piece(text[at:], -shift)
    return "".join(out)


def _head(tip: Pt, tail: Pt, color: str) -> str:
    length = math.dist(tip, tail)
    if length < 1e-6:
        return ""
    ux, uy = (tip[0] - tail[0]) / length, (tip[1] - tail[1]) / length
    back = (tip[0] - ux * 10, tip[1] - uy * 10)
    left = (back[0] - uy * 3.6, back[1] + ux * 3.6)
    right = (back[0] + uy * 3.6, back[1] - ux * 3.6)
    points = " ".join(f"{_number(x)},{_number(y)}" for x, y in (tip, left, right))
    return _empty("polygon", points=points, fill=color, stroke="none")


def _heads(prim: Prim, at: list[Pt], color: str) -> list[str]:
    """箭头的头：end 画在最后一个点上，middle 画在折线一半长的地方。"""
    if prim.arrow == "end":
        tip = at[-1]
        for point in reversed(at[:-1]):
            if math.dist(point, tip) > 1e-6:
                return [_head(tip, point, color)]
    if prim.arrow == "middle":
        goal = sum(math.dist(a, b) for a, b in zip(at, at[1:], strict=False)) / 2
        walked = 0.0
        for a, b in zip(at, at[1:], strict=False):
            length = math.dist(a, b)
            if walked + length >= goal > 0 and length > 1e-6:
                part = (goal - walked) / length
                tip = (a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part)
                return [_head(tip, a, color)]
            walked += length
    return []


def _weight(step: int, fresh: int) -> float:
    """线画多粗：题目里就有的 1.7，解答里加的 2.0，这一步刚加的 2.6。"""
    if step <= 0:
        return 1.7
    return 2.6 if step == fresh else 2.0


def render(
    built: Built, upto: int | None = None, width: int = 640, cap: int = 440, title: str = "配图"
) -> str:
    """画成 SVG。解答里加上的线用另一种颜色。

    upto 是解答图画到第几步（名字叫 solution-3 的那种）：这一步刚加的最醒目（深、粗），
    前几步加的淡一些，学生一眼看得出这一步多了什么。不给 upto 是完整的图，加的线都一样。
    """
    if not built.prims:
        raise FigureError("图里没有东西")

    # 这一步刚加的是画出来的里面最大的那一步（名字叫 solution-9、实际只有一步的，那一步就是它）。
    fresh = max((prim.step for prim in built.prims if not upto or prim.step <= upto), default=0)
    fresh = fresh if upto else 0

    # 图框：线、圆占多大（按全图算，不按这一次画出来的算）。
    xs: list[float] = []
    ys: list[float] = []
    for prim in built.prims:
        if prim.kind in ("line", "poly"):
            xs += [point[0] for point in prim.pts]
            ys += [point[1] for point in prim.pts]
        elif prim.kind == "circle" and prim.pts:
            (cx, cy), r = prim.pts[0], prim.r
            xs += [cx - r, cx + r]
            ys += [cy - r, cy + r]
    if not xs:
        # 只有几个点、没有线的图：点周围算一小圈。点的半径是像素，不能直接当坐标单位加。
        for prim in built.prims:
            if prim.kind == "dot" and prim.pts:
                (cx, cy), r = prim.pts[0], prim.r / 50
                xs += [cx - r, cx + r]
                ys += [cy - r, cy + r]
    if not xs:
        raise FigureError("图里没有可以定位的东西")
    wide, high = max(xs) - min(xs), max(ys) - min(ys)
    if not math.isfinite(wide + high) or max(wide, high) > 1e7:
        raise FigureError("这个图大到画不出来，检查一下点的坐标")
    scale = min(
        (width - 2 * PAD) / wide if wide > 1e-9 else math.inf,
        (cap - 2 * PAD) / high if high > 1e-9 else math.inf,
    )
    scale = min(scale if math.isfinite(scale) else 40.0, 160.0)

    def place(x: float, y: float) -> tuple[float, float]:
        return PAD + (x - min(xs)) * scale, PAD + (max(ys) - y) * scale

    shown = [prim for prim in built.prims if upto is None or prim.step <= upto]
    moved = _settle_labels(shown, place)  # 字压字的、压着点的，挪开

    size = [wide * scale + 2 * PAD, high * scale + 2 * PAD]  # [宽, 高]
    # 字伸出图框的，把图框让出来。
    left = top = math.inf
    right = bottom = -math.inf
    for prim in built.prims:
        if prim.kind == "text" and prim.pts:
            x, y = place(*prim.pts[0])
            dx, dy = moved.get(id(prim), (prim.dx, prim.dy))
            half = _text_width(prim.text, prim.size) / 2 + 4
            left, right = min(left, x + dx - half), max(right, x + dx + half)
            top, bottom = min(top, y - dy - 10), max(bottom, y - dy + 10)
    over_x, over_y = max(0.0, -left), max(0.0, -top)
    size[0] += over_x + max(0.0, right + over_x - size[0])
    size[1] += over_y + max(0.0, bottom + over_y - size[1])

    def spot(point: Pt) -> str:
        x, y = place(*point)
        return f"{_number(over_x + x)},{_number(over_y + y)}"

    def path(points: list[Pt]) -> str:
        return " ".join(spot(point) for point in points)

    def paint(prim: Prim) -> list[str]:
        color = INK if prim.step <= 0 else AUX if not fresh or prim.step == fresh else OLD
        dash = "6 5" if prim.dash else ""
        if prim.kind == "poly":
            return [
                _empty(
                    "polygon",
                    points=path(prim.pts),
                    fill=prim.fill or "none",
                    stroke=color,
                    stroke_dasharray=dash,
                )
            ]
        if prim.kind == "line":
            ink = FAINT if prim.light else color
            thick = 3.2 if prim.thick else 1.1 if prim.light else _weight(prim.step, fresh)
            at = [(over_x + px, over_y + py) for px, py in (place(x, y) for x, y in prim.pts)]
            return [
                _empty(
                    "polyline",
                    points=path(prim.pts),
                    stroke=ink,
                    stroke_width=thick,
                    stroke_dasharray=dash,
                )
            ] + _heads(prim, at, ink)
        if prim.kind in ("circle", "dot"):
            dot = prim.kind == "dot"
            cx, cy = spot(prim.pts[0]).split(",")
            return [
                _empty(
                    "circle",
                    cx=cx,
                    cy=cy,
                    r=_number(prim.r if dot else prim.r * scale),
                    fill=color if dot else None,
                    stroke=None if dot else color,
                    stroke_dasharray=dash,
                )
            ]
        px, py = place(*prim.pts[0])
        dx, dy = moved.get(id(prim), (prim.dx, prim.dy))
        return [
            "<text "
            + _attrs(
                x=_number(over_x + px + dx),
                y=_number(over_y + py - dy),
                font_size=_number(BASE * prim.size),
                text_anchor="middle",
                dominant_baseline="central",
                fill=color,
                font_style="italic" if prim.italic else "",
            )
            + f">{_spans(prim.text)}</text>"
        ]

    # 铺颜色的在下面，线和字依次盖在上面。
    wide_px, high_px = _number(size[0]), _number(size[1])
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide_px} {high_px}" '
        f'width="{wide_px}" height="{high_px}" role="img" aria-label="{escape(title)}">',
        f"<title>{escape(title)}</title>",
        f'<rect width="{wide_px}" height="{high_px}" fill="#ffffff"/>',
        '<g fill="none" stroke-linecap="round" stroke-linejoin="round">',
        f'<g font-family="{FONT}">',
    ]
    for kind in ("poly", "line", "circle", "dot", "text"):
        for prim in shown:
            if prim.kind == kind:
                out += paint(prim)
    out += ["</g>", "</g>", "</svg>"]
    return "\n".join(out)
