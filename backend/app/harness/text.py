# 作者: Niles Yang，商用必究
"""比较数学文字用的工具：去掉排版差异再比，判断一句话里有没有出现某个答案。"""

from __future__ import annotations

import ast
import math
import re
import unicodedata
import zlib
from collections.abc import Container, Sequence
from decimal import Decimal, localcontext

_LATEX_SPACE = re.compile(r"\\(?:[,;:!]|quad\b|qquad\b| )")
# 化学方程式里箭头上的条件，几种写法是一回事：—(高温)→、\xrightarrow{点燃} 都是 —高温→。
_ARROW_CONDITION = re.compile(r"—\s*[(（\[]([^()（）\[\]]*)[)）\]]\s*(?=[→⟶])")
_XRIGHTARROW = re.compile(r"\\xrightarrow(?:\[[^\]]*\])?\{([^{}]*)\}")
# 只管字体的外壳：\mathrm{kg}、\text{排}、\mathbf{v}。里面是什么就留什么。
_WRAPPED = re.compile(
    r"\\(?:mathrm|mathit|mathbf|mathsf|mathtt|text|textrm|textbf|textit|operatorname|mbox|unit|ce)"
    r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}"
)
_FRAC_BRACED = re.compile(r"\\frac\{([^{}]*)\}\{([^{}]*)\}")
_FRAC_BARE = re.compile(r"\\frac(\d)(\d)")
_SUPERSCRIPT = re.compile(r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+)")
_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
_LEFT_RIGHT = re.compile(r"\\(?:left|right)\s*")
_ROOT_NESTED = re.compile(r"\\sqrt\{([^{}]*)\}")
_ROOT_BARE = re.compile(r"\\sqrt(\d|[A-Za-z])")
_ROOT_PLAIN = re.compile(r"√\(([^()]*)\)|√\{([^{}]*)\}")
_STRIP = re.compile(r"[\s{}$]+")
# 书名号、篇名号只是装饰：答案写《论语》和写论语是一回事。
_TRIM = "。.,;，；:：!！?？'\"“”‘’()（）《》〈〉"
_TRIM_INNER = _TRIM.replace("()", "")  # 只去修饰，不动括号
# 整个答案就是一组括起来的数："(1,2)"。它外面的括号不去掉，(1,2) 和 (2,1) 不是一回事。
_SINGLE_TUPLE = re.compile(r"\([^()]*,[^()]*\)")
_FRACTION_NUMBER = re.compile(r"(-?\d+(?:\.\d+)?)/(-?\d+(?:\.\d+)?)")
_NUMBER_TOKEN = re.compile(r"-?\d+(?:\.\d+)?(?:/-?\d+(?:\.\d+)?)?")
_PARTS = re.compile(r"[,;，；、]|或|和|and")
# 关系符号写成同一种：b\\in{7,9} 和 b=7,9 是一个意思。
_RELATION = re.compile(r"\\(in|neq|ne|leq|le|geq|ge)(?![a-zA-Z])")
_RELATIONS = {"in": "=", "neq": "≠", "ne": "≠", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥"}
# 函数名前面的反斜杠去掉：a_{\\min} 和 a_{min} 是一个意思。
_FUNCTION = re.compile(
    r"\\(arcsin|arccos|arctan|sin|cos|tan|cot|sec|csc|log|ln|lg|min|max|gcd)(?![a-zA-Z])"
)
# 小问的编号：(1)、（2）、①。前面是开头、空白或者标点，免得把式子里的括号当成编号。
_LABEL = re.compile(r"(?:^|(?<=[\s。；;，,：:)\]】]))\s*[(（]([1-9])[)）]|([①②③④⑤⑥⑦⑧⑨])")
# 一个变量的取值：b=7、a_{min}=-19、f(x)=2x。
_NAMED = re.compile(r"([a-z](?:_[a-z]+|[0-9]+)*(?:\^\d+)?(?:\([a-z0-9]+\))?)=(.+)")
# 接在"b=7"后面的 9、25 是同一个 b 的别的取值。
_VALUE = re.compile(r"[-+(\[]?\d")
# 答案后面括号里附带的说明："（此时原式的值为 3）""（不计次序）"。
# 结尾的括号可能已经被去掉，所以右括号可有可无。
_ASIDE = re.compile(r"[,;]?\((?:(?:此时|其中|即|注|也就)[^)]*|[\u4e00-\u9fff，、]+)\)?")
# 取值范围的注记："（t∈Z）"。前面不能是反斜杠，那是在式子开头，不是注记。
_DOMAIN_NOTE = re.compile(r"(?<!\\)[(（][a-z](?:_[a-z]+)?\s*(?:\\in|∈)\s*[^()）]*[)）]?")
# 集合：\{-3,1,2\}。花括号也用来分组（x^{2}、a_{min}），所以只认里面有逗号、前面不是字母和 ^ _ 的。
_ESCAPED_SET = re.compile(r"\\{([^{}]*)\\}")
_PLAIN_SET = re.compile(r"(?<![a-zA-Z^_])\{([^{}]*,[^{}]*)\}")
# 说了不计次序的元组："(-3,1,2)（不计次序）"，按集合对待。中间可能夹着 LaTeX 的 $。
_UNORDERED = re.compile(
    r"[(（]([^()（）]*)[)）][\s$]*[(（](?:不计次序|无序|与顺序无关|顺序不限)[)）]?"
)
# 元组前面的名字："(x,y)=(1,1)" 里的 "(x,y)="。
_TUPLE_NAME = re.compile(r"\([a-z](?:,[a-z])+\)=")
# "x=y=1" 是 x 和 y 都等于 1，也就是 (1,1)。
_CHAIN = re.compile(r"^([a-z])=([a-z])=(.+)$")
_SET_MARKS = "⟦⟧"  # 排好序的集合写成 ⟦…⟧，这两个符号数学里不会出现
_PROSE = re.compile(r"[\u4e00-\u9fff]")
# 这些字跟在数字后面，说明这个数字是序数或在数东西，不是答案：第 2 步、共 3 个。
_COUNTERS = "步题个次种位条行遍轮道页节章名类份组张点倍分问"
# 整个答案就是几个选项的字母（多选）：A、B 和 AB 是一回事。别的式子里的逗号不动。
_CHOICE_LETTERS = re.compile(r"[A-H](?:[\s、,，]+[A-H])*")


def answer_key(text: str) -> str:
    """把一段数学文字变成比较用的样子：去掉空白和排版命令，统一符号和大小写。"""
    # 上标要先换成 ^{}，否则下一步的规范化会把 x² 直接变成 x2。
    text = _SUPERSCRIPT.sub(
        lambda match: "^{" + match[1].translate(_SUPERSCRIPT_DIGITS) + "}", text
    )
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("±", "\\pm")
    text = text.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    text = _LATEX_SPACE.sub(" ", text)
    for _ in range(2):  # 套两层的时候
        text = _WRAPPED.sub(r"\1", text)
    text = _XRIGHTARROW.sub(r"—\1→", text)
    text = _ARROW_CONDITION.sub(r"—\1", text)
    text = text.replace("\\uparrow", "↑").replace("\\downarrow", "↓").replace("⟶", "→")
    for _ in range(3):  # 分数套分数时多替换几轮
        text = _FRAC_BRACED.sub(r"\1/\2", text)
    text = _FRAC_BARE.sub(r"\1/\2", text)
    text = _LEFT_RIGHT.sub("", text)
    for fence in ("\\(", "\\)", "\\[", "\\]"):
        text = text.replace(fence, "")
    text = _roots(text)
    text = _DOMAIN_NOTE.sub("", text)
    text = text.replace("\\times", "*").replace("×", "*").replace("\\cdot", "*")
    text = text.replace("\\div", "/").replace("÷", "/")
    text = _RELATION.sub(lambda match: _RELATIONS[match[1]], text)
    text = _FUNCTION.sub(r"\1", text)
    for dash in ("−", "–", "—", "‒", "―"):
        text = text.replace(dash, "-")
    text = _unordered_sets(text)
    if _CHOICE_LETTERS.fullmatch(text.strip()):
        text = _STRIP.sub("", text).replace("、", "").replace(",", "").replace("，", "")
    key = _TUPLE_NAME.sub("", _STRIP.sub("", text).lower()).strip(_TRIM_INNER)
    return key if _SINGLE_TUPLE.fullmatch(key) else key.strip(_TRIM)


def _roots(text: str) -> str:
    r"""根号都写成 sqrt(…)：\sqrt{3}、\sqrt3、√3、√(3)、√{3}。

    不这么做，去掉花括号以后 "\sqrt{3}+1" 和 "\sqrt{3+1}" 看着一样；"√3" 和 "\sqrt3" 又看着不一样。
    """
    for _ in range(4):  # 先换最里面那层
        simpler = _ROOT_PLAIN.sub(lambda match: f"sqrt(({match[1] or match[2]}))", text)
        simpler = _ROOT_NESTED.sub(r"sqrt((\1))", simpler)
        if simpler == text:
            break
        text = simpler
    return _ROOT_BARE.sub(r"sqrt(\1)", text.replace("√", "\\sqrt"))


def _unordered_sets(text: str) -> str:
    r"""集合和不计次序的元组，元素排好序写成 ⟦…⟧。"\{-3,1,2\}" 和 "(-3,1,2)（不计次序）" 才好比。"""
    text = _ESCAPED_SET.sub(_sorted, text)
    text = _PLAIN_SET.sub(_sorted, text)
    return _UNORDERED.sub(_sorted, text)


def _sorted(match: re.Match) -> str:
    return (
        _SET_MARKS[0]
        + ",".join(sorted(item.strip() for item in match[1].split(",")))
        + _SET_MARKS[1]
    )


# ---------- 带单位的量 ----------
# 物理和化学的答案多半是“数＋单位”。同一种量有好几种单位（cm 和 m、g 和 kg），科学记数法
# 也有好几种写法（0.6×10³ 和 600）：换成基本单位再比数值。
# 认得的单位：写成什么 → (换成基本单位乘多少, 量纲)。都是小写。
_UNIT_ATOMS: dict[str, tuple[float, str]] = {
    "km": (1e3, "m"),
    "m": (1.0, "m"),
    "dm": (1e-1, "m"),
    "cm": (1e-2, "m"),
    "mm": (1e-3, "m"),
    "μm": (1e-6, "m"),
    "kg": (1.0, "kg"),
    "g": (1e-3, "kg"),
    "mg": (1e-6, "kg"),
    "t": (1e3, "kg"),
    "h": (3600.0, "s"),
    "min": (60.0, "s"),
    "s": (1.0, "s"),
    "ms": (1e-3, "s"),
    "l": (1e-3, "m^3"),
    "ml": (1e-6, "m^3"),
    "n": (1.0, "n"),
    "kn": (1e3, "n"),
    "pa": (1.0, "pa"),
    "kpa": (1e3, "pa"),
    "mpa": (1e6, "pa"),
    "j": (1.0, "j"),
    "kj": (1e3, "j"),
    "w": (1.0, "w"),
    "kw": (1e3, "w"),
    "°c": (1.0, "℃"),
    "℃": (1.0, "℃"),
    "k": (1.0, "k"),
    "a": (1.0, "a"),
    "ma": (1e-3, "a"),
    "v": (1.0, "v"),
    "mv": (1e-3, "v"),
    "kv": (1e3, "v"),
    "ω": (1.0, "ω"),
    "kω": (1e3, "ω"),
    "c": (1.0, "c"),
    "hz": (1.0, "hz"),
    "khz": (1e3, "hz"),
    "mol": (1.0, "mol"),
    "%": (1.0, "%"),
    "°": (1.0, "°"),
    "rad": (1.0, "rad"),
}
# 中文说的单位换成符号。长的在前，免得“千米”被“米”先换了。只在比带单位的量的时候用。
_CN_UNITS = (
    ("千米每小时", "km/h"),
    ("千米/时", "km/h"),
    ("公里每小时", "km/h"),
    ("公里/时", "km/h"),
    ("米每秒", "m/s"),
    ("米/秒", "m/s"),
    ("平方毫米", "mm^2"),
    ("平方厘米", "cm^2"),
    ("平方分米", "dm^2"),
    ("平方米", "m^2"),
    ("立方毫米", "mm^3"),
    ("立方厘米", "cm^3"),
    ("立方分米", "dm^3"),
    ("立方米", "m^3"),
    ("摄氏度", "℃"),
    ("千瓦时", "kw·h"),
    ("千米", "km"),
    ("分米", "dm"),
    ("厘米", "cm"),
    ("毫米", "mm"),
    ("微米", "μm"),
    ("千克", "kg"),
    ("毫克", "mg"),
    ("分钟", "min"),
    ("小时", "h"),
    ("千瓦", "kw"),
    ("千焦", "kj"),
    ("千帕", "kpa"),
    ("千牛", "kn"),
    ("摩尔", "mol"),
    ("毫升", "ml"),
    ("赫兹", "hz"),
    ("米", "m"),
    ("克", "g"),
    ("吨", "t"),
    ("秒", "s"),
    ("牛", "n"),
    ("焦", "j"),
    ("瓦", "w"),
    ("帕", "pa"),
    ("升", "l"),
)
_UNIT_WORD = r"[a-zμ℃°%ω]+(?:\^-?\d+)?"
_UNIT_TEXT = rf"{_UNIT_WORD}(?:[/*·]{_UNIT_WORD}|\({_UNIT_WORD}(?:[/*·]{_UNIT_WORD})*\))*"
# 一个单位不是光秃秃的一个字母：kg、cm、m^2、m/s、g/cm^3、℃ 都算。
# 单个字母（5 N 的 N）说不准是不是单位，得前面隔着空白才算，"5n" 可能是 5 乘 n。
_NOT_BARE_LETTER = r"(?![a-z](?:$|[^a-zμ℃°%ω^/*·]))"
# 一个数（可以写成科学记数法）和紧跟在后面的单位；或者隔着一个空白、后面是单个字母的单位。
_MEASURE = re.compile(
    rf"(?P<value>-?\d+(?:\.\d+)?)(?:\*10\^?(?P<power>-?\d+))?"
    rf"(?: ?{_NOT_BARE_LETTER}(?P<unit>{_UNIT_TEXT})| (?P<letter>[a-zμω])(?![a-zμ℃°%ω^/*·]))"
)
_UNIT_ATOM = re.compile(r"([a-zμ℃°%ω]+)(?:\^(-?\d+))?")
# 答案里说了方向、变化的：“上升”“下降”“不变”。两边说的得一样。
_DIRECTION = re.compile(
    "降低|下降|下落|下沉|减少|减小|变小|缩短|变慢|变细|变暗"
    "|升高|上升|上浮|增大|增加|变大|变长|变快|变粗|变亮"
    "|不变|向左|靠左|向右|靠右"
)
_DIRECTION_CLASS = {
    "降低": "↓",
    "下降": "↓",
    "下落": "↓",
    "下沉": "↓",
    "减少": "↓",
    "减小": "↓",
    "变小": "↓",
    "缩短": "↓",
    "变慢": "↓",
    "变细": "↓",
    "变暗": "↓",
    "升高": "↑",
    "上升": "↑",
    "上浮": "↑",
    "增大": "↑",
    "增加": "↑",
    "变大": "↑",
    "变长": "↑",
    "变快": "↑",
    "变粗": "↑",
    "变亮": "↑",
    "不变": "=",
    "向左": "←",
    "靠左": "←",
    "向右": "→",
    "靠右": "→",
}
# 还留在答案里的数：不是量的一部分。变量下标里的不算（s_0、v_1）。
_BARE_NUMBER = re.compile(r"(?<![a-z_^])\d")
Dimension = tuple[tuple[str, ...], tuple[str, ...]]
Quantity = tuple[float, Dimension]


def _loose(text: str) -> str:
    """给比带单位的量用的写法：去掉排版，都写成小写，空白并成一个。

    和 answer_key 不一样的地方是空白留着：数字和单位之间有没有空白是有用的信息。
    """
    text = _SUPERSCRIPT.sub(
        lambda match: "^{" + match[1].translate(_SUPERSCRIPT_DIGITS) + "}", text
    )
    text = unicodedata.normalize("NFKC", text).lower()
    text = _WRAPPED.sub(r" \1 ", text)
    text = _LATEX_SPACE.sub(" ", text)
    text = re.sub(r"[${}]|\\[()\[\]]", "", text)
    text = text.replace("\\times", "*").replace("×", "*").replace("\\cdot", "*")
    text = text.replace("\\Omega", "ω").replace("\\omega", "ω")
    text = _LABEL.sub(" ", text)
    # 中文说的单位，前面紧挨着数的才是单位：“上升 2 米”里只有“米”是。
    for word, symbol in _CN_UNITS:
        text = re.sub(rf"(?<=\d) ?{word}", f" {symbol}", text)
    # 乘方紧贴着单位：\mathrm{m}^2 换过外壳以后是"m ^2"，中间的空白去掉。
    return re.sub(r"\s+", " ", re.sub(r"\s+\^", "^", text)).strip()


def _product_si(text: str) -> tuple[float, tuple[str, ...]] | None:
    """乘在一起的两个单位（kw·h）：乘多少、量纲是什么。认不出的单位回 None。"""
    factor, dims = 1.0, []
    for atom in text.split("·"):
        found = _UNIT_ATOM.fullmatch(atom)
        base = _UNIT_ATOMS.get(found[1]) if found else None
        if base is None:
            return None
        power = int(found[2] or 1)
        factor *= base[0] ** power
        dims.append(base[1] if power == 1 else f"{base[1]}^{power}")
    return factor, tuple(sorted(dims))


def _unit_si(unit: str) -> tuple[float, Dimension] | None:
    """一个单位换成基本单位是乘多少、量纲是什么。认不出的单位回 None。"""
    text = unit.replace("(", "").replace(")", "").replace("*", "·")
    top, _, bottom = text.partition("/")
    numerator = _product_si(top)
    denominator = _product_si(bottom) if bottom else (1.0, ())
    if numerator is None or denominator is None or not numerator[1]:
        return None
    return numerator[0] / denominator[0], (numerator[1], denominator[1])


def _quantities(text: str) -> list[Quantity]:
    """一个答案里的全部“数＋单位”，换成基本单位。

    答案里还有不带单位的数，就不是这种答案，回空列表，不归这里管："20 cm², 5" 里的 5 也得有人比。
    同一个数用两种写法各写了一遍的（"2.0×10⁻³ m²（或 20 cm²）"）只算一个。
    """
    text = _loose(text)
    found: list[Quantity] = []
    rest, end = [], 0
    for match in _MEASURE.finditer(text):
        si = _unit_si(match["unit"] or match["letter"])
        if si is None:
            continue
        value = float(match["value"]) * 10.0 ** int(match["power"] or 0)
        found.append((value * si[0], si[1]))
        rest.append(text[end : match.start()])
        end = match.end()
    rest.append(text[end:])
    if not found or any(_BARE_NUMBER.search(piece) for piece in rest):
        return []
    unique: list[Quantity] = []
    for item in found:
        if not any(
            item[1] == other[1] and math.isclose(item[0], other[0], rel_tol=0.005)
            for other in unique
        ):
            unique.append(item)
    return unique


def _directions(text: str) -> list[str]:
    return [_DIRECTION_CLASS[word] for word in _DIRECTION.findall(_loose(text))]


def _quantities_agree(left: str, right: str) -> bool | None:
    """两边都是“数＋单位”的答案时的结论：True 对得上，False 对不上。不是这种答案回 None。

    单位换算成基本单位、按先后的次序一个一个比，数都一样才算对上；量的名字不比。
    “上升”“下降”“不变”两边要一样：一个说升一个说降，数一样也不是一个答案。
    """
    mine, theirs = _quantities(left), _quantities(right)
    if not mine or not theirs:
        return None
    if _directions(left) != _directions(right):
        return False
    return len(mine) == len(theirs) and all(
        mine_dimension == their_dimension and math.isclose(mine_value, their_value, rel_tol=0.005)
        for (mine_value, mine_dimension), (their_value, their_dimension) in zip(
            mine, theirs, strict=True
        )
    )


def as_number(key: str) -> float | None:
    """一个比较用的键如果就是一个数，返回这个数。"""
    try:
        value = float(key)
    except ValueError:
        match = _FRACTION_NUMBER.fullmatch(key)
        if match is None:
            return None
        denominator = float(match[2])
        return float(match[1]) / denominator if denominator else None
    return value if math.isfinite(value) else None


def answers_agree(left: str, right: str, *, skip: Container[int] = ()) -> bool:
    """两个最终答案说的是不是同一件事。

    出题员和验题员各写各的，写法常常不一样，但说的是同一个答案。下面这些都不算不同：
    排版；1/2 和 0.5；"n=\\pm 1" 和 "n=-1 或 n=1"；答案后面附带一句说明；
    一个写等式"A=B"、一个只写结果"B"；几个解的先后顺序；乘法和加法里各项的先后顺序；
    一个只写了答案，另一个写成了"所求正整数为 4098601"这样的一句话。
    解的个数不一样、变量不一样，才算不同。

    skip 是不用对答案的小问编号：要证明的小问没有统一的答案可对。
    """
    # 分小问的答案逐问比。
    left_parts, right_parts = answer_parts(left), answer_parts(right)
    # 一个说最大、一个说最小：不是同一个答案。
    if len(left_parts) == len(right_parts) == 1 and _extremum_conflict(left, right):
        return False
    if len(left_parts) > 1 or len(right_parts) > 1:
        if _parts_agree(left_parts, right_parts, skip=skip):
            return True
        # 两边都编了小问号：逐问比的结论就是结论，第 (1) 问的答案不能放到第 (2) 问去。
        if len(left_parts) > 1 and len(right_parts) > 1:
            return False
        # 一边分了小问、另一边连着写（"a=5，b=0，f'(0)=5" 对 "(1) a=5, b=0；(2) f'(0)=5"）：
        # 编号对不上，就不看编号，按块比。
        return _written_the_same(left, right) or _same_written(
            _LABEL.sub(" ", left), _LABEL.sub(" ", right)
        )
    left_key, right_key = answer_key(_expanded(left)), answer_key(_expanded(right))
    if not left_key or not right_key:
        return False
    if left_key == right_key:
        return True
    # 带单位的答案（物理、化学）另有算法：它说对得上就是对得上，说对不上就是对不上。
    if (measured := _quantities_agree(_expanded(left), _expanded(right))) is not None:
        return measured
    left_number, right_number = as_number(left_key), as_number(right_key)
    if left_number is not None and right_number is not None:
        return math.isclose(left_number, right_number, rel_tol=1e-9, abs_tol=1e-12)
    left_atoms, right_atoms = _answer_atoms(left_key), _answer_atoms(right_key)
    if _same_set(left_atoms, right_atoms):
        return True
    # 一边只写了答案，另一边写成了一句话。
    # 最后看是不是同一个数、只是写法不同（"5+5\\sqrt3" 和 "5(\\sqrt3+1)"），
    # 或者是同一句最值的话、只是先后不同（"n=13 时 S_n 取得最大值 169"）。
    return (
        _sentence_agrees(left_key, right_atoms)
        or _sentence_agrees(right_key, left_atoms)
        or _same_written(left, right)
        or _extremum_agree(left, right)
    )


def _expanded(text: str) -> str:
    """答案整个是 "x=y=1" 时写成 "(1,1)"，并去掉小问的编号。"""
    text = _LABEL.sub("", text).strip()
    chained = _CHAIN.fullmatch(text)
    return f"({chained[3]},{chained[3]})" if chained else text


def _same_set(left: set[str], right: set[str]) -> bool:
    return (
        bool(left)
        and len(left) == len(right)
        and all(
            any(_same_answer(left_atom, right_atom) for right_atom in right) for left_atom in left
        )
    )


def answer_parts(text: str) -> list[tuple[int, str]]:
    """带小问的文字按小问拆开：[(1, "x=2"), (2, "x=3")]。没有编号就是 [(0, 全文)]。"""
    marks = []
    for match in _LABEL.finditer(text):
        number = int(match[1]) if match[1] else ord(match[2]) - ord("①") + 1
        marks.append((match.start(), number, match.end()))
    if not marks:
        return [(0, text)]
    return [
        (number, text[end : marks[index + 1][0] if index + 1 < len(marks) else len(text)])
        for index, (_, number, end) in enumerate(marks)
    ]


def question_parts(stem: str) -> list[int]:
    """一道题分了哪几个小问。不分小问就是空列表。"""
    return [number for number, _ in answer_parts(stem) if number]


# ---------- 核对员抄的结论对不对得上原文 ----------

_FLAT_SPACE = re.compile(r"[\s{}$~]+")
_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")
_FLAT_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# 摄氏度：^{\circ}\mathrm{C}、^\circ C、°C、℃ 都是同一个记号（℃ 和 °C 规范化以后长得一样）。
_CELSIUS = re.compile(
    r"\^\s*\{?\s*\\circ\s*\}?\s*(?:\\(?:mathrm|text)\s*\{\s*c\s*\}|c)|°\s*c", re.I
)
# 抄来的一条结论，至少这么大一段得真的在答案里；剩下的多半是它顺手加的“A：”“约”这样的小尾巴。
_QUOTE_FOUND_AT = 0.6
# 拆结论的时候顺手丢掉的虚词、单位、量词：“或”“且”“此时”，不算它漏看了。实词（不、能、增大）照算。
_CJK_FILLER = frozenset(
    "或和且与的为是到至当即则约共在各被比等及此时其中了后前里而也就都还又便从对用把使以于因所如之其并"
    "米克秒升吨度钟件个名次种位条行遍轮道页节章类份组张点倍分问由可知得解故"
)
_FLAT_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_FLAT_ASIDE = re.compile(r"\([^()]*\)")
# 根号的几种写法：\sqrt{15}、\sqrt15、√15、√(15)、√{15} 都写成 sqrt15（只为了对原文，不是为了算）。
_ROOT_BRACED = re.compile(r"(?:\\sqrt|√)\s*[\{\[]([^{}\[\]]*)[\}\]]")
_ROOT_PAREN = re.compile(r"√\(([^()]*)\)")
# 同一个记号的几种写法：抄结论的人和写答案的人不一定用同一种。
# 命令后面不能再接字母（\in 不是 \infty 的开头）。
_FLAT_SYMBOLS = {
    "pi": "π",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "Δ",
    "theta": "θ",
    "phi": "φ",
    "lambda": "λ",
    "mu": "μ",
    "rho": "ρ",
    "omega": "ω",
    "Omega": "Ω",
    "Sigma": "Σ",
    "Phi": "Φ",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "infty": "∞",
    "in": "∈",
    "cup": "∪",
    "cap": "∩",
    "pm": "±",
    "mp": "∓",
    "times": "×",
    "cdot": "·",
    "div": "÷",
    "angle": "∠",
    "triangle": "△",
    "perp": "⊥",
    "parallel": "∥",
    "sim": "∼",
    "cong": "≌",
    "because": "∵",
    "therefore": "∴",
    "ldots": "…",
    "cdots": "…",
    "circ": "°",
    "approx": "≈",
}
_FLAT_COMMAND = re.compile(
    r"\\(" + "|".join(sorted(_FLAT_SYMBOLS, key=len, reverse=True)) + r")(?![a-zA-Z])"
)


def literally_same(left: str, right: str, *, skip: Container[int] = ()) -> bool:
    """两个答案是不是一字不差（排版不同不算）。意思相同、写法不同的，这里算不上。

    一字不差的答案不用再请谁来判；写法不同的才要（见 pipelines._second_opinion）。
    skip 是不用对答案的小问编号（要证明的小问）。
    """
    left_parts, right_parts = answer_parts(left), answer_parts(right)
    if [number for number, _ in left_parts] != [number for number, _ in right_parts]:
        return False
    return all(
        number in skip or answer_key(_expanded(mine)) == answer_key(_expanded(theirs))
        for (number, mine), (_, theirs) in zip(left_parts, right_parts, strict=True)
    )


def flat_key(text: str) -> str:
    """给核对员抄的结论对号用：去掉排版和空白，统一符号，都写成小写。

    和 answer_key 不一样的地方是括号、冒号这些有意思的符号留着，小问的编号也留着：
    这里要的是“这一段是不是原样出现在答案里”，不是两个答案等不等价。
    """
    # 上标要先换成 ^{}，否则下一步的规范化会把 x² 直接变成 x2。
    text = _SUPERSCRIPT.sub(
        lambda match: "^{" + match[1].translate(_SUPERSCRIPT_DIGITS) + "}", text
    )
    text = _FLAT_CONTROL.sub("", unicodedata.normalize("NFKC", text))
    text = _CELSIUS.sub("°c", text)
    text = text.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    text = _LATEX_SPACE.sub("", text)
    for _ in range(2):
        text = _WRAPPED.sub(r"\1", text)
    for _ in range(3):
        text = _FRAC_BRACED.sub(r"\1/\2", text)
    for _ in range(2):
        text = _ROOT_PAREN.sub(r"sqrt\1", _ROOT_BRACED.sub(r"sqrt\1", text))
    text = _ROOT_BARE.sub(r"sqrt\1", text.replace("√", "\\sqrt"))
    text = _FLAT_COMMAND.sub(lambda match: _FLAT_SYMBOLS[match[1]], text)
    # 0~30 和 0\sim30 都是一个区间；LaTeX 里当空格用的 ~ 在答案里少见，遇到就当区间。
    text = text.replace("~", "∼")
    # 集合的花括号前面那个反斜杠只是转义；30^\circ 是 30 度，和 30° 一样。
    text = text.replace("\\{", "{").replace("\\}", "}").replace("^°", "°")
    text = _LEFT_RIGHT.sub("", text)
    for fence in ("\\(", "\\)", "\\[", "\\]"):
        text = text.replace(fence, "")
    text = text.replace("\\times", "*").replace("×", "*").replace("\\cdot", "*")
    text = text.replace("\\div", "/").replace("÷", "/")
    for dash in ("−", "–", "—", "‒", "―"):
        text = text.replace(dash, "-")
    return _FLAT_SPACE.sub("", text).lower()


def _found_pieces(quote: str, body: str) -> list[str]:
    """抄来的一条结论里，真在答案里的那几段。

    一整条都在就是它；不然一段一段地找（每段至少两个字）：它顺手加的“A：”“见上”找不到，不算它错，
    可它写错、自己编的那一截也就不算抄到了。
    """
    if quote in body:
        return [quote]
    pieces, start = [], 0
    while start < len(quote):
        length = 0
        for size in range(len(quote) - start, 1, -1):
            if quote[start : start + size] in body:
                length = size
                break
        if length:
            pieces.append(quote[start : start + length])
            start += length
        else:
            start += 1
    return pieces


def _spans_of(piece: str, body: str) -> list[tuple[int, int]]:
    """这一段在答案里的每一处（“方向向左”常常每一问都说一遍，不能只算第一处）。"""
    found, at = [], body.find(piece)
    while at >= 0:
        found.append((at, at + len(piece)))
        at = body.find(piece, at + 1)
    return found


def uncovered(answer: str, quotes: Sequence[str], *, skip: Container[int] = ()) -> str:
    """核对员说两个答案相同，还把它从一边答案里抄的结论交了上来：这些结论盖没盖住整个答案。

    没盖住的，这个“相同”不能算数：也许它正好漏看了对不上的那一处。返回一句说明哪里没盖住；
    都盖住了返回空串。skip 是不用对答案的小问（要证明的小问）。三条都要过：
    抄的每一条基本都得真的在答案里；要对的每一小问（不分小问就是整条答案）都得抄到；
    每一小问里的数一个不能少，实词一个不能少（虚词、括号里的话、数字后面的单位不算）。
    """
    parts = answer_parts(answer)
    body, ranges, start = "", [], 0
    for _, text in parts:
        piece = flat_key(text)
        ranges.append((start, start + len(piece)))
        start += len(piece)
        body += piece
    # 小问的编号不算答案的内容：两边都先去掉，抄的结论才好和原文对上。
    spans: list[tuple[int, int]] = []
    found_any = False
    for quote in quotes:
        flat = flat_key(_LABEL.sub("", quote))
        if not flat:
            continue
        found_any = True
        pieces = _found_pieces(flat, body)
        if sum(map(len, pieces)) < max(1, len(flat) * _QUOTE_FOUND_AT):
            return f"有一条“{flat[:24]}”不在答案里"
        spans.extend(span for piece in pieces for span in _spans_of(piece, body))
    if not found_any:
        return "是空的"
    for (number, _), (low, high) in zip(parts, ranges, strict=True):
        if number in skip:
            continue
        touching = [body[a:b] for a, b in spans if a < high and b > low]
        if not touching:
            return f"没抄到第 ({number}) 问" if number else "一条也没抄到"
        mine = body[low:high]
        for pattern, said, where in (
            (_FLAT_NUMBER, "数", mine),
            (_CJK_CHAR, "话", _FLAT_ASIDE.sub("", mine)),
        ):
            wanted = {item for item in pattern.findall(where) if item not in _CJK_FILLER}
            got = {item for piece in touching for item in pattern.findall(piece)}
            if wanted - got:
                return f"漏了第 ({number}) 问里的{said}" if number else f"漏了{said}"
    return ""


def _parts_agree(
    left: list[tuple[int, str]], right: list[tuple[int, str]], *, skip: Container[int] = ()
) -> bool:
    """几个小问的答案逐问比。编号要对得上；每一问都要对上，或者两边都只写了"略"这样的话。"""
    if [number for number, _ in left] != [number for number, _ in right]:
        return False
    for (number, mine), (_, theirs) in zip(left, right, strict=True):
        if number in skip:
            continue
        if _extremum_conflict(mine, theirs):
            return False
        if (measured := _quantities_agree(mine, theirs)) is not None:
            if not measured:
                return False
            continue
        my_atoms = _answer_atoms(answer_key(mine))
        their_atoms = _answer_atoms(answer_key(theirs))
        if (
            not _same_set(my_atoms, their_atoms)
            and not _same_written(mine, theirs)
            and not _extremum_agree(mine, theirs)
        ):
            # 两边都只写了“略”“证明略”这样的话才算对得上；一边写了答案、一边只写“略”是对不上。
            # 两边都写了答案又对不上，哪怕答案里没有数字（默写的一句诗、填的一个词、“直角三角形”），
            # 也是不同。
            if not (
                _PLACEHOLDER.match(answer_key(mine)) and _PLACEHOLDER.match(answer_key(theirs))
            ):
                return False
    return True


def _sentence_agrees(key: str, bare: set[str]) -> bool:
    """一句话答案和只写了答案的那一个，说的是不是同一件事。

    "能，原式=4098601²，所求正整数为 4098601"：带着答案的那几段必须正好是那个答案，
    中间列的算式也必须是在说它。"甲的速度为 8，乙的速度为 3" 不止一个答案，不算。
    """
    key = _ASIDE.sub("", key)
    if not _PROSE.search(key):
        return False
    stated: set[str] = set()
    for clause in _clauses(key):
        tail = _after_prose(clause)
        if tail:
            stated |= _answer_atoms(tail)
        elif not _PROSE.search(clause) and not all(_restates(clause, atom) for atom in bare):
            return False
    return _same_set(stated, bare)


def _restates(text: str, atom: str) -> bool:
    number = as_number(atom)
    if number is not None:
        return _mentions_number(text, number)
    return atom in text


def _clauses(key: str) -> list[str]:
    """按逗号、"或"、"和"拆成几块，括号里的不动："(4,0) 或 (10,-4)" 是两块，不是四块。"""
    parts, depth, start, index = [], 0, 0, 0
    while index < len(key):
        char = key[index]
        if char in "([{" + _SET_MARKS[0]:
            depth += 1
        elif char in ")]}" + _SET_MARKS[1]:
            depth -= 1
        elif depth == 0:
            if char in ",;，；、":
                parts.append(key[start:index])
                start = index + 1
            elif key.startswith("或", index) or key.startswith("和", index):
                parts.append(key[start:index])
                start = index + 1
            elif key.startswith("and", index):
                parts.append(key[start:index])
                start = index + 3
        index += 1
    parts.append(key[start:])
    return [part for part in parts if part]


def _answer_atoms(key: str) -> set[str]:
    """一个答案拆成可以逐个比较的小块：去掉附带的说明和纯文字的句子，"\\pm" 展开成两个。

    带一句话的小块只留结论："所有可能值为 -5" 取 "-5"。
    一个变量有好几个取值时补全："b=7,9" 和 "b=7 或 b=9" 拆出来是一样的。
    """
    # 开头结尾的括号可能被 answer_key 当成修饰去掉了，先补回来，否则按逗号拆的时候会拆错。
    key = _repair(_ASIDE.sub("", key))
    clauses = [
        _LABEL.sub("", part).strip(_LEAD)
        for part in (_CHAIN.sub(r"(\3,\3)", part) for part in _clauses(key))
    ]
    clauses = [part for part in (_after_prose(part) or part for part in clauses) if part]
    plain = [clause for clause in clauses if not _PROSE.search(clause)]
    atoms: set[str] = set()
    prefix = ""
    for clause in plain or clauses:
        named = _NAMED.fullmatch(clause)
        if named is not None and named[2].startswith(_SET_MARKS[0]):
            # "b∈{7,9}" 按 "b=7、b=9" 算，和 "b=7 或 b=9" 对得上。
            atoms.update(f"{named[1]}={item}" for item in named[2][1:-1].split(","))
            prefix = ""
            continue
        if named is not None:
            prefix = named[1] + "="
        elif prefix and _VALUE.match(clause):
            clause = prefix + clause
        else:
            prefix = ""
        if "\\pm" in clause:
            atoms.update((clause.replace("\\pm", ""), clause.replace("\\pm", "-")))
        else:
            atoms.add(clause)
    return atoms


# 文字后面的这些符号不算答案的一部分："，x=1" 取 "x=1"。
_LEAD = "=<>≤≥：:，,。.、"
# 这些字紧挨着数字时是在否定它（"不是 2"），不能当成答案。
_NEGATION = re.compile(r"[不没非无未][是为能取有等于所]*$")
_BARE_NAME = re.compile(r"[a-z](?:_[a-z]+|[0-9]+)?")


def _after_prose(clause: str) -> str:
    """一句话里文字后面的那一段。"所有可能值为 -5,3,15" 取 "-5,3,15"。没有就返回空串。"""
    last = max((index for index, char in enumerate(clause) if _PROSE.fullmatch(char)), default=-1)
    if last < 0:
        return ""
    tail = clause[last + 1 :].lstrip(_LEAD)
    # "对任意整数 n"后面的 n 只是个字母的名字，不是答案。
    if not tail or _BARE_NAME.fullmatch(tail) or _NEGATION.search(clause[: last + 1]):
        return ""
    return tail


_GROUP = re.compile(r"\(((?:[^()]|\([^()]*\))*)\)(\^?-?\d+)?")


def _canonical(text: str) -> str:
    """乘法和加法只差各项先后顺序的，写成同一种样子。不是这样的式子就原样返回。

    "(x-3)(x+1)" 和 "(x+1)(x-3)"、"x^2-2x-3" 和 "-3+x^2-2x" 都是同一个答案。
    """
    if not text or any(char in text for char in "\\=<>" + _SET_MARKS):
        return text
    text = text.replace("*", "")
    terms = _split_top(text, "+-")
    if terms is not None and len(terms) > 1:
        pieces = []
        for term in terms:
            body = _canonical(term.lstrip("+-"))
            if not body:
                return text
            pieces.append(("-" if term.startswith("-") else "") + body)
        return "+".join(sorted(pieces))
    factors = _factors(text)
    if len(factors) > 1:
        return "".join(sorted(_canonical(factor) for factor in factors))
    whole = _GROUP.fullmatch(text)
    if whole is not None:
        return f"({_canonical(whole[1])}){whole[2] or ''}"
    return text


def _split_top(text: str, ops: str) -> list[str] | None:
    """按最外层的运算符切开，括号里的不动。括号不配对时返回 None。"""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and char in ops and index > start and text[index - 1] != "^":
            parts.append(text[start:index])
            start = index
    if depth:
        return None
    parts.append(text[start:])
    return parts


def _factors(text: str) -> list[str]:
    """把乘积拆成因式：一组括号（可以带指数）算一个，其余连写的算一个。拆不了就整段返回。"""
    if "/" in text or "(" not in text:
        return [text]
    factors, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "(":
            if depth == 0 and index > start:
                factors.append(text[start:index])
                start = index
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return [text]
            if depth == 0:
                end = index + 1
                while end < len(text) and (text[end] == "^" or text[end].isdigit()):
                    end += 1
                factors.append(text[start:end])
                start = end
    if depth or start < len(text):
        return [text] if depth else [*factors, text[start:]]
    return factors


def _repair(text: str) -> str:
    """把缺掉的括号补回来。

    比较用的键会把开头结尾的括号当成修饰去掉，"\\((n^2+3n+1)^2\\)" 就剩了 "n^2+3n+1)^2"，
    "\\((x-1)(x+1)\\)" 剩了 "x-1)(x+1"。补回来，两边才好比。
    两边都这样补，所以不会把本来不同的答案弄成相同。
    """
    depth, missing_open = 0, 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            if depth:
                depth -= 1
            else:
                missing_open += 1
    return "(" * missing_open + text + ")" * depth


# 等式左边的名字：PD、x_1，或者 f(x)。
_QUANTITY = re.compile(r"[a-z]{1,4}(?:_\d+)?|[a-z]\([a-z]\)")


def _same_answer(left: str, right: str) -> bool:
    left, right = _repair(left), _repair(right)
    if left == right or _canonical(left) == _canonical(right):
        return True
    left_sides, right_sides = left.split("="), right.split("=")
    # 两边都是“名字=值”而名字不一样（PD=10 和 BP=10）：是不同的答案。
    # 名字自己就是个式子的不算名字：x^4+4=… 和 P(x)=… 说的是同一件事。
    if (
        len(left_sides) == len(right_sides) == 2
        and _QUANTITY.fullmatch(left_sides[0])
        and _QUANTITY.fullmatch(right_sides[0])
        and left_sides[0] != right_sides[0]
    ):
        return False
    # 一个写成等式、一个只写了结果：等式的某一边（不是未知数的名字）和另一个对得上，就算一致。
    # 两边里都没有等号了，所以不会再递归下去。
    if len(left_sides) == 2 and any(
        side.isalpha() is False and _same_answer(side, right) for side in left_sides
    ):
        return True
    if len(right_sides) == 2 and any(
        side.isalpha() is False and _same_answer(side, left) for side in right_sides
    ):
        return True
    # 两边都是等式，只是左右写反了。
    return len(left_sides) == len(right_sides) == 2 and left_sides == right_sides[::-1]


def leaks_answer(reply: str, *, final_answer: str, solution_steps: Sequence[str] = ()) -> bool:
    """这句话里有没有说出最终答案。

    答案是一个数时，看句子里有没有独立出现的同一个数，写成分数或小数都算；
    答案是一个式子时，看句子里有没有出现这个式子。
    答案有好几部分时（比如"a=1，x=4"），说出任何一部分都算：漏了一半也是漏。
    出题人把最终答案写成"见解析"这类不是答案的话时，取参考解答最后一步的结论当答案。
    """
    text = answer_key(reply)
    key = answer_key(final_answer)
    if key and not _is_specific(key):
        # "见解析"这样的不是答案：取参考解答最后一步的结论。没有参考解答，就没有什么可漏的。
        key = (_conclusion(solution_steps[-1]) or "") if solution_steps else ""
    if key:
        number = as_number(key)
        if number is not None:
            return _mentions_number(text, number)
        parts = _answer_atoms(key)
        if len(parts) > 1:
            return any(leaks_answer(reply, final_answer=part) for part in parts)
        # 答案里除了式子还带了一句话（比如证明题的那一问）：式子单独说出来也算。
        return key in text or any(part in text or _spelled_out(part, text) for part in parts)
    return False


def echoes_student(
    reply: str, *, final_answer: str, solution_steps: Sequence[str] = (), recent: str
) -> bool:
    """教练这句里出现的答案，是不是只是把学生自己刚说过的话再说了一遍（“对，12 g 这一步没问题”）。

    解题辅导里学生常常先说出自己做出来的那一步，教练顺着往下问。答案有好几部分时，
    教练说出来的那几部分都得是学生刚说过的才算；学生没说过的那部分说出来，照旧是漏。
    """
    heard = answer_key(recent)
    if not heard:
        return False
    key = answer_key(final_answer)
    if key and not _is_specific(key):
        key = (_conclusion(solution_steps[-1]) or "") if solution_steps else ""
    text = answer_key(reply)
    mentioned = [
        clause
        for clause in (piece.strip() for piece in _clauses(key))
        if clause and (clause in text or leaks_answer(reply, final_answer=clause))
    ]
    if not mentioned:
        return False
    # 说出来的每一部分，学生都得说过：数要出现过，一句话要原样出现过。
    for clause in mentioned:
        atoms = _answer_atoms(clause) or {clause}
        if not all(_restates(heard, atom) or atom in heard for atom in atoms):
            return False
    return True


# 一句话里明说是答案的地方："答案是 $x=2$""最终答案为 5""所以答案是 AB\\parallel CD"。
_CUE = re.compile(r"(?:最终答案|正确答案|答案|结果)(?:就|应该|应该就是|才)?(?:是|为|[:：])")
_CLAUSE_END = re.compile(r"[，。；,;！!？?\n]")
_CHOICE = re.compile(r"[A-H]{1,4}")


def cued_answers(reply: str) -> list[str]:
    """话里明说“答案是……”的那些答案，一处一个。没说是答案的式子不算。

    只留长得像答案的：有数字或等号的式子，或者选项字母。“答案是唯一的”这样的不算。
    """
    found: list[str] = []
    for cue in _CUE.finditer(reply):
        end = _CLAUSE_END.search(reply, cue.end())
        value = reply[cue.end() : end.start() if end else len(reply)].strip()
        value = value.rstrip("哦啦呀咯的了 吗呢")[:60].strip()
        if value and (_is_specific(answer_key(value)) or _CHOICE.fullmatch(answer_key(value))):
            found.append(value)
    return found


def _spelled_out(key: str, text: str) -> bool:
    """ "a=1" 这样的答案，话里没有写成等式，而是连在一起说"a 是 1"。

    字母和数各出现在别处不算：一句话里同时有"x^2"和"第 (2) 问"，并不是说了 x=2。
    """
    named = _NAMED.fullmatch(key)
    if named is None:
        return False
    name, value = re.escape(named[1]), re.escape(named[2])
    return (
        re.search(rf"(?<![a-z]){name}(?:的值)?(?:就是|是|为|等于){value}(?![\d.])", text)
        is not None
    )


def _is_specific(key: str) -> bool:
    return any(char.isdigit() for char in key) or "=" in key


# 没有具体答案的话：“略”“证明略”“见解析”“同上”。
_PLACEHOLDER = re.compile(r"^(?:(?:证明|解答|分析|过程)?略|见(?:解析|解答|分析|过程)|同上|无)$")


def _written_the_same(left: str, right: str) -> bool:
    """一边编了小问号、另一边连着写的（"(1) such; (2) little" 对 "such; little"）：

    不看编号，按逗号、分号、“或”“和”切成块，一块一块对，块数和次序都要一样。
    """
    mine = [piece.strip() for piece in _PARTS.split(_LABEL.sub("", left)) if piece.strip()]
    theirs = [piece.strip() for piece in _PARTS.split(_LABEL.sub("", right)) if piece.strip()]
    return (
        len(mine) == len(theirs)
        and len(mine) > 1
        and all(
            answer_key(mine_piece) == answer_key(their_piece)
            or written_differently(mine_piece, their_piece)
            for mine_piece, their_piece in zip(mine, theirs, strict=True)
        )
    )


def _conclusion(step: str) -> str:
    """ "开方，得 x=2" 取 "x=2"。"""
    text = answer_key(step)
    cut = max(text.rfind(mark) for mark in ("=", "得", "：", ":", "是", "为"))
    return text[cut + 1 :] if cut >= 0 and cut + 1 < len(text) else text


def _mentions_number(text: str, number: float) -> bool:
    for match in _NUMBER_TOKEN.finditer(text):
        value = as_number(match[0])
        if value is not None and math.isclose(value, number, rel_tol=1e-9, abs_tol=1e-12):
            if _stands_alone(text, match.start(), match[0]):
                return True
    return False


def _stands_alone(text: str, start: int, token: str) -> bool:
    """这个位置的数是答案，还是别的数的一部分、或者在数东西。"""
    before = text[start - 1] if start else ""
    after = text[start + len(token)] if start + len(token) < len(text) else ""
    if before == "第" or (after and after in _COUNTERS):
        return False
    if before == "(" and after == ")" and len(token) == 1:
        return False  # "(2)" 是小问的编号，不是答案
    if before and before.isascii() and (before.isalnum() or before in "._^-/"):
        return False
    return True


def bigrams(text: str) -> set[str]:
    """相邻的两个字组成一组。中文没有空格分词，用这个比文字像不像最省事。"""
    chars = [char for char in text if not char.isspace()]
    if len(chars) < 2:
        return set(chars)
    return {"".join(pair) for pair in zip(chars, chars[1:], strict=False)}


def similarity(left: str, right: str) -> float:
    """两段文字有多像：看相邻两个字的重合程度。0 到 1。"""
    left_grams, right_grams = bigrams(left), bigrams(right)
    if not left_grams or not right_grams:
        return 0.0
    return 2 * len(left_grams & right_grams) / (len(left_grams) + len(right_grams))


# 记忆、使用指导这些自然语言找“是不是一回事”时，虚词和代词不算内容：谁的话里都有它们。
FILLER = frozenset("的了吗呢啊吧呀是有在和与或及给把被从到就都也还个这那我你他她它")


def content(text: str) -> str:
    """一段话里谈得到内容的字：去掉公式、英文、标点、空白和虚词。"""
    text = re.sub(r"\$\$.*?\$\$|\$[^$\n]*\$|\\\[.*?\\\]|\\\(.*?\\\)", " ", text, flags=re.S)
    text = re.sub(r"[A-Za-z]+", " ", text)
    return "".join(char for char in text if char not in FILLER and char.isalnum())


def covering(needle: str, haystack: str) -> float:
    """needle 里的字组有几成也出现在 haystack 里，0 到 1。

    只看 needle 这一头有多长：拿一道一两百字的题去比一句二三十字的记忆，分数不会被题干的
    长度冲淡（similarity 是两头平均的，做这件事不行，它本来就是给核对两遍公式读图用的）。
    """
    wanted = bigrams(content(needle))
    if not wanted:
        return 0.0
    return len(wanted & bigrams(content(haystack))) / len(wanted)


def alike(left: str, right: str) -> float:
    """两段话说的像不像同一件事：互相都有一大半对得上才算像。0 到 1。"""
    return min(covering(left, right), covering(right, left))


READINGS_AGREE_AT = 0.85


def readings_agree(reader_lines: Sequence[str], grader_lines: Sequence[str]) -> bool:
    """录入员和批改员各自读了一遍同一张图，读出来的是不是同一份东西。

    只要有一边读不清，或者两边的内容对不上，就不算一致：宁可多问学生一句。
    """
    left = [answer_key(line) for line in reader_lines]
    right = [answer_key(line) for line in grader_lines]
    if not any(left) or not any(right):
        return False
    if any("[看不清]" in line for line in (*reader_lines, *grader_lines)):
        return False
    return similarity("\n".join(left), "\n".join(right)) >= READINGS_AGREE_AT


# ---------- 写法不同，说的是同一个数 ----------

# 排版上的东西：\left\right、各种空格、数学模式的两端。都不影响答案的意思。
_DECORATION = re.compile(
    r"\\(?:left|right)\s*\.|\\(?:left\b|right\b|displaystyle\b|[,;:!]|quad\b|qquad\b| )"
    r"|\\[()\[\]]|[$~]"
)
_FONT = re.compile(
    r"\\(?:mathrm|text|textbf|mathbf|operatorname|unit|rm)\{([^{}]*)\}(?:\s*\^\s*(\d))?"
)
_FRAC_NESTED = re.compile(r"\\frac\{([^{}]*)\}\{([^{}]*)\}")
# 单位：同一种单位的几种写法归成一个。两边都写了单位而且不一样，才是不同的答案；
# 只有一边写了单位不算，题目里一般已经说了单位。
_LATIN_UNITS = {
    "mm": "毫米",
    "cm": "厘米",
    "m": "米",
    "km": "千米",
    "g": "克",
    "kg": "千克",
    "s": "秒",
    "min": "分钟",
    "h": "小时",
    "m/s": "米/秒",
    "km/h": "千米/时",
    "°c": "摄氏度",
}
_WORD_UNITS = {
    "公里": "千米",
    "公斤": "千克",
    "时": "小时",
    "分": "分钟",
    "米每秒": "米/秒",
    "千米每小时": "千米/时",
    "公里每小时": "千米/时",
    "℃": "摄氏度",
}
_AFTER_NUMBER = r"(?<=[\d\)\]])\s*"
# 一个字母的单位只有前面隔着空格才算（"5 m"）：紧跟数字的 "5m" 说不准是不是 5 乘 m。
_UNIT_END = re.compile(
    _AFTER_NUMBER + r"(?P<celsius>[°∘]\s*[cC])$"
    r"|" + _AFTER_NUMBER + r"(?P<word>[\u4e00-\u9fff/]+)$"
    r"|" + _AFTER_NUMBER + r"(?P<degree>\^?\s*\\circ|[°∘])(?![a-z])$"
    r"|" + _AFTER_NUMBER + r"(?P<percent>\\%|[%％])$"
    r"|" + _AFTER_NUMBER + r"(?P<latin>km/h|m/s|cm|km|mm|kg|min)(?:\s*\^\s*(?P<latin_power>[23]))?$"
    r"|" + _AFTER_NUMBER + r"(?P<short>[mc]m|km)\s*\^\s*(?P<short_power>[23])$"
    r"|" + _AFTER_NUMBER + r"\s+(?P<letter>[mgsh])(?![a-z])$"
)
# 等式左边的名字：PD、x_1，f(x)，或者 f'(0)。
_NAMED_VALUE = re.compile(
    r"^(?:(?P<plain>[A-Za-z]{1,4}\d*)|(?P<fun>[A-Za-z]'?)\((?P<arg>[-\da-z]+)\))\s*="
)
# 式子前面的话里有这些字，就是在讲条件或者否定，不是在说答案就是这个数。
_CONDITION = re.compile(r"[当若设假或不没非无未则]")
_TOKEN = re.compile(r"\d+(?:\.\d+)?|[A-Za-z]+_\d+|[A-Za-z]+|\*\*|[-+*/^()]")
_VARIABLE = re.compile(r"[A-Za-z](?:_\d+)?")
# 除了单字母的变量，只认这几个名字。
_NAMES = frozenset({"sqrt", "pi", "alpha", "beta", "gamma", "theta", "phi", "lambda", "mu"})
_GREEK = {
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "theta": "θ",
    "phi": "φ",
    "lambda": "λ",
    "mu": "μ",
}
# 一个答案里的几块：用逗号、顿号、"或""和"分开。
# "A,C 两点"里夹在两个点名字中间的逗号不算（后面那个大写字母是单个的，后面不接字母和等号）。
_PIECES = re.compile(r"[,;，；、](?!(?<=[A-Z][,;，；、])[A-Z](?![A-Za-z=]))|或|和|\s+and\s+")
_DIGITS = 60
_TOLERANCE = Decimal("1e-45")
_PI = Decimal(
    "3.1415926535897932384626433832795028841971693993751058209749445923078164062862089986280348253421170679"
)


def _font_unit(match: re.Match) -> str:
    """\\mathrm{m}、\\text{cm}^2 这样的单位换成中文的说法；别的字体命令只把外壳去掉。"""
    unit = _LATIN_UNITS.get(match[1].strip().lower())
    if unit is None:
        return match[1] + (f"^{match[2]}" if match[2] else "")
    if match[2] in ("2", "3") and unit in ("米", "厘米", "毫米", "千米"):
        return ("平方" if match[2] == "2" else "立方") + unit
    return unit


def _peel_unit(text: str) -> tuple[str, str]:
    """答案末尾的单位摘出来：(单位，剩下的式子)。没有单位就是 ("", 原文)。"""
    found = _UNIT_END.search(text)
    if found is None:
        return "", text
    kind = found.lastgroup
    if kind == "celsius":
        unit = "摄氏度"
    elif kind == "word":
        unit = _WORD_UNITS.get(found["word"], found["word"])
    elif kind == "degree":
        unit = "度"
    elif kind == "percent":
        unit = "%"
    elif kind in ("latin", "latin_power"):
        unit = _LATIN_UNITS[found["latin"].lower()]
    elif kind in ("short", "short_power"):
        unit = _LATIN_UNITS[found["short"].lower()]
    else:
        unit = _LATIN_UNITS[found["letter"].lower()]
    power = found["latin_power"] or found["short_power"]
    if power is not None and unit in ("米", "厘米", "毫米", "千米"):
        unit = ("平方" if power == "2" else "立方") + unit
    return unit, text[: found.start()].rstrip()


def _plain(text: str) -> str:
    """去掉排版，把根号和分数写成能算的样子。空白留着：单位和数字之间有没有空格是有用的信息。"""
    text = _LABEL.sub(" ", text)
    text = _SUPERSCRIPT.sub(
        lambda match: "^{" + match[1].translate(_SUPERSCRIPT_DIGITS) + "}", text
    )
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    # 手打的根号（√3、√(3)）换成 \sqrt 的写法，和 LaTeX 的归成一种。
    text = _ROOT_PLAIN.sub(lambda match: "\\sqrt{" + (match[1] or match[2]) + "}", text)
    text = text.replace("√", "\\sqrt")
    for _ in range(2):  # \text{\mathrm{m}} 这种套两层的
        text = _FONT.sub(_font_unit, text)
    text = _DECORATION.sub("", text)
    for _ in range(4):  # 先换最里面那层
        simpler = _ROOT_NESTED.sub(r"sqrt((\1))", _FRAC_NESTED.sub(r"((\1)/(\2))", text))
        if simpler == text:
            break
        text = simpler
    text = _ROOT_BARE.sub(r"sqrt(\1)", text)
    # 分组用的花括号去掉："2^{(\frac{1}{2})}" 已经换成 "2^{((1)/(2))}"。
    text = re.sub(r"(?<!\\)[{}]", "", text)
    text = re.sub(r"\\pi|π", "pi", text)
    for word, letter in _GREEK.items():
        text = text.replace("\\" + word, word).replace(letter, word)
    for dash in ("−", "–", "—", "‒", "―"):
        text = text.replace(dash, "-")
    return (
        text.replace("\\cdot", "*")
        .replace("×", "*")
        .replace("\\times", "*")
        .replace("\\div", "/")
        .replace("÷", "/")
    )


def _sum(text: str) -> tuple[str, str, ast.expr, frozenset[str], str] | None:
    """把一个答案读成一个能算的式子：(单位，量的名字，式子，式子里的字母，式子前面的那句话)。

    只认简单的式子：数、字母、四则运算、乘方、根号、π。
    带 sin、绝对值、不等号的都不认，返回 None。
    前面带一句话的（"建筑物 CD 的高度为 18+6√3"）取后面的式子。
    """
    text = _plain(text).strip().rstrip("。.,;，；")
    unit, text = _peel_unit(text)
    text = text.strip()
    lead = ""
    last = max((index for index, char in enumerate(text) if _PROSE.fullmatch(char)), default=-1)
    if last >= 0:
        # 有条件的、否定的（"当 x=2 时""不是 2"）不取：那不是在说答案就是这个数。
        lead = re.sub(r"\s+", "", text[: last + 1]).lower()
        if _CONDITION.search(lead):
            return None
        text = text[last + 1 :].lstrip("=:：为是，,、")
    if not text:
        return None
    named = _NAMED_VALUE.match(text)
    name = ""
    if named is not None:
        name = (named["plain"] or f"{named['fun']}({named['arg']})").lower()
        text = text[named.end() :].strip()
    if not text:
        return None
    tokens = _TOKEN.findall(text)
    if "".join(tokens) != re.sub(r"\s+", "", text):
        return None
    variables = set()
    pieces: list[str] = []
    for at, token in enumerate(tokens):
        if _VARIABLE.fullmatch(token) or token in _NAMES:
            if token not in ("sqrt", "pi"):
                variables.add(token)
        if at and _glues(tokens[at - 1], token):
            pieces.append("*")
        pieces.append("**" if token == "^" else token)
    try:
        tree = ast.parse("".join(pieces), mode="eval")
        _check(tree.body, variables)
    except (SyntaxError, ValueError):
        return None
    return unit, name, tree.body, frozenset(variables), lead


def _glues(before: str, after: str) -> bool:
    """两个东西挨着写就是相乘："2x""5(\\sqrt3+1)""4\\sqrt3""2\\pi"。"""
    if before == "sqrt":  # 根号后面跟着的是它自己的括号
        return False
    if before in ("pi", ")") or _VARIABLE.fullmatch(before) or before[0].isdigit():
        return after == "(" or after[0].isalpha() or after[0].isdigit()
    return False


def _check(node: ast.AST, variables: set[str]) -> None:
    """只放行数、字母、正负号、四则运算、乘方和根号。别的都不算。"""
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)):
            raise ValueError(node)
    elif isinstance(node, ast.Name):
        if node.id != "pi" and node.id not in variables:
            raise ValueError(node)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        _check(node.operand, variables)
    elif isinstance(node, ast.BinOp) and isinstance(
        node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
    ):
        _check(node.left, variables)
        _check(node.right, variables)
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "sqrt"
        and len(node.args) == 1
        and not node.keywords
    ):
        _check(node.args[0], variables)
    else:
        raise ValueError(node)


