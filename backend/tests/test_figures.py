# 作者: Niles Yang，商用必究
"""配图：各种图各画一张；画不出来的时候，报的话是给画图员看的。"""

import math
import re

import pytest

from app.figures import Figure, FigureError, build, render, straighten
from app.figures.examples import ALL, APPARATUS, CIRCUIT, FORCES, GEOMETRY, GRAPH, OPTICS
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
    # 样例里每一步都写了对应解答的第几步（页面上那一步的文字后面摆这一步的图）。
    assert built.ats == [1]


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


# 并排的两个小图形，边长都是 1；整张图宽 10。
ROW = {
    "kind": "geometry",
    "points": {
        "O": [0, 0],
        "A": [-1, 0],
        "B": [0, 1],
        "C": [1, 0],
        "P": [9, 0],
        "Q": [8, 0],
        "R": [9, 1],
        "S": [10, 0],
    },
    "draw": [
        {"what": "seg", "pts": ["O", "A"]},
        {"what": "seg", "pts": ["O", "B"]},
        {"what": "seg", "pts": ["O", "C"]},
        {"what": "seg", "pts": ["P", "Q"]},
        {"what": "seg", "pts": ["P", "R"]},
        {"what": "seg", "pts": ["P", "S"]},
        {"what": "angle", "pts": ["A", "O", "C"], "label": "x"},
    ],
    "facts": ["OA=1", "OB=1", "OC=1"],
}


def arc_radius(built, vertex) -> float:
    """角弧上的点到顶点多远。"""
    arcs = [
        prim
        for prim in built.prims
        if prim.kind == "line"
        and len(prim.pts) > 3
        and all(
            abs(math.dist(point, vertex) - math.dist(prim.pts[0], vertex)) < 1e-6
            for point in prim.pts
        )
    ]
    assert len(arcs) == 1
    return math.dist(arcs[0].pts[0], vertex)


def test_marks_in_a_row_of_small_figures_are_sized_by_the_small_figures():
    """并排画了几个小图形：角弧照一条边大概多长定大小，不照整张图的宽度。照宽度定的话，
    弧线比小图形还大，飘得到处都是（真实模型画三个图形的物理题时出过）。"""
    built = build(Figure(**ROW))
    # 边长 1 的图：角弧的半径是 0.085 × 1.6；照整张图的宽度（10）定会是 0.85，比图还大。
    assert arc_radius(built, (0, 0)) == pytest.approx(0.136, rel=0.01)
    # 只有一个图形、边长和图的大小差不多：照旧按整张图的大小。
    one = {**GEOMETRY, "draw": [*GEOMETRY["draw"], {"what": "angle", "pts": ["B", "A", "C"]}]}
    assert arc_radius(build(Figure(**one)), (3, 4)) == pytest.approx(0.085 * 6, rel=0.01)


def test_a_marked_angle_is_reported_by_its_real_name_with_the_vertex_in_the_middle():
    """angle 的点是 [边上一点, 顶点, 边上另一点]，量出来的角也照这个次序报。验题员就是照着
    这一句判图对不对的：名字报错了，对的图也会被打回重画（真实模型上出过）。"""
    marked = {**GEOMETRY, "draw": [*GEOMETRY["draw"], {"what": "angle", "pts": ["B", "A", "C"]}]}
    built = build(Figure(**marked))
    assert "∠BAC=73.74°" in built.facts  # 顶角；∠ABC 是 53.13°
    assert not any(fact.startswith("∠ABC") for fact in built.facts)


