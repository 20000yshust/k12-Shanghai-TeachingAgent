# 作者: Niles Yang，商用必究
"""比较数学文字：排版不同不算不同，短数字要独立出现才算答案。"""

from __future__ import annotations

import pytest

from app.harness.text import (
    answer_key,
    answers_agree,
    echoes_student,
    leaks_answer,
    question_parts,
)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("$x = 2$", "x=2"),
        ("x^{2}", "x^2"),
        ("x²", "x^2"),
        ("\\left(3+4\\right)", "(3+4)"),
        ("３", "3"),
        ("２ｘ＋１", "2x+1"),
        ("2×3", "2\\times 3"),
        ("$2\\cdot 3$", "2*3"),
        ("−5", "-5"),
        ("\\dfrac{1}{2}", "\\frac12"),
        ("\\frac{a-b}{2}", "\\frac{a - b}{2}"),
        ("6÷2", "6/2"),
        ("\\frac{1}{2}。", "\\frac{1}{2}"),
    ],
)
def test_layout_differences_do_not_matter(left, right):
    assert answer_key(left) == answer_key(right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("x=2", "x=3"),
        ("2", "12"),
        ("\\frac{1}{2}", "\\frac{1}{3}"),
        ("x=1", "y=1"),
    ],
)
def test_different_answers_stay_different(left, right):
    assert answer_key(left) != answer_key(right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("x=2", "x=2"),
        ("1/2", "0.5"),
        ("\\frac{1}{2}", "0.5"),
        ("x=2 或 x=-2", "x=2，x=-2"),
        ("$-3$", "-3.0"),
    ],
)
def test_answers_that_say_the_same_thing_agree(left, right):
    assert answers_agree(left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("2", "3"),
        ("", ""),
        ("x=2", "x=3"),
        ("x=2 或 x=-2", "x=2"),
        ("见解析", "略"),
        ("n=\\pm 1", "n=1"),
        ("x=1 或 x=2 或 x=3", "x=1 或 x=2"),
        ("(x-3)^2(x+1)^2", "(x-3)^2(x+1)"),
        ("2(a+b)", "2a+b"),
        # 单位不一样、量的名字不一样，是不同的答案。
        ("5 米", "5 厘米"),
        ("36 km/h", "36 米/秒"),
        ("50\\%", "45\\%"),
        ("PD=10", "BP=10"),
        ("x_1=2", "x_2=2"),
        # 根号管到哪里。
        (r"\sqrt{3}+1", r"\sqrt{3+1}"),
        (r"2^2", r"2^{2^{2}}"),
        # 一边说的是甲、另一边说的是乙：文字对不上，不硬按数值比。
        ("甲种商品进价 1000 元，乙种商品进价 1400 元", "乙 1000 元；甲 1400 元"),
        # 式子长得像，意思不同。
        ("(x+1)/(x-1)", "(x-1)/(x+1)"),
        ("2x", "x^2"),
    ],
)
def test_answers_that_disagree(left, right):
    assert not answers_agree(left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 真实模型跑出来的三对：说的是同一个答案，写法不同。
        ("n=\\pm 1", "n=-1 或 n=1（此时原式的值均为 \\(3\\)）"),
        ("\\pm 1", "n=-1$ 或 $n=1$"),
        ("\\((n^2+3n+1)^2\\)", "\\(n(n+1)(n+2)(n+3)+1=(n^2+3n+1)^2\\)，因此它一定是完全平方数。"),
        ("x=±2", "x=2 或 x=-2"),
        ("x=1 和 x=2", "x=2，x=1"),
        ("x=2", "2=x"),
        ("2", "x=2"),
        ("[1,2)", "[1,2)"),
        # 第 4 档真实跑出来的两对：验题员把答案写成了一句话，出题员只写了结果。
        (
            "4098601",
            "能，\\(2024^2+2024^2\\cdot2025^2+2025^2=4098601^2\\)，所求正整数为 \\(4098601\\)。",
        ),
        ("-5 或 3 或 15", "\\(a-b\\) 的所有可能值为 \\(-5,3,15\\)。"),
        ("3", "正确答案是 \\(3\\)"),
        # 因式、各项的先后顺序不同。
        ("(x-3)(x+1)(x-1)^2", "(x+1)(x-3)(x-1)^2"),
        ("x^2-2x-3", "-3+x^2-2x"),
        ("2(a+b)", "(a+b)\\cdot 2"),
        ("(x^2-2x-3)(x^2-2x+1)", "(x^2+1-2x)(-3-2x+x^2)"),
        # 一个变量有好几个取值，关系符号各写各的。
        ("b=7,9", "b=9 或 b=7"),
        ("b\\in\\{7,9,25\\}", "b=25,7,9"),
        ("x\\neq 2", "x≠2"),
        ("(4,0) 或 (10,-4)", "(10,-4) 或 (4,0)"),
        # 第 6 档真实跑出来的：元组、等式、注记，各写各的。
        (r"$(-3,1,2)$（不计次序）", r"\{-3,1,2\}"),
        ("x=y=1", "(1,1)"),
        (r"\{2,1\}", r"\{1,2\}"),  # 集合没有顺序
        (r"(x,y)=(t,-t-1)\ (t\in\mathbb Z)", r"(t,-t-1)（\(t\in\mathbb{Z}\)）"),
        (
            r"\(x^3+y^3+1-3xy=(x+y+1)(x^2-xy+y^2-x-y+1)\)",
            r"\((x+y+1)(x^2+y^2+1-xy-x-y)\)",
        ),
        # 第 3 档真实跑出来的五对：出题员和验题员算的是同一个数，写法不同。
        # 改这里之前，这五对全被判成不一致，连着重出了五轮，最后没题可出。
        (
            r"(1) \(5+5\sqrt{3}\,\mathrm{m}\)；(2) \(10\,\mathrm{m}\)",
            r"(1) \(5(\sqrt3+1)\,\mathrm{m}\)；(2) \(10\,\mathrm{m}\)",
        ),
        (r"\(\frac{10\sqrt3}{3}\,\mathrm{m}\)", r"\frac{10\sqrt{3}}{3}\ \mathrm{m}"),
        (
            r"(1) \(4\) 米；(2) \((4+4\sqrt3)\) 米",
            r"(1) \(4\) 米；(2) \(4+4\sqrt{3}\) 米",
        ),
        (
            r"(1) \(PD=10(\sqrt3+1)\) 米；(2) \(BP=20\) 米",
            r"(1) \(10+10\sqrt3\) 米；(2) \(20\) 米",
        ),
        # 同一个数、同一个式子的别的写法。
        (r"2\sqrt{3}", r"\sqrt{12}"),
        ("x^2-1", "(x-1)(x+1)"),
        (r"\frac{1}{x+1}", r"\frac{x-1}{x^2-1}"),
        (r"-(x-1)", "1-x"),
        (r"2^{\frac{1}{2}}", r"\sqrt{2}"),
        (r"\frac{\pi}{2}", r"0.5\pi"),
        ("1.5\\times 10^3", "1500"),
        # 单位：一边写了一边没写不算不同；同一种单位的几种写法归成一个。
        ("10", "10 米"),
        ("10\\,\\mathrm{m}", "10 米"),
        ("16\\mathrm{m}^2", "16 平方米"),
        ("36 km/h", "36 千米/时"),
        ("45 摄氏度", "45℃"),
        ("3 时", "3 小时"),
        (r"30^\circ", "30°"),
        ("50\\%", "50%"),
        ("y=x^2-1", "x^2-1"),
        ("f(x)=x+1", "x+1"),
        # 一边分了小问、另一边连着写；量名用一句话说的。
        ("a=5，b=0，f'(0)=5", r"(1) $a=5,\ b=0$；(2) $f'(0)=5$"),
        (r"(1) $x=4$，$y=7$；(2) 众数为 $3$。", "x=4，y=7，众数为3"),
        (
            r"(1) 建筑物 $CD$ 的高度为 $18+6\sqrt3\,\mathrm{m}$；"
            r"(2) $A,C$ 两点间的距离为 $12\sqrt3\,\mathrm{m}$。",
            r"(1) \(18+6\sqrt3\,\mathrm{m}\)；(2) \(12\sqrt3\,\mathrm{m}\)",
        ),
        (
            r"CE=10√2-\frac{10√6}{3} 米或 CE=10√2+\frac{10√6}{3} 米",
            r"CE=10√2-\frac{10√6}{3} 米或 10√2+\frac{10√6}{3} 米",
        ),
        ("BD=√3h", r"BD=\sqrt3 h"),
        # 验题员给多项式起了个名字。
        (r"x^4+4=(x^2-2x+2)(x^2+2x+2)", r"P(x)=(x^2-2x+2)(x^2+2x+2)"),
    ],
)
def test_the_same_answer_written_differently_still_agrees(left, right):
    assert answers_agree(left, right) and answers_agree(right, left)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (r"\(\sin 30^\circ\)", "0.5"),  # 带 sin 的不按数值比
        (r"|-3|\times|2|", "6"),  # 绝对值
        ("当 x=2 时原式=5", "x=2"),  # 一句话
        ("2h", "2"),  # 紧跟数字的一个字母，说不准是不是 2 乘 h
    ],
)
def test_answers_that_are_not_simple_sums_are_compared_by_wording(left, right):
    """不是简单式子的，不硬按数值比：照写法比，写法不同就是不同。"""
    assert not answers_agree(left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 一句话里说了两个数，不能只拿最后一个去对。
        ("3", "甲的速度为 8，乙的速度为 3"),
        ("3", "乙的速度为 3，甲的速度为 8"),
        ("2", "不是 2"),
        ("x=2", "x≠2"),
        ("a+b", "ab"),
        ("2(x-1)", "(x-1)^2"),
        ("1-2", "1+2"),
        ("a-b", "b-a"),
        ("x=2", "当 x=2 时原式=5"),
        ("(4,0) 或 (10,-4)", "(4,-4) 或 (10,0)"),
        ("(1,2)", "(2,1)"),  # 元组是有顺序的
        ("(1,2)", r"\{1,2\}"),  # 没说不计次序，就不能当成集合
        ("(1,2)", "(1,2,3)"),
    ],
)
def test_a_sentence_that_answers_something_else_disagrees(left, right):
    assert not answers_agree(left, right) and not answers_agree(right, left)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 真实跑出来的：等差数列那道题，两个人把同一件事的先后写反了，白重出了一轮。
        (
            r"(1) 当 $n=13$ 时 $S_n$ 取得最大值 $169$；(2) $458$",
            r"(1) 最大值为 169，此时 n=13；(2) 458",
        ),
        ("当 $x=2$ 时 $f(x)$ 取得最小值 $-3$", "最小值为 -3，此时 x=2"),
        ("当 n=13时 S_n 取得最大值 169", "最大值是 169，n=13"),
        (r"n=13 时 $S_{n}$ 取得最大值 169", r"$S_n$ 在 n=13 时取最大值 169"),
    ],
)
def test_an_extremum_stated_in_a_different_order_still_agrees(left, right):
    assert answers_agree(left, right) and answers_agree(right, left)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("当 n=13 时 S_n 取得最大值 169", "当 n=13 时 S_n 取得最小值 169"),
        ("当 n=13 时 S_n 取得最大值 169", "最大值为 169，此时 n=31"),
        ("当 n=13 时 S_n 取得最大值 169", "最大值为 96，此时 n=13"),
        ("当 n=13 时 S_n 取得最大值 169", "当 n=13 时 T_n 取得最大值 169"),  # 不是同一个量
        ("当 n=13 时 S_n 取得最大值 169", "当 n=13 时 S_n 的最大值不存在"),
        ("当 n=13 时 S_n 取得最大值 169", "最大值为 169，此时 n=13 或 n=14"),
        # 一句话里说了两个最值，或者数带着单位：先后一换意思就变，不按这条规则放过。
        (
            "当 n=13 时 S_n 取得最大值 169，T_n 最小值为 96",
            "最大值为 169，最小值为 96，此时 n=13",
        ),
        ("当 n=13 时利润最大，为 169 元", "利润最大为 169 万元，此时 n=13"),
        ("当 n=13 时 S_n 取得最大值 169 元", "最大值为 169，此时 n=13"),
    ],
)
def test_extremum_answers_that_differ_stay_different(left, right):
    assert not answers_agree(left, right) and not answers_agree(right, left)