def _evaluate(node: ast.AST, values: dict[str, Decimal]) -> Decimal:
    if isinstance(node, ast.Constant):
        return Decimal(str(node.value))
    if isinstance(node, ast.Name):
        return _PI if node.id == "pi" else values[node.id]
    if isinstance(node, ast.UnaryOp):
        value = _evaluate(node.operand, values)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        mine, theirs = _evaluate(node.left, values), _evaluate(node.right, values)
        match node.op:
            case ast.Add():
                return mine + theirs
            case ast.Sub():
                return mine - theirs
            case ast.Mult():
                return mine * theirs
            case ast.Div():
                return mine / theirs
            case ast.Pow():
                # 整数次乘方是精确的；别的次数（根号写在指数上）用对数算，精度差一点也够了。
                if theirs == theirs.to_integral_value() and abs(theirs) < Decimal(10000):
                    return mine ** int(theirs)
                if mine > 0:
                    return (theirs * mine.ln()).exp()
                raise ArithmeticError("负数开方")
    if isinstance(node, ast.Call):
        return _evaluate(node.args[0], values).sqrt()
    raise ValueError("不算这种式子")


def _samples(variables: frozenset[str]) -> list[dict[str, Decimal]]:
    """给式子里的字母各取几组值。同一个名字每次取到的值都一样，比出来的结果是稳定的。

    取 0 到 1 之间、分母是质数的数：不会正好是 0、±1，式子里的分母也就很难正好是 0。
    """
    if not variables:
        return [{}]
    return [
        {
            name: Decimal(101 + (zlib.crc32(name.encode()) + turn) % 889) / Decimal(denominator)
            for name in variables
        }
        for turn, denominator in enumerate((997, 991, 983))
    ]