def test_names_that_would_sit_on_top_of_each_other_are_moved_apart():
    """一条线上两个点离得很近，名字会叠在一起：摆字的时候避让一下（上下错开）。
    真实模型画三个图形并排的图时出过。"""
    crowded = {
        "kind": "geometry",
        "points": {"E": [0, 0], "A": [0.04, 0], "C": [3, 0], "B": [1.5, 2]},
        "draw": [
            {"what": "line", "pts": ["E", "C"]},
            {"what": "seg", "pts": ["A", "B"]},
        ],
        "facts": [],
    }
    svg = render(build(Figure(**crowded)))
    spots = {
        name: (float(x), float(y))
        for x, y, name in re.findall(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*>([A-Z])</text>', svg)
    }
    assert set(spots) == {"E", "A", "C", "B"}
    # 两个名字的中心上下至少隔开一个字高，或者左右隔开两个字的宽。
    (ex, ey), (ax, ay) = spots["E"], spots["A"]
    assert abs(ey - ay) >= 18 or abs(ex - ax) >= 16

    # 不挤的图，名字还在原来的位置上（背着图的中心那一边）。
    plain = render(build(Figure(**GEOMETRY)))
    assert re.findall(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*>([A-Z])</text>', plain)


def test_facts_that_do_not_match_the_points_are_refused():
    wrong = {**GEOMETRY, "facts": ["AB=AC", "BC=7", "AD⊥BC"]}
    with pytest.raises(FigureError) as caught:
        build(Figure(**wrong))
    assert "BC=7" in str(caught.value) and "照你给的点算出来" in str(caught.value)


@pytest.mark.parametrize("claim", ["∠AXC=90°", "AB∥CX", "AC⊥XA"])
def test_a_fact_that_names_a_point_the_figure_does_not_have_is_left_out_not_refused(claim):
    """画图员在 facts 里写了个没定义的点：这一条核不了，跳过、记下来，图照画。
    起先是这一步直接崩（页面上一直写着“图正在画”），后来改成整张图作废退回去重画；
    真实模型上高档画的一稿就这样白等了五分钟。"""
    built = build(Figure(**{**GEOMETRY, "facts": [claim]}))
    assert built.unchecked == [claim]


def test_axes_are_drawn_through_the_origin_and_not_twice_on_a_graph():
    """画图员写了坐标轴、没给点（真实模型上出过，程序打回去重画了一稿）：当原点画，不打回。
    函数图象自己已经带一套坐标轴，画图员再写一个就重了（真实模型上出过：图上两根 y 轴、两个原点）：
    那一种不理。"""
    plain = build(Figure(**GRAPH))
    twice = build(Figure(**{**GRAPH, "draw": [{"what": "axes", "pts": ["A"]}, *GRAPH["draw"]]}))
    assert len(twice.prims) == len(plain.prims)
    assert build(Figure(**{**GEOMETRY, "draw": [{"what": "axes"}]})).shown == "坐标轴"


def test_the_origin_of_a_graph_is_labelled_once():
    """函数图象自带的坐标轴在原点标了 O；画图员又写了一个 axes 带着原点 O（真实模型上出过：
    原点旁边两个 O）。O 只标一回，点照画。"""
    built = build(
        Figure(
            **{
                **GRAPH,
                "points": {"O": [0, 0], "A": [1, -4]},
                "draw": [{"what": "axes", "pts": ["O"]}],
            }
        )
    )
    assert [prim.text for prim in built.prims if prim.kind == "text" and prim.text == "O"] == ["O"]
    assert any(prim.kind == "dot" and prim.pts == [(0.0, 0.0)] for prim in built.prims)


def test_an_angle_fact_with_the_wrong_vertex_is_read_with_the_right_one():
    """画图员把角的说法写错了顶点（真实模型上出过：十七条说法里错这一条，整稿被打回重画）：
    换个顶点读正好对得上的，按对得上的算、记下来；怎么读都对不上的照旧算画错。"""
    built = build(Figure(**{**GEOMETRY, "facts": ["∠ABD=90°"]}))
    assert built.reworded == ["∠ABD=90° 应是 ∠ADB=90°"]
    with pytest.raises(FigureError, match="∠ABD=45°"):
        build(Figure(**{**GEOMETRY, "facts": ["∠ABD=45°"]}))
    assert build(Figure(**GEOMETRY)).reworded == []


def test_a_point_set_down_the_wrong_way_round_is_turned_to_match_the_facts():
    """∠AOB 该是 45°：A 在 O 的左边（180°），B 该在 135°，画图员摆成了 45°，夹角成了 135°。
    程序把 B 换个方向试，说法都对得上的那一个就采用，记下改了什么（真实模型上出过好多回）。"""
    wrong = {
        "kind": "geometry",
        "points": {"O": [0, 0], "A": [-2, 0], "B": {"polar": ["O", 3, 45]}, "C": [2, 0]},
        "draw": [{"what": "seg", "pts": ["O", "A"]}, {"what": "seg", "pts": ["O", "B"]}],
        "facts": ["∠AOB=45°", "OA=2"],
    }
    with pytest.raises(FigureError, match="照你给的点算出来是 135°"):
        build(Figure(**wrong))
    fixed = straighten(Figure(**wrong))
    assert fixed is not None
    program, turned = fixed
    assert turned == ["B 从距离 3、角 45°改成距离 3、角 135°"]
    build(program)  # 摆正了，画得出来
    # 怎么换方向都对不上的（长度就不对），不乱动。
    assert straighten(Figure(**{**wrong, "facts": ["∠AOB=45°", "OB=9"]})) is None


# 距离和角度写反了：本意 A 在 180° 方向、离 O 三格，B 在 135° 方向、离 O 两格，C 在 O 的正东。
# 格式规定 [O, 距离, 角]，这里写成了 [O, 角, 距离]（真实模型上 glm-5.4、glm-5.3-flash 都出过）。
SWAPPED = {
    "kind": "geometry",
    "points": {
        "O": [0, 0],
        "A": {"polar": ["O", 180, 3]},
        "B": {"polar": ["O", 135, 2]},
        "C": {"polar": ["O", 0, 3.6]},
    },
    "draw": [
        {"what": "seg", "pts": ["O", "A"]},
        {"what": "seg", "pts": ["O", "B"]},
        {"what": "seg", "pts": ["O", "C"]},
        {"what": "angle", "pts": ["A", "O", "C"]},
    ],
    "facts": ["∠AOB=45°", "∠BOC=135°", "OA=3", "OC=3.6"],
}


def test_distances_and_angles_written_the_wrong_way_round_are_swapped_back():
    """整稿的 polar 都把距离和角度写反了：照字面读，C 的距离是 0，和 O 重合，图都画不出来。
    程序把距离和角度整个对调再试，说法都对得上就用对调以后的。"""
    with pytest.raises(FigureError, match="有两个点是同一个点"):
        build(Figure(**SWAPPED))
    fixed = straighten(Figure(**SWAPPED))
    assert fixed is not None
    program, turned = fixed
    assert turned == ["距离和角度写反了，对调了：A、B、C"]
    build(program)  # 对调以后画得出来

    # 只有 B 一个写反了（其余的都对；本意 B 在 45° 方向、离 O 两格）：对调的只有它。
    one = {
        **SWAPPED,
        "points": {"O": [0, 0], "A": [-3, 0], "B": {"polar": ["O", 45, 2]}, "C": [3.6, 0]},
        "facts": ["∠AOB=135°", "∠BOC=45°", "OB=2"],
    }
    with pytest.raises(FigureError, match="∠AOB=135°"):
        build(Figure(**one))
    fixed = straighten(Figure(**one))
    assert fixed is not None
    program, turned = fixed
    assert turned == ["距离和角度写反了，对调了：B"]
    build(program)

    # 对调了也对不上的（B 的长度真的不对），不乱动。
    assert straighten(Figure(**{**one, "facts": ["∠AOB=135°", "∠BOC=45°", "OB=9"]})) is None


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