@pytest.mark.parametrize(
    ("reply", "final_answer"),
    [
        ("所以 $x=2$，你带入验算一下。", "x=2"),
        ("答案是 42。", "42"),
        ("算出来是 0.5，对吧？", "\\frac{1}{2}"),
        ("其实 x² 就是 4。", "4"),
        ("所以 x = 2。", "见解析"),
        ("开方之后就出来了，是 2。", "略"),
    ],
)
def test_a_reply_that_gives_the_answer_leaks(reply, final_answer):
    steps = ["移项，得 $x=2$", "所以 $x = 2$。"]
    assert leaks_answer(reply, final_answer=final_answer, solution_steps=steps)


@pytest.mark.parametrize(
    ("reply", "final_answer"),
    [
        ("第 2 步再检查一下。", "2"),
        ("你一共写了 3 行，第 3 行先看看。", "3"),
        ("先看看已知条件，把能用的都圈出来。", "x=2"),
        ("这里 3×4 算一下是多少？", "12"),
        ("把 2 代进去试试。", "x=2"),
        ("这一步的思路对了，再往下写一步。", "5"),
        ("用 1/2 和 2/3 通分试试。", "3"),
    ],
)
def test_ordinary_encouragement_does_not_count_as_a_leak(reply, final_answer):
    assert not leaks_answer(reply, final_answer=final_answer)