def _same_written(mine: str, theirs: str) -> bool:
    """一个答案分几块写的（用逗号、"或"分开："x=1 或 x=2""DF=20√3 米，tan∠AFB=1/3"）：
    块数一样，每一块都在对面找得到说的是同一个数的。"""
    left = [piece for piece in _PIECES.split(_plain(mine)) if piece.strip(" .。")]
    right = [piece for piece in _PIECES.split(_plain(theirs)) if piece.strip(" .。")]
    if not left or not right or len(left) != len(right):
        return False
    return all(any(written_differently(piece, other) for other in right) for piece in left)


def written_differently(left: str, right: str) -> bool:
    """两个答案说的是不是同一个数（或同一个式子），只是写法不同。

    "5+5\\sqrt{3}" 和 "5(\\sqrt3+1)"，"10\\,\\mathrm{m}" 和 "10 米"，
    "(4+4\\sqrt3)" 和 "4+4\\sqrt{3}"，"x^2-1" 和 "(x-1)(x+1)"：
    把两边都算出来比，带字母的代入同样的值比两遍。

    两边都写了单位又不一样，或者量的名字不一样（PD 和 BP），是不同的答案。
    不是简单式子的（带 sin、绝对值、不等号、一句话）不在这里比，返回 False。
    """
    mine, theirs = _sum(left), _sum(right)
    if mine is None or theirs is None:
        return False
    my_unit, my_name, my_tree, my_variables, my_lead = mine
    their_unit, their_name, their_tree, their_variables, their_lead = theirs
    if (
        (my_unit and their_unit and my_unit != their_unit)
        or (my_name and their_name and my_name != their_name)
        or (my_variables != their_variables)
        # 两边都写了是哪个量的（"甲种商品进价 1000 元" 和 "甲 1000 元"）：一个要包含另一个。
        or (my_lead and their_lead and my_lead not in their_lead and their_lead not in my_lead)
    ):
        return False
    compared = 0
    for values in _samples(my_variables):
        with localcontext() as context:
            context.prec = _DIGITS
            try:
                mine_value = _evaluate(my_tree, values)
                their_value = _evaluate(their_tree, values)
            except (ArithmeticError, ValueError, KeyError):
                # 正好代在分母是 0 的地方：这一组不算，换下一组。
                continue
            if abs(mine_value - their_value) > _TOLERANCE * max(
                Decimal(1), abs(mine_value), abs(their_value)
            ):
                return False
            compared += 1
    return compared > 0


