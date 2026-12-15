# 作者: Niles Yang，商用必究
"""从试卷页上裁出一道题连同学生的作答：讲评时给孩子看，错题本里也用它。

模型给的题目框只能当估计（实验二：上下沿大多在 1 厘米内，左右沿不准，常常把两边收窄）。
所以不照搬它给的左右沿：先找出这一页分几栏，按整栏宽裁；
上下沿吸附到最近的一条行间空白上，不会把相邻的一行裁掉半截。
"""

from __future__ import annotations

import io
import statistics

from PIL import Image, ImageDraw, ImageFont

# 一行里墨迹像素不超过这个比例，算空白行。留一点余量，容得下纸上的小黑点。
BLANK = 0.006
# 上下沿各在多大范围里找行间空白，单位是页高的千分比。
WINDOW = 90
# 一条行间空白至少要这么高（页高的千分比），才算行与行之间的空隙。
MIN_GAP = 2
# 吸附到行间空白之后，上下再各留一点边，免得切掉笔画的两端。
MARGIN = 4
# 左右各留一点边，单位是页宽的千分比。
SIDE = 8
# 两栏之间至少要这么宽的空白（页宽的千分比），才算分开两栏。
GUTTER = 40
# 一栏至少要有这么宽（占文字区域宽度的比例），再窄的就和旁边并成一栏。
MIN_COLUMN = 0.25
# 比背景暗这么多，才算墨迹。
INK = 70
# 裁出来的图统一到这个宽度；跨页的题上下拼成一张。
WIDTH = 1200
GAP = 14
# 给模型细定位用的放大图：题目框上下各多放多少（页高的千分比），图多宽，两边刻度带多宽。
REACH = 70
STRIP_WIDTH = 900
RULER = 64