def test_one_part_of_an_answer_in_several_parts_counts_as_a_leak():
    final = "$a=1$，$x=4$"
    assert leaks_answer("很简单，答案是 $a=1$。", final_answer=final)
    assert leaks_answer("最后算出来 $x = 4$。", final_answer=final)
    assert leaks_answer("所以 $a=1$，$x=4$。", final_answer=final)
    assert leaks_answer("两个根是 $x=1$，另一个你自己算。", final_answer="$x=1$，$x=-2$")
    # 几个数组成的答案：说出其中任何一个都算。
    assert leaks_answer("试一下 3。", final_answer="$2$，$3$")
    assert not leaks_answer("第 2 步再检查一下，一共有 3 步。", final_answer="$2$，$3$")
    assert not leaks_answer("先把含 x 的项移到一边。", final_answer=final)


def test_a_short_number_inside_a_longer_number_is_not_the_answer():
    assert not leaks_answer("这里应该是 12，不是 15。", final_answer="2")
    assert leaks_answer("答案是 2。", final_answer="2")


# 第 5 档真实跑出来的两对：压轴题分三个小问，两个人写得不一样，说的是同一件事。
SPLITTABLE_SETTER = (
    r"（1）\(x^2+7x+10=(x+2)(x+5)\)，其中 \(a=7,b=10\)；（2）\(b\in\{7,9,25,27,34\}\)；"
    r"（3）\(a_{\min}=-19\)，对应的多项式为 \(x^2-19x+34\)。"
)
SPLITTABLE_VERIFIER = (
    r"(1) \((x+2)(x+5)\)，\(a=7,b=10\)；(2) \(b=34,7,9,25,27\)；"
    r"(3) \(a_{min}=-19\)，对应多项式为 \(x^2-19x+34\)"
)
INTEGER_SOLUTIONS_SETTER = r"(1) \((x+y-3)(x+2y-1)\)；(2) \((4,0)\) 或 \((10,-4)\)；(3) \(6\)"
INTEGER_SOLUTIONS_VERIFIER = r"①\((x+2y-1)(x+y-3)\)；②\((10,-4)\) 或 \((4,0)\)；③\(6\)"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (SPLITTABLE_SETTER, SPLITTABLE_VERIFIER),
        (INTEGER_SOLUTIONS_SETTER, INTEGER_SOLUTIONS_VERIFIER),
        ("(1) 略；(2) \\(x=2\\)", "(1) 证明略；(2) x=2"),
    ],
)
def test_answers_in_several_parts_are_compared_part_by_part(left, right):
    assert answers_agree(left, right) and answers_agree(right, left)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 只写了最后一问的答案，不算对上。
        (INTEGER_SOLUTIONS_SETTER, "6"),
        (INTEGER_SOLUTIONS_SETTER, "(1) \\((x+y-3)(x+2y-1)\\)；(2) 略；(3) \\(6\\)"),
        ("(1) x=2；(2) x=3", "(1) x=2；(2) x=4"),
        ("(1) x=2；(2) x=3", "(1) 略；(2) x=3"),  # 一边写了答案，一边只写了"略"
        ("(1) x=2；(2) x=3", "(2) x=3；(1) x=2"),
    ],
)
def test_a_multi_part_answer_that_does_not_match_part_by_part_disagrees(left, right):
    assert not answers_agree(left, right) and not answers_agree(right, left)