# ---------- 最值类的答案 ----------

_EXTREMUM_WORDS = ("最大", "最小")
# “n=13”“a_1=5”：谁等于几。
_ASSIGNED = re.compile(
    r"[A-Za-z](?:_\{?[A-Za-z0-9]+\}?)?(?:\([A-Za-z0-9]+\))?\s*=\s*-?\d+(?:\.\d+)?"
)
# 一句话里提到的量：S_n、P、f(x)、f'(x)。单个小写字母是变量，不算。
_QUANTITY_NAME = re.compile(
    r"[A-Z](?:_[A-Za-z0-9]+)?(?:'?\([A-Za-z0-9]+\))?|[a-z]'?\([A-Za-z0-9]+\)"
)
# 式子里的字母连同下标一起去掉，免得下标里的数字被当成答案里的数。
_LETTERS = re.compile(r"[A-Za-z]+(?:_[A-Za-z0-9]+)?")
# 这句话里有这些，意思就不只是“谁等于几的时候取最值”了，不按这条规则比。
_NOT_A_PLAIN_EXTREMUM = re.compile(r"[不没非无未或和<≤≥]|\\le\b|\\ge\b|\\in\b|∈")
# 数字后面跟着的是单位：“169 元”“50 万元”。带着单位的数是和量配着说的，先后一换意思就变了。
_UNIT_AFTER_NUMBER = re.compile(r"\d\s*(?:万|亿|元|角|米|克|吨|秒|升|度|℃|个|人|台|件|[%％])")