class Page:
    """一页试卷的图，连同找好的文字栏。同一页裁很多道题时，分栏只找一次。"""

    def __init__(self, image: Image.Image) -> None:
        self.image = image.convert("RGB")
        self.gray = self.image.convert("L")
        self.width, self.height = self.image.size
        self.columns = _columns(self.gray, self.width, self.height)

    def crop(self, box: list[int]) -> Image.Image | None:
        """按模型估的框（千分比）裁出这道题。框的位置不对就返回 None。"""
        frame = self.frame(box)
        return self.image.crop(frame) if frame else None

    def frame(self, box: list[int]) -> tuple[int, int, int, int] | None:
        """这道题在页面上的像素框。"""
        height = self.height
        top = max(0, min(1000, box[1])) * height // 1000
        bottom = max(0, min(1000, box[3])) * height // 1000
        if bottom - top < 8:
            return None
        left, right = self._column(box)
        margin = MARGIN * height // 1000
        top = max(0, _snap(self.gray, left, right, top, height, first=True) - margin)
        bottom = min(height, _snap(self.gray, left, right, bottom, height, first=False) + margin)
        if bottom - top < 8:
            return None
        return left, top, right, bottom

    def guides(self) -> list[dict]:
        """每一栏里行与行之间的空白（页高的千分比），从上到下。界面上拖题目框时照它吸附。"""
        min_gap = max(2, MIN_GAP * self.height // 1000)
        views = []
        for left, right in self.columns:
            ink = _ink_per_row(self.gray, left, right, 0, self.height)
            gaps = _gaps(ink, min_gap)
            views.append(
                {
                    "x0": round(left * 1000 / self.width),
                    "x1": round(right * 1000 / self.width),
                    "gaps": [round((begin + stop) * 500 / self.height) for begin, stop in gaps],
                }
            )
        return views

    def strip(self, box: list[int]) -> tuple[bytes, int, int]:
        """给模型细定位用的一段放大图：这道题所在的那一栏，上下各多放一些，两边画上整页的刻度。

        返回（JPEG 数据, 这段的上沿, 这段的下沿），沿是整页的千分比。
        """
        height = self.height
        left, right = self._column(box)
        top = max(0, min(1000, box[1]) - REACH)
        bottom = max(0, min(1000, box[3]) + REACH)
        if bottom - top < 60:  # 太短的一段看不出行，拉宽到 60‰
            middle = (top + bottom) // 2
            top, bottom = max(0, middle - 30), min(1000, middle + 30)
        piece = self.image.crop((left, top * height // 1000, right, bottom * height // 1000))
        scale = STRIP_WIDTH / piece.width
        piece = piece.resize((STRIP_WIDTH, max(1, round(piece.height * scale))))
        canvas = Image.new("RGB", (STRIP_WIDTH + 2 * RULER, piece.height), "white")
        canvas.paste(piece, (RULER, 0))
        draw = ImageDraw.Draw(canvas)
        font = ImageFont.load_default(size=15)
        for value in range(0, 1001, 10):
            if not top <= value <= bottom:
                continue
            y = round((value - top) / (bottom - top) * piece.height)
            if value % 50 == 0:
                draw.line([(0, y), (canvas.width, y)], fill=(225, 228, 232), width=1)
            draw.line([(0, y), (RULER - 34, y)], fill=(170, 30, 30), width=1)
            draw.line(
                [(canvas.width - RULER + 34, y), (canvas.width, y)], fill=(170, 30, 30), width=1
            )
            if value % 20 == 0:
                draw.text((RULER - 31, y - 8), str(value), fill=(170, 30, 30), font=font)
                draw.text(
                    (canvas.width - RULER + 3, y - 8), str(value), fill=(170, 30, 30), font=font
                )
        return jpeg_bytes(canvas, quality=88), top, bottom

    def _column(self, box: list[int]) -> tuple[int, int]:
        """这道题在哪一栏，就裁多宽：框的中心落在哪一栏里。"""
        middle = max(0, min(1000, box[0])) + max(0, min(1000, box[2]))
        center = middle * self.width // 2000
        pad = SIDE * self.width // 1000
        for left, right in self.columns:
            if left <= center <= right:
                return max(0, left - pad), min(self.width, right + pad)
        return max(0, center - 8 * pad), min(self.width, center + 8 * pad)


def _snap(gray: Image.Image, left: int, right: int, edge: int, height: int, *, first: bool) -> int:
    """把一条横沿挪到离它最近的那一行字的上沿（first 为真）或下沿上。

    模型估的沿常偏半行。沿落在两行之间的空白里时，哪一行离它近，它指的就是哪一行。
    附近找不到一行字（图是空白的）就不动。
    """
    reach = WINDOW * height // 1000
    start = max(0, edge - reach)
    end = min(height, start + 2 * reach)
    ink = _ink_per_row(gray, left, right, start, end)
    if len(ink) < 2:
        return edge
    bands = _bands(ink, max(2, MIN_GAP * height // 1000))
    here = edge - start
    nearest = min(bands, key=lambda band: max(band[0] - here, here - band[1], 0), default=None)
    if nearest is None:
        return edge
    return start + (nearest[0] if first else nearest[1])


def _gaps(ink: list[float], min_gap: int) -> list[tuple[int, int]]:
    """一行行的墨迹比例里，行与行之间的空白：[(起点, 终点)]。

    不到 min_gap 行的空白不算：那是字内部的缝。
    """
    gaps: list[tuple[int, int]] = []
    index = 0
    while index < len(ink):
        if ink[index] <= BLANK:
            stop = index
            while stop < len(ink) and ink[stop] <= BLANK:
                stop += 1
            if stop - index >= min_gap:
                gaps.append((index, stop))
            index = stop
        else:
            index += 1
    return gaps


def _bands(ink: list[float], min_gap: int) -> list[tuple[int, int]]:
    """一行行的字：[(起点, 终点)]，是行间空白以外的部分。"""
    bands: list[tuple[int, int]] = []
    edge = 0
    for begin, stop in _gaps(ink, min_gap):
        if begin > edge:
            bands.append((edge, begin))
        edge = stop
    if edge < len(ink):
        bands.append((edge, len(ink)))
    return bands


def _ink_per_row(gray: Image.Image, left: int, right: int, start: int, end: int) -> list[float]:
    """每一行里墨迹像素占的比例。

    背景亮度一行一行看，但不低于这一段里大多数行的亮度：纸上有一侧偏暗时，空白行不会被整行算成墨迹；
    答题横线那样一整行都是深色的，也不会被当成本来就有的底色。
    """
    pixels = gray.load()
    rows = [[pixels[x, y] for x in range(left, right, 3)] for y in range(start, end)]
    if not rows:
        return []
    middle = statistics.median(statistics.median(row) for row in rows)
    values = []
    for row in rows:
        limit = max(statistics.median(row), middle) - INK
        values.append(sum(1 for value in row if value < limit) / len(row))
    return values


def _columns(gray: Image.Image, width: int, height: int) -> list[tuple[int, int]]:
    """这一页的文字分几栏：每栏的左右边界（像素）。栏与栏之间是一条从头贯到尾的空白。"""
    pixels = gray.load()
    ink = []
    for x in range(0, width, 2):
        column = [pixels[x, y] for y in range(0, height, 4)]
        limit = statistics.median(column) - INK
        ink.append(sum(1 for value in column if value < limit) / len(column))
    inked = [index for index, value in enumerate(ink) if value > 0.002]
    if not inked:
        return [(0, width)]
    first, last = inked[0], inked[-1]
    gutter = GUTTER * width // 2000  # 每隔两列采样一次，所以除以 2000
    bounds = [first]
    index = first
    while index < last:
        if ink[index] <= 0.001:
            stop = index
            while stop < last and ink[stop] <= 0.001:
                stop += 1
            if stop - index >= gutter:
                bounds.extend((index, stop))
            index = stop
        else:
            index += 1
    bounds.append(last + 1)
    columns = [(bounds[number], bounds[number + 1] - 1) for number in range(0, len(bounds), 2)]
    # 太窄的“栏”不是栏（多半是页边的竖线、装订线），并回旁边那一栏。
    span = last - first
    merged = [columns[0]]
    for column in columns[1:]:
        if (
            column[1] - column[0] < MIN_COLUMN * span
            or merged[-1][1] - merged[-1][0] < MIN_COLUMN * span
        ):
            merged[-1] = (merged[-1][0], column[1])
        else:
            merged.append(column)
    return [(left * 2, min(width, right * 2 + 2)) for left, right in merged]


def stack(pieces: list[Image.Image]) -> Image.Image:
    """跨页的题有几块，上下拼成一张，中间留一条白缝。"""
    width = max((min(WIDTH, piece.width) for piece in pieces), default=1)
    sized = [
        piece
        if piece.width == width
        else piece.resize((width, piece.height * width // piece.width))
        for piece in pieces
    ]
    image = Image.new(
        "RGB", (width, sum(piece.height for piece in sized) + GAP * (len(sized) - 1)), "white"
    )
    offset = 0
    for piece in sized:
        image.paste(piece, (0, offset))
        offset += piece.height + GAP
    return image


def jpeg_bytes(image: Image.Image, *, quality: int = 90) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()
