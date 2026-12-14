"""配图：各种图各画一张；画不出来的时候，报的话是给画图员看的。"""

import re

import pytest

from app.figures import Figure, FigureError, build, render
from app.figures.examples import ALL, APPARATUS, CIRCUIT, FORCES, GEOMETRY, OPTICS
from app.figures.prims import AUX, WATER
from app.figures.svg import OLD


def box(svg: str) -> str:
    found = re.search(r'viewBox="([^"]+)"', svg)
    assert found
    return found.group(1)


def test_geometry_draws_what_was_said_and_checks_the_lengths():
    built = build(Figure(**GEOMETRY))
    assert {"AB=5", "AC=5", "BC=6"} <= set(built.facts)
    assert built.steps == ["作 AD⊥BC；标出 AD=4"]  # 一样东西一句，同一步的并在一行
    assert "线段AB" in built.shown
    svg = render(built)
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    # 解答里加上的线是另一种颜色；D 点的名字也在。
    assert AUX in svg and ">D</text>" in svg


def test_solution_figure_shows_the_auxiliary_lines_step_by_step_without_jumping():
    built = build(Figure(**GEOMETRY))
    question, first, whole = render(built, upto=0), render(built, upto=1), render(built)
    assert box(question) == box(first) == box(whole)  # 图框不变，图不会跳
    assert AUX not in question and ">D</text>" not in question
    assert AUX in first and ">D</text>" in first
    assert "4</text>" in whole and "4</text>" not in question  # 第二步才标的数
    assert "3</text>" in question  # 题目图里就有的数
    # 画法没写每一步对应解答的第几步。
    assert built.ats == [None]


# 两步的解答图，画图员写了每一步对应解答的第几步：第一步在第 1 步后面看，第二步在第 2 步后面看。
TWO_STEPS = {
    **GEOMETRY,
    "points": {**GEOMETRY["points"], "E": {"mid": ["A", "B"]}},
    "aux": [
        {"what": "seg", "pts": ["A", "D"], "dash": True, "step": 1, "why": "作 AD⊥BC", "at": 1},
        {"what": "seg", "pts": ["D", "E"], "step": 2, "why": "连结 DE", "at": 2},
    ],
}


def test_the_lines_added_by_this_step_stand_out_from_earlier_ones():
    built = build(Figure(**TWO_STEPS))
    assert built.steps == ["作 AD⊥BC", "连结 DE"] and built.ats == [1, 2]
    first, second, whole = render(built, upto=1), render(built, upto=2), render(built)
    bold, plain = 'stroke="#b03a2e" stroke-width="2.6"', f'stroke="{OLD}" stroke-width="2.0"'
    # 画到第一步：刚加的线深红、粗。画到第二步：第二步的深红、粗，第一步的淡下去。
    assert bold in first and OLD not in first and ">E</text>" not in first
    assert bold in second and plain in second and ">E</text>" in second
    # 完整的图不分先后，加的线都一样。
    assert AUX in whole and OLD not in whole and bold not in whole
    # 名字叫 solution-9、实际只有两步的：最后一步就是刚加的。
    assert bold in render(built, upto=9) and OLD in render(built, upto=9)


def test_facts_that_do_not_match_the_points_are_refused():
    wrong = {**GEOMETRY, "facts": ["AB=AC", "BC=7", "AD⊥BC"]}
    with pytest.raises(FigureError) as caught:
        build(Figure(**wrong))
    assert "BC=7" in str(caught.value) and "照你给的点算出来" in str(caught.value)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"points": {"A": [0, 0]}}, "没定义的点 B"),
        ({"points": {"A": {"foot": ["B", "C", "D"]}}}, "没定义的点 B"),
        ({"draw": [{"what": "seg", "pts": ["A", [1, 2, 3]]}]}, "[x, y]"),
        ({"draw": [{"what": "part", "name": "rocket", "pts": [[0, 0], [1, 1]]}]}, "rocket"),
        ({"draw": [], "aux": []}, "图里没有东西"),
        ({"facts": ["AB=AC", "∠ABC=60°"]}, "∠ABC=60°"),
    ],
)
def test_what_cannot_be_drawn_is_said_in_words(change, words):
    with pytest.raises(FigureError) as caught:
        build(Figure(**{**GEOMETRY, **change}))
    assert words in str(caught.value)


def test_parallel_lines_have_no_crossing():
    points = {"A": [0, 0], "B": [1, 0], "C": [0, 1], "D": {"cross": ["C", [1, 1], "A", "B"]}}
    with pytest.raises(FigureError, match="平行"):
        build(Figure(kind="geometry", points=points, draw=[{"what": "seg", "pts": ["A", "D"]}]))


def test_graph_has_axes_and_only_safe_formulas():
    built = build(Figure(**ALL["graph"]))
    svg = render(built)
    assert ">x</text>" in svg and ">y</text>" in svg and ">O</text>" in svg and ">A</text>" in svg
    for bad in ("__import__('os').system('x')", "open('x')", "y^2", "x…"):
        with pytest.raises(FigureError):
            build(Figure(kind="graph", draw=[{"what": "plot", "expr": bad, "x0": -1, "x1": 1}]))


def test_circuit_symbols_and_junction_dots():
    svg = render(build(Figure(**CIRCUIT)))
    assert ">A</text>" in svg and svg.count('r="3.1"') == 2  # 电流表；两个分叉的点
    with pytest.raises(FigureError, match="横平竖直"):
        build(Figure(kind="circuit", draw=[{"what": "wire", "pts": [[0, 0], [1, 1]]}]))


def test_forces_appear_with_their_steps():
    built = build(Figure(**FORCES))
    assert built.steps == ["画重力", "画支持力"]
    assert ">G</text>" in render(built, upto=1) and ">N</text>" not in render(built, upto=1)
    assert ">N</text>" in render(built)


def test_optics_has_arrowheads_and_labels():
    svg = render(build(Figure(**OPTICS)))
    assert svg.count(">F</text>") == 2
    assert svg.count("<polygon") == 4  # 透镜两头的箭头，两条光线各一个


def test_apparatus_has_liquid_and_atoms():
    svg = render(build(Figure(**APPARATUS)))
    assert WATER in svg and ">Na</text>" in svg and ">Cl</text>" in svg


def test_text_is_escaped_and_subscripts_are_small():
    figure = Figure(
        kind="apparatus",
        draw=[
            {"what": "seg", "pts": [[0, 0], [1, 1]]},
            {"what": "text", "pts": [[0, 0]], "label": 'H_{2}O <a> & "x"'},
        ],
    )
    svg = render(build(figure))
    assert "H<tspan" in svg and '&lt;a&gt; &amp; "x"' in svg and "<a>" not in svg


def test_broken_numbers_do_not_pass():
    figure = Figure(
        kind="geometry",
        points={"A": [1e12, 0], "B": [-1e12, 0]},
        draw=[{"what": "seg", "pts": ["A", "B"]}],
    )
    with pytest.raises(FigureError, match="大到画不出来"):
        render(build(figure))