def _extremum_words(text: str) -> tuple[str, set[str]]:
    """一句话说的是最大还是最小（都说了或者都没说，就是空串），提到了哪些量。"""
    text = _plain(_LABEL.sub(" ", text))
    kinds = [word for word in _EXTREMUM_WORDS if word in text]
    if len(kinds) != 1:
        return "", set()
    # “n=13”里的 n 是被赋值的名字，先去掉，不算“提到了别的量”。
    return kinds[0], set(_QUANTITY_NAME.findall(_ASSIGNED.sub(" ", text)))


def _extremum_conflict(left: str, right: str) -> bool:
    """两句话说的不是同一件事：一个最大、一个最小；或者最值一样，说的是两个不同的量。"""
    (my_kind, my_names), (their_kind, their_names) = _extremum_words(left), _extremum_words(right)
    if not my_kind or not their_kind:
        return False
    if my_kind != their_kind:
        return True
    return bool(my_names and their_names and my_names != their_names)


def _extremum_facts(text: str) -> tuple[str, list[str], list[str]] | None:
    """最值类的一句话答案里的几样东西：(最大还是最小, 谁等于几, 另外那个数)。

    只认“n=13 时 S_n 取得最大值 169”这一种：谁等于几，另有一个最值。别的样子返回 None，
    交给按写法比的那条路。
    """
    plain = _plain(_LABEL.sub(" ", text))
    kind, _ = _extremum_words(plain)
    if not kind or _NOT_A_PLAIN_EXTREMUM.search(plain) or _UNIT_AFTER_NUMBER.search(plain):
        return None
    rest = _ASSIGNED.sub(" ", plain)
    assigned = [match.replace(" ", "") for match in _ASSIGNED.findall(plain)]
    numbers = _NUMBER_TOKEN.findall(_LETTERS.sub(" ", rest))
    # 要有“谁等于几”，另外最多一个数；数多了就和量配着说，先后是有讲究的。
    if not assigned or len(numbers) > 1:
        return None
    return kind, sorted(assigned), sorted(numbers)


def _extremum_agree(left: str, right: str) -> bool:
    """“当 n=13 时 S_n 取得最大值 169”和“最大值为 169，此时 n=13”说的是同一件事。

    要对得上的是：都是最大（或者都是最小）、谁等于几一样、另外那个数一样。
    提到了量的名字的，只有一边提到不算不同；两边都提到得是同一个。
    """
    if _extremum_conflict(left, right):
        return False
    mine, theirs = _extremum_facts(left), _extremum_facts(right)
    return mine is not None and mine == theirs
