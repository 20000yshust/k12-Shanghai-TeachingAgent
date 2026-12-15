# 作者: Niles Yang，商用必究
"""配图：模型只写画法（schema），程序算坐标（build）、画成 SVG（svg）。画不出来报 FigureError。"""

from .build import build, straighten
from .prims import Built, FigureError, Prim
from .schema import Element, Figure
from .svg import render

__all__ = [
    "Built",
    "Element",
    "Figure",
    "FigureError",
    "Prim",
    "build",
    "render",
    "straighten",
]
