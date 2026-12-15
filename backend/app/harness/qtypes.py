# 作者: Niles Yang，商用必究
"""练习卷的题型：照上海中考、高考卷面上有的题型来，一科一张目录，家长挑着组合。

这里只定题型长什么样、给出题员和验题员的要求、答案怎么对，全是代码，不问模型。
- 单题围着知识点出：默写、选择、填空、解答这类，一道题考一个薄弱点；
- 成套的是一道题带一组小题，或者一整篇材料：阅读、完形、作文这类，不硬绑某一个知识点，
  挑好的薄弱点只当选材的范围（这一篇可以顺带考到它们）；
- 答案怎么核对：答案唯一的题型，验题员独立做，答案由代码逐项对；答案不唯一的题型（阅读、作文、
  简答），验题员先自己做一遍，再核对出题员给的参考答案。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.harness.text import answer_key, answers_agree

# 答案怎么对：text 一个答案，整句对；letters 选择题，对选项字母；parts 按小问编号逐个对；
# review 答案不唯一，验题员核对参考答案，代码只对其中选择题那种小题的字母。
TEXT, LETTERS, PARTS, REVIEW = "text", "letters", "parts", "review"
JUNIOR, SENIOR = "中考", "高考"


@dataclass(frozen=True)
class QType:
    code: str
    name: str
    note: str  # 给家长看的一句话
    ask: str  # 给出题员的格式要求
    check: str
    single: bool = True  # 单题围着知识点出；False 是成套的
    count: int = 1  # 选上它，默认出几道
    most: int = 1  # 最多出几道
    fits: tuple[str, ...] = ()  # 知识点的名字以这些开头的，最配这个题型
    work: str = "blank"  # 纸上怎么留作答的地方
    lines: int = 0  # 留几行（work 是 lines 或者 essay 的时候）

    @property
    def group(self) -> bool:
        return not self.single

    @property
    def short_answer(self) -> bool:
        """只答短答案的题型：选择、填空、多选。档位说明里“分几个小问”对它不适用。"""
        return self.single and self.work == "short"

    def shown(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "note": self.note,
            "single": self.single,
            "count": self.count,
            "most": self.most,
        }


def _one(
    code: str,
    name: str,
    note: str,
    ask: str,
    check: str,
    *,
    fits: tuple[str, ...] = (),
    work: str = "blank",
    lines: int = 0,
) -> QType:
    return QType(code, name, note, ask, check, True, 1, 1, fits, _work(work, lines), lines)


def _work(work: str, lines: int) -> str:
    """说了留几行、没说怎么留的，就是留这么多行横线。"""
    return "lines" if lines and work == "blank" else work


def _set(
    code: str,
    name: str,
    note: str,
    ask: str,
    check: str,
    *,
    count: int = 1,
    most: int = 1,
    work: str = "blank",
    lines: int = 0,
) -> QType:
    return QType(code, name, note, ask, check, False, count, most, (), _work(work, lines), lines)


_STEPS = "solution_steps 一问一步写参考答案，final_answer 按小问写全，写成“(1) …；(2) …”。"
_LETTERS = "final_answer 写成“(1) B；(2) C”这样的，按小问写全。"

CHOICE = _one(
    "choice",
    "选择题",
    "四个选项里选一个，围着知识点出",
    "四个选项 A、B、C、D 各占一行，只有一个正确；错的选项要像是真会算错的，不要一望而知。"
    "题干只写题目和选项。solution_steps 用两三步写清怎么得到答案、别的选项错在哪。"
    "final_answer 只写选项字母。",
    LETTERS,
    work="short",
)
FILL = _one(
    "fill",
    "填空题",
    "直接写出结果，围着知识点出",
    "题干里用 ______ 表示要填的空，只留一个空；要填的是一个数、一个式子或者一句话，答案唯一。"
    "solution_steps 用三到五步写清怎么得出来的。final_answer 只写空里该填的内容。",
    TEXT,
    work="short",
)
SOLVE = _one(
    "solve",
    "解答题",
    "要写出过程的题，围着知识点出",
    "计算、证明、应用、探究都算，要写过程。可以有 (1)(2)(3) 这样的小问，小问之间前后有联系。"
    "几何题可以配图（在 figure 里说要哪种图）：图里的点和线、位置关系、已知的长度和角度，"
    "照样在题目文字里一条一条写清。",
    TEXT,
)
MULTI = _one(
    "multi",
    "多选题",
    "四个选项里有两个或三个对，全部选对才算对",
    "四个选项 A、B、C、D 各占一行，其中两个或者三个正确；全部选对才算对，错的选项要像是真会算错的。"
    "题干只写题目和选项。solution_steps 逐步写清每个选项对不对、为什么。"
    "final_answer 把正确的字母都写上，用“、”分开。",
    LETTERS,
    work="short",
)

MATH = [CHOICE, FILL, SOLVE]

PHYSICS_JUNIOR = [
    CHOICE,
    _one(
        "fill",
        "填空题",
        "填一个数（带单位）或者一句话",
        "题干里用 ______ 表示要填的空，留一到两个空；两个空写成 (1)(2)。要填的是数值（带单位）、"
        "一个物理量或者一句话，答案唯一。solution_steps 用三到五步写清依据和算法。"
        "final_answer 只写空里该填的内容，两个空按 (1)(2) 写全。",
        PARTS,
        work="short",
    ),
    _one(
        "draw",
        "作图题",
        "画光线、力臂、电路图这些图",
        "光线、力臂、力的示意图、电路连接这类题。用文字把图画清楚：图里已经有什么，"
        "要他画什么、画在哪里。solution_steps 写清作图的依据。"
        "final_answer 用文字写清图该怎么画（方向、位置、经过哪一点）。",
        REVIEW,
        work="grid",
    ),
    _set(
        "lab",
        "实验题",
        "一个实验配几道小问：读数、操作、分析数据、得出结论",
        "一道实验题：给出实验目的、器材、步骤或者数据（表格照写），配 3 到 5 个小问：读数、操作、"
        "分析数据得出结论、评估误差或者改进。小问编号 (1)(2)(3)。" + _STEPS,
        REVIEW,
        lines=8,
    ),
    _one(
        "calc",
        "计算题",
        "要写公式、代入数据的计算题",
        "一道计算题，2 到 4 个小问，前后有联系；要写出公式、代入数据和单位。小问编号 (1)(2)。",
        TEXT,
    ),
]
PHYSICS_SENIOR = [
    CHOICE,
    MULTI,
    PHYSICS_JUNIOR[1],
    PHYSICS_JUNIOR[3],
    PHYSICS_JUNIOR[4],
]

CHEMISTRY = [
    CHOICE,
    _one(
        "fill",
        "填空题",
        "填化学式、化学方程式、仪器或者现象",
        "题干里用 ______ 表示要填的空，留一到两个空；两个空写成 (1)(2)。"
        "要填的是化学式、化学方程式、"
        "仪器名称、实验现象或者一句话，答案唯一；化学方程式必须配平。solution_steps 写清依据。"
        "final_answer 只写空里该填的内容，两个空按 (1)(2) 写全。",
        PARTS,
        work="short",
    ),
    _set(
        "brief",
        "简答题",
        "用一段话解释现象、说明理由",
        "用一段话回答的题：解释现象、说明理由、比较方案的好坏。给出情境和要回答的问题。"
        "solution_steps 分点写清非有不可的要点，final_answer 把这些要点连成一段话。",
        REVIEW,
        lines=5,
    ),
    _set(
        "lab",
        "实验题",
        "气体制取、检验鉴别、探究：一个实验配几道小问",
        "气体的制取与收集、物质的检验与鉴别、除杂、探究某个因素：给出流程、装置或者数据的文字描述"
        "（表格照写），配 3 到 5 个小问。小问编号 (1)(2)(3)。"
        + _STEPS
        + "参考答案里的化学方程式必须配平。",
        REVIEW,
        lines=8,
    ),
    _one(
        "calc",
        "计算题",
        "溶质质量分数、按化学方程式计算",
        "溶质质量分数、根据化学方程式的计算：2 到 3 个小问，前后有联系；写出公式和代入过程。"
        "小问编号 (1)(2)。",
        TEXT,
    ),
]

# 2025 年起上海高考物理、化学等级考的卷面变了：不分选择题、填空题，整卷是几道综合题，
# 每道围绕一个情境，下面的小问有选择、填空、计算、简答（物理还有作图、论证）。
# 练习卷和模拟卷都用这两个。
PHYSICS_THEME = _set(
    "theme",
    "综合题",
    "围绕一个情境配几道小问：选择、填空、作图、计算、简答",
    "一道综合题：围绕一个真实的情境（科技装置、生活现象、体育运动、交通运输、生产实际都行），给出必要的文字、数据，"
    "表格和图像要用文字一条一条写清楚；配 6 到 8 个小问，由易到难、前后有联系：前一两个小问是选择题"
    "（四个选项 A、B、C、D 各占一行，写明是单选还是多选），"
    "中间是填空（一个数带单位、一个物理量或者一句话）"
    "和作图（用文字把图画清楚），后面是要写出公式、代入数据的计算题和简答、论证题。"
    "小问编号 (1)(2)(3)。" + _STEPS,
    REVIEW,
    lines=12,
)
CHEM_THEME = _set(
    "theme",
    "综合题",
    "围绕一个情境配几道小问：选择、填空、简答、计算",
    "一道综合题：围绕一个真实的情境（工业生产、生活现象、科技进展、实验探究都行），给出必要的文字、数据、流程或者表格"
    "（表格照写）；配 6 到 8 个小问，由易到难、前后有联系："
    "前一两个小问是选择题（四个选项 A、B、C、D 各占一行，"
    "写明是单选还是多选），中间是填空（化学式、化学方程式、仪器、现象或者一个数），后面是简答（用一段话说明理由）"
    "和计算。小问编号 (1)(2)(3)。" + _STEPS + "参考答案里的化学方程式必须配平。",
    REVIEW,
    lines=12,
)

CHINESE_JUNIOR = [
    _one(
        "recite",
        "默写",
        "古诗文默写：给上句写下句",
        "古诗文默写，四小题一组，写成 (1) 到 (4)：给上句写下句、给下句补上句，或者给出篇目和要求"
        "让他写出句子。每题画一条横线 ______ 表示要默写的地方。答案按教材原文一字不差，标点照原文。"
        "solution_steps 每题一步，写明句子出自哪一篇。"
        "final_answer 按小问写全，每题只写空里该填的句子。",
        PARTS,
        fits=("古诗文默写", "古诗词曲默写", "课外古诗词诵读"),
        work="lines",
        lines=5,
    ),
    _one(
        "basics",
        "基础知识",
        "字音字形、词语成语、病句、文学常识的选择题",
        "字音字形、词语成语的意思和使用、病句修改、标点、修辞、文学文化常识。出成两道选择题，"
        "写成 (1) 到 (2)，每题四个选项 A、B、C、D，只有一个正确；错的选项要像是真会弄错的。"
        "solution_steps 每题一步写依据。" + _LETTERS,
        PARTS,
        fits=("字词积累",),
        work="short",
    ),
    _set(
        "classical",
        "文言文阅读",
        "一篇文言文配几道小问：解释加点词、翻译、内容理解",
        "课内学过的或者课外的浅易文言文，一百五十字上下，生僻的字加注释；配 4 到 6 道小题："
        "解释加点词、翻译句子、断句、内容理解。加点词用「」标出来。" + _STEPS,
        REVIEW,
        lines=8,
    ),
    _set(
        "poetry",
        "古诗词鉴赏",
        "一首古诗词配几道小问：内容、情感、赏析名句",
        "一首课内或者课外的古诗词，配 3 到 4 道小题：理解内容、把握情感、赏析名句。" + _STEPS,
        REVIEW,
        lines=5,
    ),
    _set(
        "modern",
        "现代文阅读",
        "一篇课外文章配几道小问：概括、理解词句、分析写法",
        "一篇课外文章，六百到一千字，记叙文、散文、说明文、议论文都可以；"
        "配 5 到 7 道小题：概括内容、"
        "理解词句、分析写法、联系自己谈感受或者启示。solution_steps 一问一步写参考答案，"
        "谈感受的小题写出要答到的要点，final_answer 按小问写全。",
        REVIEW,
        count=2,
        most=4,
        lines=10,
    ),
    _set(
        "novels",
        "名著阅读",
        "一段名著选段配几道小问：情节、人物、主题",
        "从统编教材要求读的名著里选一段，两三百字，照原著写，不能编造；配 3 到 4 道小题：情节内容、"
        "人物形象、主题理解、和整本书别的情节的联系。" + _STEPS,
        REVIEW,
        lines=6,
    ),
    _set(
        "use",
        "综合运用",
        "围绕一个活动主题给几则材料：拟标语、设计活动、补写句子",
        "围绕一个主题的活动情境（班级活动、校园宣传、社区实践），给两三则材料；配 3 到 4 道小题："
        "拟标题或者标语、设计活动方案、补写句子、口语交际、修改文稿。" + _STEPS,
        REVIEW,
        lines=6,
    ),
    _set(
        "writing",
        "作文",
        "命题、半命题或者材料作文，写记叙文，六百字左右",
        "一道作文题：命题作文、半命题作文或者材料作文，写记叙文为主，六百字左右。题目后面写清要求。"
        "solution_steps 先用两三步写审题：题目要写什么、可以选什么材料、详略怎么安排。"
        "final_answer 写一篇范文，六百字左右，分段写。",
        REVIEW,
        work="essay",
        lines=22,
    ),
]
CHINESE_SENIOR = [
    _one(
        "recite",
        "默写",
        "给篇目和意思，写出句子",
        "按要求填空，四小题一组，写成 (1) 到 (4)：给出篇目和句子的意思，让他写出句子。"
        "每题画一条横线 ______ 表示要默写的地方。答案按教材原文一字不差，标点照原文。"
        "solution_steps 每题一步，写明句子出自哪一篇。"
        "final_answer 按小问写全，每题只写空里该填的句子。",
        PARTS,
        fits=("古诗文默写", "古诗词曲默写", "课外古诗词诵读"),
        work="lines",
        lines=5,
    ),
    _one(
        "basics",
        "基础知识",
        "字音字形、词语使用、病句、排序、文学常识的选择题",
        "字音字形、词语和成语的使用、病句修改、句子排序、文学文化常识。"
        "出成两道选择题，写成 (1) 到 (2)，"
        "每题四个选项 A、B、C、D，只有一个正确；错的选项要像是真会弄错的。"
        "solution_steps 每题一步写依据。" + _LETTERS,
        PARTS,
        fits=("字词积累",),
        work="short",
    ),
    _set(
        "classical",
        "文言文阅读",
        "课外文言文配几道小问：断句、实词、翻译、内容分析",
        "课外的文言文，三百字上下，加注释；配 5 到 6 道小题：断句、实词解释、翻译句子、内容分析、"
        "文学文化常识。加点词用「」标出来。" + _STEPS,
        REVIEW,
        lines=8,
    ),
    _set(
        "poetry",
        "古诗词鉴赏",
        "一首课外古诗词配几道小问：内容、情感、赏析",
        "一首课外古诗词，配 3 到 4 道小题：理解内容、把握情感、赏析写法或者名句。" + _STEPS,
        REVIEW,
        lines=5,
    ),
    _set(
        "modern",
        "现代文阅读",
        "一篇课外文章配几道小问：论说类、文学类",
        "一篇课外文章，一千二百字上下：论说类（社科文章、评论）和文学类（散文、小说）都可以；"
        "配 4 到 6 道小题：筛选概括信息、分析思路、赏析语言、评析探究。" + _STEPS,
        REVIEW,
        count=2,
        most=4,
        lines=10,
    ),
    _set(
        "writing",
        "作文",
        "命题或者材料作文，议论文为主，不少于八百字",
        "一道作文题：命题作文或者材料作文，议论文为主，也可以写记叙文，不少于八百字。"
        "题目后面写清要求。solution_steps 先用两三步写审题：题目要写什么、中心论点可以怎么立、"
        "用什么材料论证。final_answer 写一篇范文，八百字左右，分段写。",
        REVIEW,
        work="essay",
        lines=26,
    ),
]

_LISTEN = (
    "听力材料写在 solution_steps 的第一步，用「听力材料：」开头，一段对话或者短文一条；"
    "家长照着读两遍。材料要口语化，长度和这个年级教材的听力差不多，题目里不能出现材料里的原句。"
    "stem 只写每题的题干和选项，小题编号 (1) 起。"
)
ENGLISH_JUNIOR = [
    _set(
        "listening",
        "听力",
        "家长照着材料读，孩子听一道小题选答案",
        "一个听力小节，5 道小题：两段对话（每段一到两轮）和一篇短文，每题三个选项 A、B、C，三选一。"
        + _LISTEN
        + _LETTERS,
        REVIEW,
        work="none",
    ),
    _one(
        "grammar",
        "语法与词汇选择",
        "一句一空的单项选择",
        "一道单项选择题：四个选项 A、B、C、D，考这个知识点；题干是一个句子或者一段简短对话，"
        "空格用 ______ 表示，选项各占一行。solution_steps 用两三步写清为什么选它。"
        "final_answer 只写选项字母。",
        LETTERS,
        fits=("语法",),
        work="short",
    ),
    _set(
        "forms",
        "词形转换",
        "五个句子，用括号里所给词的适当形式填空",
        "五个句子，每句一个空，括号里给出所给单词，用它的适当形式填空。每句考一个语法点，"
        "从可以顺带考到的知识点里挑，五句不要重样。小题编号 (1) 到 (5)。"
        "final_answer 每句只写空里该填的词，按小问写全。",
        PARTS,
        lines=5,
    ),
    _set(
        "rewrite",
        "句型转换",
        "五个句子按要求改写，每空一词",
        "五个句子，每句按要求改写，保持原意，每空格限填一词；要求写在句子后面的括号里"
        "（改成否定句、一般疑问句、对划线部分提问、同义句转换这些）。改写后已经给出的开头照写，"
        "空格用 ______ 表示。小题编号 (1) 到 (5)。答案必须唯一。"
        "final_answer 每句写出填进空格的词，按小问写全。",
        PARTS,
        lines=5,
    ),
    _set(
        "box",
        "选词填空",
        "方框里九个词，选八个填进短文，每个只能用一次",
        "一段短文，八个空，空格用 (1) 到 (8) 编号；方框里有九个单词或者词组，编号 A 到 I，"
        "每个只能用一次，有一个是多余的。方框写在短文后面，一项一行。" + _LETTERS,
        PARTS,
        work="none",
    ),
    _set(
        "cloze",
        "完形填空",
        "一篇短文挖十个空，每空四选一",
        "一篇短文，十个空，空格用 (1) 到 (10) 编号；每空四个选项 A、B、C、D，四选一，"
        "每空的四个选项写成一行（A. …　B. …　C. …　D. …），"
        "照真题的卷面按 (1) 到 (10) 逐行排在短文后面。" + _LETTERS,
        PARTS,
        work="none",
    ),
    _set(
        "reading",
        "阅读理解",
        "一篇短文配五道小题：选择为主，也可以有回答问题",
        "一篇课外短文，预备班两百词上下，年级高一些再加长；配 5 道小题：三到四道选择题（三选一或者"
        "四选一），一到两道根据短文回答问题。"
        "回答问题的小题答案要能在原文里找到依据，一般一句话答完。"
        "小题编号 (1) 到 (5)。solution_steps 一问一步写参考答案，选择题写明在原文哪里找到依据，"
        "final_answer 按小问写全。",
        REVIEW,
        count=2,
        most=4,
        lines=6,
    ),
    _set(
        "initials",
        "首字母填空",
        "一篇短文挖十个空，每空给了首字母",
        "一篇短文，十个空，每个空的首字母已经给出，填一个词使短文通顺，每个空的答案必须唯一。"
        "空格写成“(1) s______”这样，编号 (1) 到 (10)。"
        "final_answer 每个空只写完整的那个词，按小问写全。",
        PARTS,
        work="none",
    ),
    _set(
        "writing",
        "作文",
        "记叙文或者书信、邮件，不少于六十词",
        "一道作文题：记叙文、书信、邮件、倡议书都可以，不少于六十词；"
        "给出情境和两三点必须写到的要求。"
        "solution_steps 先用两三步写审题：人称、时态、每一要点怎么展开。"
        "final_answer 写一篇范文，六十到八十词。",
        REVIEW,
        work="essay",
        lines=14,
    ),
]
ENGLISH_SENIOR = [
    _set(
        "listening",
        "听力",
        "家长照着材料读，孩子听一道小题选答案",
        "一个听力小节，6 道小题：两段对话和两篇短文，每题四个选项 A、B、C、D，四选一。"
        + _LISTEN
        + _LETTERS,
        REVIEW,
        work="none",
    ),
    _set(
        "grammarfill",
        "语法填空",
        "一篇短文挖十个空，有的给词、有的不给",
        "一篇短文，十个空，空格用 (1) 到 (10) 编号。有的空后面括号里给了单词，用它的适当形式填空；"
        "没有给词的空填一个词（冠词、介词、连词、代词、助动词这些）。每个空的答案必须唯一。"
        "final_answer 每个空只写填的那个词，按小问写全。",
        PARTS,
        work="none",
    ),
    _set(
        "box",
        "选词填空",
        "方框里十一个词，选十个填进短文，每个只能用一次",
        "一篇短文，十个空，空格用 (1) 到 (10) 编号；方框里有十一个单词或者词组，编号 A 到 K，"
        "每个只能用一次，有一个是多余的。方框写在短文后面，一项一行。" + _LETTERS,
        PARTS,
        work="none",
    ),
    _set(
        "cloze",
        "完形填空",
        "一篇短文挖十五个空，每空四选一",
        "一篇短文，十五个空，空格用 (1) 到 (15) 编号；每空四个选项 A、B、C、D，四选一，"
        "每空的四个选项写成一行（A. …　B. …　C. …　D. …），"
        "照真题的卷面按 (1) 到 (15) 逐行排在短文后面。" + _LETTERS,
        PARTS,
        work="none",
    ),
    _set(
        "reading",
        "阅读理解",
        "一篇短文配四到五道选择题",
        "一篇课外文章，三百词上下；配四到五道小题，都是选择题，四个选项 A、B、C、D，四选一，"
        "考细节理解、推理判断、主旨大意、词义猜测。小题编号 (1) 起。" + _LETTERS,
        PARTS,
        count=2,
        most=4,
        lines=5,
    ),
    _set(
        "sixfour",
        "六选四",
        "短文里挖四个句子，六个句子里选四个填回去",
        "一篇短文，挖掉四个句子，空格用 (1) 到 (4) 编号；短文后面给出六个句子 A 到 F，"
        "其中两个是多余的，选四个填回去，使短文通顺完整。" + _LETTERS,
        PARTS,
        lines=4,
    ),
    _set(
        "summary",
        "概要写作",
        "读完一篇短文，写六十词左右的内容概要",
        "一篇三百词左右的文章，读后写一篇六十词左右的内容概要，不得照抄原文的句子。"
        "solution_steps 先一步一步写出每段的要点，final_answer 写一篇六十词左右的范文。",
        REVIEW,
        lines=8,
    ),
    _set(
        "translate",
        "翻译",
        "四句中文译成英文，每句要用上给定的词",
        "四句中文，译成英文，写成 (1) 到 (4)；"
        "每句后面用括号给出必须用到的单词或者词组（括号里用英文）。"
        "四句的长短由易到难。final_answer 每句只写英文译文，必须用上括号里的词。",
        REVIEW,
        lines=6,
    ),
    _set(
        "writing",
        "作文",
        "议论文、应用文或者记叙文，不少于八十词",
        "一道作文题：议论文、应用文（书信、邮件、发言稿）或者记叙文，不少于八十词；"
        "给出情境和必须写到的要点。solution_steps 先用两三步写审题：人称、时态、每一要点怎么展开。"
        "final_answer 写一篇范文，八十到一百词。",
        REVIEW,
        work="essay",
        lines=16,
    ),
]

# ---------- 历史、地理、生命科学、思想政治 ----------
# 读材料、读图表、读地图的题，围着知识点出；答案多半不唯一，由验题员核对参考答案。
MATERIAL = _one(
    "material",
    "材料分析题",
    "给一段材料，回答两三个问题",
    "给出一段材料（文字史料、文献、时政、社会现象、图表、地图、数据都行；图表、地图和数据用文字或者表格写清楚），"
    "提 2 到 3 个由浅入深的问题：先从材料里概括，再结合所学说明，最后谈认识或者评价。"
    "小问编号 (1)(2)(3)。" + _STEPS,
    REVIEW,
    lines=8,
)
DISCUSS = _one(
    "discuss",
    "论述题",
    "围绕一个观点写一段短文，有观点、有依据、有结论",
    "给出一个观点、主题或者两则不同的看法，请他表明观点、举出两三个学过的依据、得出结论，"
    "写一段 150 到 250 字的短文。"
    "solution_steps 列出可以用的观点和依据，final_answer 写一篇范文。",
    REVIEW,
    work="essay",
    lines=14,
)
HUMAN_THEME = _set(
    "theme",
    "综合题",
    "围绕一则材料配几道小问：选择、填空、概括、说明、论述",
    "一道综合题：围绕一个主题给出一则或者几则材料（史料、文献、时政、社会现象、图表、地图、实验数据都行；"
    "图表、地图和数据用文字或者表格写清楚），配 5 到 7 个由浅入深的小问：前一两个是选择题"
    "（四个选项 A、B、C、D 各占一行，只有一个正确），接着是填空和概括，"
    "后面是结合材料说明理由、比较评价，最后一问要写出自己的认识和论证。"
    "小问编号 (1)(2)(3)。" + _STEPS,
    REVIEW,
    lines=14,
)
HISTORY_JUNIOR = [CHOICE, FILL, MATERIAL, CHEMISTRY[2]]
HISTORY_SENIOR = [CHOICE, FILL, MATERIAL, CHEMISTRY[2], HUMAN_THEME, DISCUSS]
POLITICS_JUNIOR = [CHOICE, FILL, CHEMISTRY[2], HUMAN_THEME]
POLITICS_SENIOR = [CHOICE, FILL, MATERIAL, CHEMISTRY[2], HUMAN_THEME, DISCUSS]
GEOGRAPHY_JUNIOR = [CHOICE, FILL, MATERIAL, CHEMISTRY[2]]
GEOGRAPHY_SENIOR = [CHOICE, FILL, MATERIAL, CHEMISTRY[2], HUMAN_THEME]
BIOLOGY_JUNIOR = [CHOICE, FILL, CHEMISTRY[2], PHYSICS_JUNIOR[3]]
BIOLOGY_SENIOR = [CHOICE, MULTI, FILL, CHEMISTRY[2], PHYSICS_JUNIOR[3], HUMAN_THEME]

# 每个学段、每一科的题型，按卷面上的先后排。
CATALOGUE: dict[str, dict[str, list[QType]]] = {
    JUNIOR: {
        "math": MATH,
        "physics": PHYSICS_JUNIOR,
        "chemistry": CHEMISTRY,
        "chinese": CHINESE_JUNIOR,
        "english": ENGLISH_JUNIOR,
        "history": HISTORY_JUNIOR,
        "politics": POLITICS_JUNIOR,
        "geography": GEOGRAPHY_JUNIOR,
        "biology": BIOLOGY_JUNIOR,
    },
    SENIOR: {
        "math": MATH,
        # 综合题排在实验题后面、计算题前面：练习卷上理科的计算题照旧排在最后。
        "physics": [*PHYSICS_SENIOR[:-1], PHYSICS_THEME, PHYSICS_SENIOR[-1]],
        "chemistry": [*CHEMISTRY[:-1], CHEM_THEME, CHEMISTRY[-1]],
        "chinese": CHINESE_SENIOR,
        "english": ENGLISH_SENIOR,
        "history": HISTORY_SENIOR,
        "politics": POLITICS_SENIOR,
        "geography": GEOGRAPHY_SENIOR,
        "biology": BIOLOGY_SENIOR,
    },
}

# 纸上作答的地方留多大：blank 一大块；short 两三行；lines 按题型说的行数；grid 一块方格（作图题）；
# essay 一篇作文的地方；none 不留。
WORKS = ("blank", "short", "lines", "grid", "essay", "none")


def stage_of(grade: int) -> str:
    """预备班到初三照中考的题型出，高一以上照高考的。"""
    return JUNIOR if grade <= 9 else SENIOR


def types_of(subject: str, stage: str) -> list[QType]:
    return CATALOGUE[stage][subject]


def get(code: str, subject: str, stage: str) -> QType | None:
    return next((item for item in types_of(subject, stage) if item.code == code), None)


def subjective_names(subject: str, stage: str) -> frozenset[str]:
    """这一科、这个学段里答案不唯一的题型叫什么（作文、阅读、简答）。

    录卷时标注员报的是题型的名字，照它判断卷面上哪道题按采分点批（见 papers.open_ended）。
    """
    return frozenset(item.name for item in types_of(subject, stage) if item.check == REVIEW)


def suits(item: QType, kp_name: str) -> bool:
    """这个题型配不配这个知识点：名字以题型说的那几个开头的就是配的；题型没说的，配所有的。"""
    return not item.fits or kp_name.startswith(item.fits)


def work_of(item: QType | None) -> tuple[str, int]:
    """这一题在纸上留多大的作答地方。没说题型的，照解答题留一大块。"""
    return (item.work, item.lines) if item is not None else ("blank", 0)


@dataclass(frozen=True)
class Form:
    """练习卷上这一道题按什么题型出、围绕什么选材。"""

    qtype: QType
    focus: str = ""  # 成套的题型：这一篇优先围绕的知识点
    pool: list[str] = field(default_factory=list)  # 可以顺带考到的知识点
    serial: int = 1  # 同一种题型，这是本卷第几道
    of: int = 1  # 本卷一共几道
    # 补充要求（模拟卷按真题定的：这一组出几道小题、都是选择题）；和题型里说的不一样时以它为准
    brief: str = ""

    @property
    def tied(self) -> bool:
        """是不是围着知识点出的单题。"""
        return self.qtype.single

    def text(self) -> str:
        """给出题员看的“题型”那一节。"""
        asked = f"## 题型：{self.qtype.name}（这一道题按它来出）\n{self.qtype.ask}"
        if self.qtype.check == REVIEW:
            asked += (
                "\n这一道和平时不同：平时只出答案唯一的题，这一道照上面的题型来，"
                "赏析、谈感受、回答问题、作文这类答案不唯一的小题照出。"
            )
        elif self.tied:
            asked += (
                "\n题型和知识点不完全对得上的时候，按知识点的内容来出这个题型，不要换成别的知识点。"
            )
        if self.of > 1:
            asked += (
                f"\n本卷一共出 {self.of} 道「{self.qtype.name}」，这是第 {self.serial} 道："
                "选材、考点要和别的几道错开。"
            )
        if self.brief:
            asked += f"\n## 这一道题的补充要求\n{self.brief}\n"
            asked += "和上面题型里说的不一样的地方，以这里为准。"
        return asked


class QTypeError(Exception):
    """题型没勾对。话是给家长听的，界面直接显示。"""


def resolve(counts: dict[str, int], subject: str, stage: str) -> list[tuple[QType, int]]:
    """家长勾的题型、每种出几道，按卷面上的先后排。勾错了在这里拦下。"""
    catalogue = types_of(subject, stage)
    if set(counts) - {item.code for item in catalogue}:
        raise QTypeError("有题型这一科不考，换一个试试")
    wanted = []
    for item in catalogue:
        count = counts.get(item.code, 0)
        if not count:
            continue
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise QTypeError(f"「{item.name}」至少出 1 道")
        if count > item.most:
            raise QTypeError(f"「{item.name}」最多出 {item.most} 道")
        wanted.append((item, count))
    return wanted


def pick(singles: list[QType], kp_name: str, round_: int, at: int) -> QType:
    """一个知识点的第 round 道题（从 0 数）用勾上的哪个单题题型。at 是它是挑的第几个知识点。

    配这个知识点的题型（默写配“古诗文默写”）排在最前：每个知识点先出配的；
    剩下的几道在其余的题型里轮着来，几个知识点一起把每种题型都出到。
    """
    mine = sorted(singles, key=lambda kind: not suits(kind, kp_name))
    fitting = sum(1 for kind in mine if suits(kind, kp_name))
    if fitting == len(mine):
        # 都配：几个知识点错开来，一起把每种题型都出到。
        return mine[(at + round_) % len(mine)]
    if round_ < fitting:
        return mine[round_]
    return mine[fitting + (at + round_ - fitting) % (len(mine) - fitting)]


# ---------- 对答案 ----------

DIFFERENT = "两边对不上"
COUNT_OFF = "两边的小题数不一样"
# 一句答案开头的选项字母：“B”“A、C”“B. because”；后面接着别的词的不算（“A dog”不是选项）。
# 后面只能接句读（“B；”“A、C”），或者一个点、冒号再接选项内容（“B. because”）。
_HEAD = re.compile(r"^\s*([A-K](?:\s*[、,，和或]?\s*[A-K])*)(?=[.。:：)）\-—]|[\s;；]*$)")
_LETTER = re.compile(r"[A-K]")
# 小问的编号：(1)（2）、1. 2.、3、4．
_ROW = re.compile(
    r"[(（]\s*(\d{1,2})\s*[)）]|(?<![\d.])(\d{1,2})[.、．](?=\s|$|[A-K](?:[\s、,，;；]|$))"
)
# 连着写的答案：“1-5 BACAD 6-10 CCDAB”里的题号范围。
_RANGE = re.compile(r"\d{1,2}\s*[-–~至]\s*\d{1,2}\s*[题空]?")
_ONLY_LETTERS = re.compile(r"^[A-K\s、,，;；/]+$")
# 翻译题每句后面括号里给的词。
_GIVEN = re.compile(r"[（(]([^()（）]+)[)）]\s*(?:[。.]|$)")


def head(answer: str) -> list[str]:
    """一句答案开头的选项字母；不是选项答案的返回空。"""
    found = _HEAD.match(answer)
    return _LETTER.findall(found[1]) if found else []


def _cells(answer: str, *, letters: bool) -> list[str]:
    """一份最终答案拆成一个个要对的格子：编了号的按编号拆，没编号的整个算一格。

    选择类的答案没编号又只有字母（“BACAD”“1-5 BACAD 6-10 CCDAB”）时，一个字母算一格。
    """
    answer = answer.strip()
    marks = list(_ROW.finditer(answer))
    if not marks:
        rest = _RANGE.sub(" ", answer) if letters else ""
        if rest.strip() and _ONLY_LETTERS.match(rest):
            return _LETTER.findall(rest)
        return [answer] if answer else []
    return [
        answer[
            mark.end() : marks[index + 1].start() if index + 1 < len(marks) else len(answer)
        ].strip()
        for index, mark in enumerate(marks)
    ]


def _same(one: str, two: str) -> bool:
    """两个格子是不是同一个答案：都是选项字母就对字母，别的话整句比。"""
    mine, theirs = head(one), head(two)
    if mine and theirs:
        return set(mine) == set(theirs)
    if answers_agree(one, two):
        return True
    # 英文答案句首大小写常常不一样（“Has he…”对“has he…”）。
    return one.isascii() and two.isascii() and answers_agree(one.lower(), two.lower())


def _wrong(mine: list[str], theirs: list[str]) -> list[int]:
    """逐格比，哪几格没对上。两边格数一样。"""
    return [
        at for at, (one, two) in enumerate(zip(mine, theirs, strict=True), 1) if not _same(one, two)
    ]


def _said(bad: list[int], single: bool) -> str:
    if not bad:
        return ""
    return DIFFERENT if single else f"第 {'、'.join(str(at) for at in bad)} 题对不上"


def agree(check: str, left: str, right: str) -> str:
    """出题员和验题员的最终答案，按题型对一遍。对上了返回空串，对不上返回一句话。"""
    if check == REVIEW:
        return ""
    letters = check != TEXT
    mine, theirs = _cells(left, letters=letters), _cells(right, letters=letters)
    if len(mine) != len(theirs):
        return COUNT_OFF
    # 没编号的多选题是“一道题选了几个字母”，不说“第几题对不上”。
    numbered = bool(_ROW.search(left) or _ROW.search(right))
    return _said(_wrong(mine, theirs), single=not numbered or len(mine) == 1)


def written_alike(check: str, left: str, right: str) -> bool:
    """按题型拆开以后，两边的答案是不是一字不差（排版不同不算）。

    一字不差的就不用再请核对员判（见 pipelines._second_opinion）。阅读、作文这类答案不唯一的题型
    没有“一字不差”可言，验题员已经逐项核过参考答案，这里回 False。
    """
    if check == REVIEW:
        return False
    letters = check != TEXT
    mine, theirs = _cells(left, letters=letters), _cells(right, letters=letters)
    return bool(mine) and [answer_key(one) for one in mine] == [answer_key(two) for two in theirs]


def clash(left: str, right: str) -> str:
    """答案不唯一的题（验题员核对过的）里，选择题那种小题两边选的字母一样不一样。

    只对两边都是选项字母的小题；回答问题、赏析这种，验题员核对过参考答案就算数。
    """
    mine, theirs = _cells(left, letters=True), _cells(right, letters=True)
    if len(mine) != len(theirs):
        return ""
    bad = [
        at
        for at, (one, two) in enumerate(zip(mine, theirs, strict=True), 1)
        if head(one) and head(two) and not _same(one, two)
    ]
    return "" if not bad else f"第 {'、'.join(str(at) for at in bad)} 题的选项和验题员选的不一样"


def missing_given(stem: str, answer: str) -> str:
    """翻译题：每句后面括号里给的词，译文里都要原样用到。返回没用上的那几句，都用上了返回空串。"""
    asked, done = _cells(stem, letters=False), _cells(answer, letters=False)
    if not asked or len(asked) != len(done):
        return ""
    bad = [
        f"第 {at} 句没用上（{given}）"
        for at, (sentence, english) in enumerate(zip(asked, done, strict=True), 1)
        for given in _GIVEN.findall(sentence)
        if given.strip().lower() not in english.lower()
    ]
    return "；".join(bad)