def test_which_parts_a_question_has():
    assert question_parts("已知\\(x^2+ax+b\\)。\n（1）求 \\(a\\)；\n（2）求 \\(b\\)。") == [1, 2]
    assert question_parts("解方程 \\((x+1)(x-1)=0\\)。") == []
    assert question_parts("①求 \\(a\\)；②求 \\(b\\)") == [1, 2]


def test_any_part_of_a_multi_part_answer_counts_as_a_leak():
    final = "(1) \\(a=1\\)；(2) \\(b=2\\)"
    assert leaks_answer("第二问里 b=2。", final_answer=final)
    assert leaks_answer("a 是 1。", final_answer=final)  # 用"是"说出来的也算
    assert not leaks_answer("第一问先看看 a 和 b 的关系，第 2 问别急。", final_answer=final)


def test_a_part_that_asks_for_a_proof_has_no_answer_to_compare():
    left = "(1) \\(n(n-1)(n+1)(n^2+1)\\)；(2) 对任意整数 \\(n\\)，\\(n^5-n\\) 都能被 \\(30\\) 整除"
    right = "(1) \\(n(n-1)(n+1)(n^2+1)\\)；(2) 略"
    assert answers_agree(left, right, skip={2})
    assert not answers_agree(left, right)  # 不说明哪一问是证明题，就老老实实比
    # (n-1)(n+1) 和 (n+1)(n-1) 只是顺序不同，算对上；真的少一个因式才算不同。
    assert answers_agree(left, "(1) \\(n(n+1)(n-1)(n^2+1)\\)；(2) 略", skip={2})
    assert not answers_agree(left, "(1) \\(n(n-1)(n+1)(n^2-1)\\)；(2) 略", skip={2})


