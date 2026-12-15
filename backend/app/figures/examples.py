# 作者: Niles Yang，商用必究
"""几张手写的样例：给画图员当范例，也拿来测试。写法同 schema。"""

from __future__ import annotations

from json import dumps

GEOMETRY = {
    "kind": "geometry",
    "points": {"A": [3, 4], "B": [0, 0], "C": [6, 0], "D": {"foot": ["A", "B", "C"]}},
    "draw": [
        {"what": "seg", "pts": ["A", "B"]},
        {"what": "seg", "pts": ["A", "C"]},
        {"what": "seg", "pts": ["B", "C"]},
        {"what": "tick", "pts": ["A", "B", "A", "C"]},
        {"what": "text", "pts": [[1.5, 0]], "label": "3", "side": "down"},
        {"what": "text", "pts": [[4.5, 0]], "label": "3", "side": "down"},
    ],
    "aux": [
        {"what": "seg", "pts": ["A", "D"], "dash": True, "step": 1, "at": 1, "why": "作 AD⊥BC"},
        {
            "what": "text",
            "pts": [[3, 2]],
            "label": "4",
            "side": "right",
            "step": 1,
            "at": 1,
            "why": "标出 AD=4",
        },
    ],
    "facts": ["AB=AC", "BC=6", "AD⊥BC"],
}

GRAPH = {
    "kind": "graph",
    "points": {"A": [1, -4]},
    "draw": [
        {"what": "plot", "expr": "x^2 - 2x - 3", "x0": -2, "x1": 4},
        {"what": "seg", "pts": ["A", [1, 0]], "dash": True},
    ],
}

CIRCUIT = {
    "kind": "circuit",
    "draw": [
        {"what": "part", "name": "battery", "pts": [[0.5, 0], [1.5, 0]]},
        {"what": "part", "name": "ammeter", "pts": [[1, 4], [2, 4]], "label": "A"},
        {"what": "part", "name": "switch", "pts": [[2, 2], [2, 4]]},
        {"what": "part", "name": "lamp", "pts": [[3, 4], [5, 4]]},
        {
            "what": "wire",
            "pts": [[1.5, 0], [6, 0], [6, 4], [5, 4]],
        },
        {"what": "wire", "pts": [[3, 4], [2, 4]]},
        {"what": "wire", "pts": [[1, 4], [0, 4], [0, 0], [0.5, 0]]},
        {"what": "wire", "pts": [[2, 0], [2, 2]]},
    ],
}

FORCES = {
    "kind": "forces",
    "draw": [
        {"what": "part", "name": "body", "pts": [[3, 0.6]], "w": 1.6},
        {"what": "ground", "pts": [[0, 0], [6, 0]]},
    ],
    "aux": [
        {
            "what": "part",
            "name": "force",
            "pts": [[3, 0.6], [3, -0.8]],
            "label": "G",
            "step": 1,
            "why": "画重力",
        },
        {
            "what": "part",
            "name": "force",
            "pts": [[3, 0.6], [3, 2.4]],
            "label": "N",
            "step": 2,
            "why": "画支持力",
        },
    ],
}

OPTICS = {
    "kind": "optics",
    "draw": [
        {"what": "part", "name": "lens", "pts": [[4, 0], [4, 3]]},
        {"what": "part", "name": "focus", "pts": [[2.5, 1.5]], "label": "F"},
        {"what": "part", "name": "focus", "pts": [[5.5, 1.5]], "label": "F"},
    ],
    "aux": [
        {
            "what": "part",
            "name": "ray",
            "pts": [[0, 2.2], [4, 2.2]],
            "step": 1,
            "why": "画入射光线，平行于主光轴",
        },
        {
            "what": "part",
            "name": "ray",
            "pts": [[4, 2.2], [7.5, 0.8]],
            "step": 2,
            "why": "折射光线过另一侧的焦点",
        },
    ],
}

APPARATUS = {
    "kind": "apparatus",
    "draw": [
        {"what": "part", "name": "flask", "pts": [[2, 0]], "w": 1.6, "liquid": 0.4},
        {"what": "part", "name": "stopper", "pts": [[2, 2.72]], "w": 1.3},
        {"what": "part", "name": "tube", "pts": [[2, 2.72], [2, 3.6], [5, 3.6], [5, 1.9]]},
        {"what": "part", "name": "test_tube", "pts": [[5, 0]], "w": 0.8, "liquid": 0.3},
        {"what": "part", "name": "atom", "pts": [[9, 1]], "label": "Na"},
        {"what": "part", "name": "atom", "pts": [[9.9, 1]], "label": "Cl"},
        {"what": "text", "pts": [[5, -0.5]], "label": "NaCl", "side": "down"},
    ],
}

ALL = {
    "geometry": GEOMETRY,
    "graph": GRAPH,
    "circuit": CIRCUIT,
    "forces": FORCES,
    "optics": OPTICS,
    "apparatus": APPARATUS,
}


# 各科先看哪几张样例；没列的学科看几何图。
_BY_SUBJECT = {
    "math": ("geometry", "graph"),
    "physics": ("forces", "circuit"),
    "chemistry": ("apparatus",),
}
_TITLES = {
    "geometry": "几何图（题目图加分两步的辅助线）",
    "graph": "函数图象",
    "circuit": "电路图",
    "forces": "受力图",
    "optics": "光路图",
    "apparatus": "实验装置和微观粒子",
}


def for_subject(subject: str) -> str:
    """给画图员看的样例，一行一张。"""
    chosen = _BY_SUBJECT.get(subject, ("geometry",))
    return "\n\n".join(
        f"{_TITLES[name]}：{dumps(ALL[name], ensure_ascii=False, separators=(',', ':'))}"
        for name in chosen
    )