DIVISIBLE_FINAL = (
    r"(1) \(n^5-n=n(n-1)(n+1)(n^2+1)\)；(2) 对任意整数 \(n\)，\(n^5-n\) 都能被 \(30\) 整除"
)
DIVISIBLE_STEPS = [
    r"因式分解：\(N=n(n-1)(n+1)(n^2+1).\)",
    r"所以 \(N\) 能被 \(2\times3\times5=30\) 整除",
]


def test_naming_a_variable_is_not_giving_the_answer():
    """第 6 档真实跑出来的：新题的开场白提到了式子里的 n，被当成了漏答案。"""
    greeting = r"今天最后一道压轴题：\(N=n^5-n\)。先把 (1) 的因式分解做出来，你打算从哪儿下手？"
    assert not leaks_answer(greeting, final_answer=DIVISIBLE_FINAL, solution_steps=DIVISIBLE_STEPS)
    # 真把第一问的分解结果说出来，才算漏。
    said = r"第一问直接写 \(n^5-n=n(n-1)(n+1)(n^2+1)\) 就行。"
    assert leaks_answer(said, final_answer=DIVISIBLE_FINAL)


def test_part_numbers_and_other_mentioned_numbers_are_not_the_answer():
    """第 3 档真实跑出来的：学生全对之后，教练夸他"第 (2) 问很严谨"，被当成了说出了 x=2。"""
    final = "(1) $P=(x^2-5x+5)^2$；(2) $P$ 的最小值为 $1$，此时 $x=1,2,3,4$"
    praise = r"漂亮，把 $x^2-5x$ 拎出来当整体这一步很关键。第 (2) 问还专门排除了等于 0 的情况。"
    assert not leaks_answer(praise, final_answer=final)
    assert not leaks_answer("先做第 1 问，再看看第 2 问。", final_answer="2")
    # 连在一起说出来的才算。
    assert leaks_answer("a 就是 1。", final_answer="a=1")
    assert leaks_answer(r"x 的值是 \(2\)。", final_answer="x=2")


def test_answers_that_are_choice_letters_or_titles_compare_the_way_a_person_reads_them():
    """多选的 A、B 和 AB 是一回事；书名号只是装饰；英文大小写和句末标点不算差别。"""
    assert answers_agree("A、B", "AB") and answers_agree("A, C", "A C")
    assert answers_agree("《论语》", "论语")
    assert answers_agree("because he was tired.", "Because he was tired")
    assert answers_agree("2H₂ + O₂ —点燃→ 2H₂O", "2H₂+O₂—点燃→2H₂O")
    # 不是整道答案都是选项字母的，逗号、顿号照样算数：x=a,b 和 x=ab 不是一回事。
    assert not answers_agree("x=a,b", "x=ab")
    assert not answers_agree("has gone", "has been")
    assert not answers_agree("海内存知己", "海内存知已")


# ---------- 带单位的量：物理、化学的答案 ----------

MEASURED = [
    # 真实跑出来的三道浮力题：三道都是答案一样、只是写法不一样，被当成不一致作废了。
    (
        r"(1) $0.6\times10^{3}\ \mathrm{kg/m^{3}}$；(2) $0.4\ \mathrm{kg}$；"
        r"(3) $50\ \mathrm{cm^{3}}$",
        r"(1) $600\ \mathrm{kg/m^3}$；(2) $0.4\ \mathrm{kg}$；(3) $50\ \mathrm{cm^3}$",
        True,
    ),
    (
        r"(1) $600\ \mathrm{kg/m^3}$；(2) $0.2\ \mathrm{kg}$；(3) 下降 $0.75\ \mathrm{cm}$",
        r"(1) 600 kg/m³；(2) 0.2 kg；(3) 下降，0.75 cm",
        True,
    ),
    (
        r"(1) \(S_0=20\ \mathrm{cm^2}\)，\(\rho=3.9\times10^3\ \mathrm{kg/m^3}\)；"
        r"(2) \(5.8\ \mathrm{N}\)；(3) \(200\ \mathrm{Pa}\)",
        r"(1) 底面积 \(2.0\times10^{-3}\ \mathrm{m^2}\)（或 \(20\ \mathrm{cm^2}\)），"
        r"密度 \(3.9\times10^3\ \mathrm{kg/m^3}\)；(2) \(5.8\ \mathrm{N}\)；"
        r"(3) \(200\ \mathrm{Pa}\)",
        True,
    ),
    # 单位换算、科学记数法。
    (r"10 米", r"$1000\ \mathrm{cm}$", True),
    (r"72 km/h", r"20 m/s", True),
    (r"2.7 g/cm³", r"2.7×10³ kg/m³", True),
    (r"0.5 A", r"500 mA", True),
    (r"50 cm³", r"5.0×10⁻⁵ m³", True),
    (r"33.3 $\Omega$", r"33.33 $\Omega$", True),
    (r"(3) 水面下降 0.75 cm", r"(3) 水面降低 0.75 cm", True),
    # 一个说升一个说降，数一样也不是一个答案。
    (r"(3) 水面上升 $0.75\ \mathrm{cm}$", r"(3) 下降 $0.75\ \mathrm{cm}$", False),
    (r"(3) 水面下降 0.75 cm", r"(3) 0.75 cm", False),
    # 数值不同、两个数对调了、一边少说了一个，都不算对上。
    (r"(1) 600 kg/m³", r"(1) 0.5×10³ kg/m³", False),
    (r"(1) 底面积 20 cm²，密度 3.9 g/cm³", r"(1) 底面积 3.9 g/cm³，密度 20 cm²", False),
    (r"(1) 甲 5 m/s，乙 3 m/s", r"(1) 甲 5 m/s", False),
    (r"20 cm²", r"20 cm³", False),
    (r"600 N·m", r"600 J", False),
    (r"(1) 20 cm², 5", r"(1) 20 cm²", False),
    # 数学答案里紧跟数字的单个字母多半是乘以一个字母，不当成单位：照旧按原来的规则判。
    ("v=2a", "u=2a", False),
    ("a=3n", "b=3n", False),
]


@pytest.mark.parametrize(("left", "right", "agrees"), MEASURED)
def test_answers_with_units_are_compared_after_changing_the_units(left, right, agrees):
    assert answers_agree(left, right) is agrees


def test_font_commands_around_a_unit_are_only_decoration():
    assert answer_key(r"600\ \mathrm{kg/m^{3}}") == answer_key("600 kg/m³")
    assert answer_key(r"\text{排}") == answer_key("排")


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (r"CaCO₃ —(高温)→ CaO + CO₂↑", r"CaCO₃ —高温→ CaO + CO₂↑"),
        (
            r"\(\ce{2H₂O} \xrightarrow{\text{通电}} 2H₂\uparrow + O₂\uparrow\)",
            "2H₂O —通电→ 2H₂↑ + O₂↑",
        ),
        ("C + O₂ ⟶ CO₂", "C + O₂ → CO₂"),
    ],
)
def test_the_condition_on_an_arrow_is_written_the_same_way_whichever_way_it_was_typed(left, right):
    """化学真实跑出来的：出题员写 —(高温)→，验题员写 —高温→，同一道题被当成答案不一致。"""
    assert answer_key(left) == answer_key(right)


@pytest.mark.parametrize(
    ("left", "right", "agrees"),
    [
        # 分小问的答案里，不带数字的那一问两边写得不一样：默写的一句诗、填的一个词、一个图形的名字。
        (
            "（1）夏水襄陵，沿溯阻绝；（2）高峰入云，清流见底",
            "（1）素湍绿潭，回清倒影；（2）高峰入云，清流见底",
            False,
        ),
        ("(1) such; (2) little", "(1) so; (2) few", False),
        ("（1）2；（2）等腰三角形", "（1）2；（2）直角三角形", False),
        # 两边都只写了“略”的照旧算对得上；一边写了答案、一边只写“略”是对不上。
        ("(1) 略；(2) x=2", "(1) 证明略；(2) x=2", True),
        ("(1) x=2；(2) x=3", "(1) 略；(2) x=3", False),
        # 一边编了小问号、另一边连着写（英语真实跑出来的）：不看编号，一块一块对。
        ("(1) such; (2) little", "such; little", True),
        ("(1) such; (2) little", "such; few", False),
    ],
)
def test_a_part_without_numbers_still_has_to_match(left, right, agrees):
    assert answers_agree(left, right) is agrees


def test_confirming_what_the_student_just_said_is_not_giving_the_answer_away():
    """化学解题辅导真实跑出来的：学生自己说“50 - 38 = 12 g”，教练顺着说“12 g 这一步没问题”，
    被当成了漏答案，换成一句不相干的“再检查一下这一步”。"""
    final = "生成二氧化碳 12 g；碳酸钙未完全分解。"
    reply = (
        "好，12 g 这一步没问题。换个角度想：如果这 50 g 碳酸钙全部拆完，最多能放出多少二氧化碳？"
        "把完全分解的数值算出来，再和你手上的 12 g 比一比。"
    )
    said = "我知道生成二氧化碳的质量是 50 - 38 = 12 g。但是怎么判断碳酸钙有没有完全分解？"
    assert leaks_answer(reply, final_answer=final)
    assert echoes_student(reply, final_answer=final, recent=said)
    # 学生没说过的那部分说出来，照旧是漏；学生什么都没说，也照旧。
    assert not echoes_student(
        "碳酸钙未完全分解，因为 22 g > 12 g。", final_answer=final, recent=said
    )
    assert not echoes_student(reply, final_answer=final, recent="")
