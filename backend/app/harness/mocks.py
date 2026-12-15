# 作者: Niles Yang，商用必究
"""模拟考试：照上海中考、高考各科的题型、题量、分值出一整份卷子，导出成 PDF 打印，孩子在纸上做。

出卷走练习卷那条线（worksheets.Maker）：题库里先找，没有就请出题员出、验题员验。
只管出卷。孩子做完的卷子想批改，和别的卷子一样从“试卷”那一栏录进去。

每一科、每个学段的卷面长什么样见 BLUEPRINTS。对着哪一年的真题核的、哪些是按公开资料推定的，
写在每一份的 basis 里，开卷的页面上照实给家长看。纸面上做不了的部分（上机考的听说测试、实验操作）
在卷首说清楚（note），卷面满分只算纸面上的。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import MockExam, Student, Worksheet, WorksheetItem
from app.exams import loader as exam_book
from app.exams import patterns as exam_rules
from app.exams.schema import Paper as RealPaper
from app.grades import grade_label
from app.harness import progress, qtypes, worksheets
from app.harness import subjects as subject_book
from app.kb import store as kb
from app.schemas import iso_z

# 哪些科目能出模拟卷。地理、生命科学初中只有合格考、不进中考，只有高考那一份。
SUBJECTS = (
    "math",
    "chinese",
    "english",
    "physics",
    "chemistry",
    "biology",
    "geography",
    "history",
    "politics",
)
LEAST = 5  # 学过的不足这么多个知识点（刚开学），就把还没学的也带上，不然出不成一整份
NOT_READY = "这一科还没有模拟卷"
# 初中只有合格考、不进中考的两科：中考那一份不出了。
NO_JUNIOR_EXAM = {
    "geography": "地理不在中考里，初中只有合格考，所以没有中考风格的模拟卷；"
    "高中另有等级考风格的模拟卷，高一以上能开",
    "biology": "生命科学不在中考里，初中只有合格考，所以没有中考风格的模拟卷；"
    "高中另有等级考风格的模拟卷，高一以上能开",
}
NOT_STARTED = "这个年级还没开始学这一科（知识地图里没有知识点），出不了模拟卷"
NO_PATTERNS = (
    "题库里还没有{subject}的真题，也没人整理过历年卷面的排法，出不了押题卷；先出一份平常的模拟卷"
)
TITLE = "{style}风格模拟卷：{grade}{subject}（第 {serial} 次）"
TITLE_PREDICT = "{style}押题卷：{grade}{subject}（第 {serial} 次）"
# 题库里收着更新的真题，卷面就照真题排的学科。语文、英语的题型是成套的（默写、阅读、作文），
# 真题的文字里认不出该对哪个题型，还是照对着真题核过的卷面。
FOLLOWS_REAL = ("math", "physics", "chemistry", "biology", "geography", "history", "politics")
# 一道题要新出的话大概多少钱：按价目表的空闲价算，含打回重出。题库里找得到现成的不花这份钱。
# 单题照数学卷的实测（一份中考卷 25 道 1.12 元）；
# 成套的题（阅读、作文这些一篇）照题型练习卷的实测往上留一点。
YUAN_SINGLE = 0.05
YUAN_SET = 0.08
YUAN_BY_TYPE = {  # 比一般单题便宜或者比一般成套题贵的
    "basics": 0.04,
    "recite": 0.06,
    "listening": 0.06,
    "forms": 0.06,
    "rewrite": 0.06,
    "summary": 0.06,
    "translate": 0.06,
    "calc": 0.06,
    "writing": 0.1,
    "modern": 0.1,
    "lab": 0.1,
    "theme": 0.15,
    "material": 0.1,
    "discuss": 0.1,
}
# 一张卷子几十道同时出（见 worksheets.PARALLEL），等的是最慢的那一道：实测一份中考数学卷 151 秒。
# 成套的题（阅读、作文）单篇出得慢一些，多等一分钟。
MINUTES_EST = 3
MINUTES_EST_SETS = 4
# 成套的题（阅读、作文）优先围着哪些知识点选材：知识点名字以这些开头的。单题用题型自己说的 fits。
# 这里没说的，就是这一科勾上的知识点轮着来。
FOCUS: dict[str, tuple[str, ...]] = {
    "basics": ("字词积累",),
    "classical": ("文言文阅读",),
    "poetry": ("古诗文默写", "古诗词曲默写", "课外古诗词诵读"),
    "modern": ("现代文阅读", "整本书阅读", "名著阅读"),
    "novels": ("名著阅读", "整本书阅读"),
    "use": ("字词积累", "口语交际", "综合性学习", "语言运用"),
    "writing": ("写作",),
    "listening": ("话题词汇", "语篇阅读"),
    "grammar": ("语法",),
    "grammarfill": ("语法", "话题词汇"),
    "forms": ("语法", "话题词汇"),
    "rewrite": ("语法",),
    "box": ("话题词汇", "语法"),
    "cloze": ("话题词汇", "语篇阅读", "语法"),
    "reading": ("语篇阅读", "话题词汇"),
    "sixfour": ("语篇阅读",),
    "summary": ("语篇阅读",),
    "translate": ("话题词汇", "语法"),
}


# 毕业班：模拟卷就是中考、高考卷，范围是整个学段。
GRADUATION_GRADES = (9, 12)


class MockError(Exception):
    """这场模拟考试开不了、交不了。话是给家长听的。"""


# ---------- 卷面长什么样 ----------


@dataclass(frozen=True)
class Slot:
    """卷面上的一道题：什么题型、几分、出第几档。

    label 是成套的题（阅读、作文这类）在一个大题里的小标题（“默写与运用”），单题没有。
    brief 是给出题员的补充要求（“配 3 道小题”“每题四个选项”），题型目录里说的和真题不一样的时候用。
    """

    qtype: str
    score: float
    tier: int
    label: str = ""
    brief: str = ""


@dataclass(frozen=True)
class Section:
    """卷面上的一大题：名字和里面的题，照卷面上的先后。"""

    name: str
    slots: list[Slot] = field(default_factory=list)
    also: str = ""  # 英文卷的大题名后面跟着的中文名

    @property
    def shown(self) -> str:
        """给家长看、印在卷面上的大题名。"""
        return f"{self.name} {self.also}".strip()


@dataclass(frozen=True)
class Paper:
    """一个学段一科的整份卷面。note 是卷首的一句话（纸面上做不了的部分说清楚）；
    basis 是这份卷面照什么定的，给家长看。
    """

    style: str
    minutes: int
    sections: list[Section]
    note: str = ""
    basis: str = ""


def _rows(code: str, scores: Sequence, tiers: Sequence | int, **extra) -> list[Slot]:
    """几种同样题型的题，各自的分和档。tiers 给一个数就是都这么难。"""
    tiers = [tiers] * len(scores) if isinstance(tiers, int) else tiers
    return [Slot(code, score, tier, **extra) for score, tier in zip(scores, tiers, strict=True)]


def _same(code: str, score: float, count: int, tiers: Sequence | int, **extra) -> list[Slot]:
    return _rows(code, [score] * count, tiers, **extra)


def slots(paper: Paper) -> list[Slot]:
    """这份卷面上的题，从第 1 题到最后一题。"""
    return [slot for section in paper.sections for slot in section.slots]


_JUNIOR_TEST = (
    "中考「综合测试」是物理、化学合在一张卷子里考的，这是其中{part}。"
    "综合测试整卷满分 135 分、考试 120 分钟，"
    "另有{other}、跨学科案例分析 15 分；理化实验操作另行考试。"
    "这些都不在这份卷子里，给的时间是照分值折算的建议用时。"
)

# 高考的历史、思想政治、地理、生命科学四科等级考卷面一样的地方（见下面每一份的 basis）。
_SENIOR_NOTE = "等级考笔试卷（闭卷）。"

BLUEPRINTS: dict[tuple[str, str], Paper] = {
    # 档位是我们自己的难易刻度（见各科学科包）：1 识记，2 直接应用，3 综合应用（考试里的中档题），
    # 4 变式迁移（较难题），5 压轴（中考、高考最后一两题），6 超出课本要求。
    # 照真题出，最难到第 5 档；拔高再高一档。
    ("math", qtypes.JUNIOR): Paper(
        "中考",
        100,
        [
            Section("选择题", _same("choice", 4, 6, (1, 1, 1, 2, 2, 2))),
            Section("填空题", _same("fill", 4, 12, [2] * 8 + [3, 3, 4, 4])),
            Section("解答题", _rows("solve", (10, 10, 10, 10, 12, 12, 14), (3, 3, 3, 4, 4, 5, 5))),
        ],
        basis="对着 2024 年上海中考数学卷核的，每一大题、每一题的分值都一样",
    ),
    ("math", qtypes.SENIOR): Paper(
        "高考",
        120,
        [
            Section("填空题", _rows("fill", (4,) * 6 + (5,) * 6, [2] * 6 + [3, 3, 3, 4, 4, 4])),
            Section("选择题", _rows("choice", (4, 4, 5, 5), (2, 2, 3, 4))),
            # 解答题五道共 78 分：前三道中档，后两道压轴。
            Section("解答题", _rows("solve", (14, 14, 14, 18, 18), (3, 3, 4, 4, 5))),
        ],
        basis="对着 2025 年上海高考数学卷核的，每一大题、每一题的分值都一样",
    ),
    ("chinese", qtypes.JUNIOR): Paper(
        "中考",
        100,
        [
            Section(
                "古诗文阅读",
                [
                    Slot("recite", 13, 2, label="默写与运用"),
                    # 2024 年的真题这一块没有单独考古诗：两篇文言文合着考，6 道小题共 21 分。
                    Slot(
                        "classical",
                        21,
                        3,
                        label="阅读下文",
                        brief="课内和课外两篇文言文（甲）（乙）合在一起，配 6 道小题："
                        "甲文出自哪本书（2 分）、加点词理解（选择，4 分）、翻译（5 分）、"
                        "乙文划线句的理解（选择，2 分）、论证方法和论点（4 分）、"
                        "谈自己的看法（4 分）。",
                    ),
                ],
            ),
            Section(
                "现代文阅读",
                [
                    Slot(
                        "modern",
                        14,
                        3,
                        label="阅读下文",
                        brief="三到四道小题；说明文、议论文都可以。",
                    ),
                    Slot(
                        "modern",
                        22,
                        4,
                        label="阅读下文",
                        brief="四到五道小题；记叙文、散文都可以。",
                    ),
                ],
            ),
            Section("综合运用", [Slot("use", 20, 3, brief="配 4 到 5 道小题。")]),
            Section("写作", [Slot("writing", 60, 3)]),
        ],
        basis="对着 2024 年上海中考语文卷核的（题库里收着这一份）："
        "古诗文 34 分是默写 13 分加两篇文言文合着的 21 分，现代文 36 分（14 分、22 分），"
        "综合运用 20 分，写作 60 分；一篇阅读算一道题，小问在题里",
    ),
    ("chinese", qtypes.SENIOR): Paper(
        "高考",
        150,
        [
            Section(
                "积累应用",
                [
                    Slot("recite", 5, 2, label="按要求填空", brief="出 5 小题。"),
                    Slot("basics", 5, 2, label="按要求选择"),
                ],
            ),
            Section(
                "阅读",
                [
                    Slot("modern", 16, 3, label="阅读下文"),
                    Slot("modern", 17, 4, label="阅读下文"),
                    Slot("poetry", 7, 4, label="阅读下面的诗歌"),
                    Slot(
                        "classical",
                        19,
                        4,
                        label="阅读下文",
                        brief="配 5 到 6 道小题，其中一道是断句。",
                    ),
                    Slot(
                        "classical",
                        11,
                        3,
                        label="阅读下文",
                        brief="短一些，一百五十字上下，配 3 道小题。",
                    ),
                ],
            ),
            Section("写作", [Slot("writing", 70, 4)]),
        ],
        basis="对着 2025 年上海高考语文卷核的，每一大题、每一篇的分值都一样；"
        "一篇阅读算一道题，小问在题里",
    ),
    ("english", qtypes.JUNIOR): Paper(
        "中考",
        90,
        [
            Section(
                "Listening",
                [
                    Slot("listening", 5, 2, label="A"),
                    Slot("listening", 5, 2, label="B", brief="每题四个选项 A、B、C、D，四选一。"),
                    Slot(
                        "listening",
                        5,
                        3,
                        label="C",
                        brief="听一篇短文，判断五个句子符不符合短文内容："
                        "stem 只写这五个句子，不写选项；"
                        "final_answer 按小题只写 T 或者 F。",
                    ),
                    Slot(
                        "listening",
                        10,
                        3,
                        label="D",
                        brief="听一段对话，用听到的单词完成五个句子，每空格限填一词："
                        "stem 写五个各带一个空格的句子"
                        "（空格用 ______ 表示），不写选项；final_answer 每题只写填进去的那个词。",
                    ),
                ],
                also="听力",
            ),
            Section(
                "Grammar and Vocabulary",
                [
                    *_same("grammar", 1, 15, [1] * 4 + [2] * 9 + [3] * 2),
                    Slot("box", 8, 3),
                    Slot("forms", 8, 2),
                    Slot("rewrite", 14, 2),
                ],
                also="语法和词汇",
            ),
            Section(
                "Reading and Writing",
                [
                    Slot("reading", 10, 2),
                    Slot("reading", 10, 3),
                    Slot("reading", 10, 3),
                    Slot("cloze", 20, 3),
                    Slot("writing", 20, 3),
                ],
                also="读写",
            ),
        ],
        note="笔试卷，含听力：听力材料印在参考答案那几页，请家长照着读两遍。听说测试另行上机考试，不在本卷。",
        basis="听力、单项选择对着 2025 年上海中考英语卷的第一页核的；"
        "后面几大题的分值是按公开的题型分值"
        "对上满分 140 分定的，一篇阅读、一篇完形算一道题，小问在题里",
    ),
    ("english", qtypes.SENIOR): Paper(
        "高考",
        105,
        [
            Section(
                "Grammar and Vocabulary",
                [
                    Slot("grammarfill", 10, 2, label="Section A"),
                    Slot("box", 10, 3, label="Section B"),
                ],
                also="语法和词汇",
            ),
            Section(
                "Reading Comprehension",
                [
                    Slot("cloze", 15, 3, label="Section A"),
                    Slot("reading", 12, 3, label="Section B", brief="配 6 道小题。"),
                    Slot("reading", 10, 4, label="Section B", brief="配 5 道小题。"),
                    Slot("sixfour", 8, 4, label="Section C"),
                ],
                also="阅读理解",
            ),
            Section("Summary Writing", [Slot("summary", 10, 3)], also="概要写作"),
            Section("Translation", [Slot("translate", 15, 3)], also="翻译"),
            Section("Guided Writing", [Slot("writing", 25, 3)], also="写作"),
        ],
        note="笔试卷，不含听力。听说测试（听力加口语，35 分）另行上机考试，不在本卷。",
        basis="2025 年起上海高考英语笔试不含听力，满分 115 分、105 分钟；"
        "各大题的分值是按上海卷一直以来的"
        "题型分值对上 115 分定的，一篇阅读、一篇完形算一道题，小问在题里",
    ),
    ("physics", qtypes.JUNIOR): Paper(
        "中考",
        60,
        [
            Section("选择题", _same("choice", 2, 6, (1, 1, 2, 2, 2, 3))),
            Section("填空题", _rows("fill", (3, 3, 3, 3, 3, 4, 4), (2, 2, 2, 2, 3, 3, 3))),
            Section("作图题", _same("draw", 2, 2, (2, 3))),
            Section("计算题", _rows("calc", (6, 6, 6, 7), (3, 3, 3, 4))),
            Section("实验题", [Slot("lab", 6, 4)]),
        ],
        note=_JUNIOR_TEST.format(part="物理部分（第 1～20 题）", other="化学 50 分"),
        basis="选择题、填空题对着 2025 年上海中考综合测试卷核的；"
        "后面几道大题的题量和分值没找到原卷，"
        "按公开的考情资料定的",
    ),
    ("chemistry", qtypes.JUNIOR): Paper(
        "中考",
        45,
        [
            Section("选择题", _same("choice", 1, 15, [1] * 4 + [2] * 9 + [3] * 2)),
            Section("填空题", _rows("fill", (5, 6, 6), (3, 3, 4))),
            Section("简答题", _same("brief", 6, 3, (3, 3, 4))),
        ],
        note=_JUNIOR_TEST.format(part="化学部分（第 21～41 题）", other="物理 70 分"),
        basis="题号范围对着 2025 年的考情资料；每题的分值没找到原卷，"
        "按 21 题共 50 分、选择题 1 分一题定的",
    ),
    # 2025 年起上海高考物理、化学等级考不分选择题、填空题了：整卷是几道综合题，每道围绕一个情境，
    # 小问有选择、填空、计算、简答（见 qtypes 里的 theme）。
    ("physics", qtypes.SENIOR): Paper(
        "高考",
        60,
        [Section("综合题", _same("theme", 20, 5, (3, 3, 3, 4, 4)))],
        note="等级考笔试卷。实验操作技能考试另行考，不在本卷。",
        basis="2025 年起上海高考物理等级考整卷是几道综合题（市教委的命题说明）；"
        "出 5 道、每道 20 分是照化学卷"
        "的样子定的，原卷每道几分没找到",
    ),
    ("chemistry", qtypes.SENIOR): Paper(
        "高考",
        60,
        [Section("综合题", _same("theme", 20, 5, (3, 3, 3, 4, 4)))],
        note="等级考笔试卷。实验操作技能考试另行考，不在本卷。",
        basis="对着 2025 年上海高考化学等级考的回忆版核的，一共 5 道综合题；"
        "每道 20 分是平分的，原卷每题几分没找到",
    ),
    # ---------- 中考的历史、道德与法治；高考的历史、思想政治、地理、生命科学 ----------
    # 中考这两科满分各 60 分，其中统一考试 30 分、日常考核 30 分；统一考试是开卷笔试，40 分钟。
    # 卷子照统一考试出，满分 30 分。开卷：可以带课本和笔记，考的是找得到、用得上，不是背。
    ("history", qtypes.JUNIOR): Paper(
        "中考",
        40,
        [
            Section("选择题", _same("choice", 2, 10, (1, 1, 1, 2, 2, 2, 2, 2, 3, 3))),
            Section("材料分析题", _same("material", 5, 2, (3, 4))),
        ],
        note="开卷笔试（可以带课本和笔记）。中考里历史满分 60 分：统一考试 30 分、日常考核 30 分，"
        "这份卷子照统一考试的卷面出，满分 30 分。",
        basis="满分构成、开卷、40 分钟对着市教委《上海市初中学业水平考试实施办法》核的；"
        "题量和每题几分没找到原卷，10 道选择题、2 道材料分析题是我们自己定的",
    ),
    ("politics", qtypes.JUNIOR): Paper(
        "中考",
        40,
        [
            Section(
                "综合题",
                [
                    Slot(
                        "theme",
                        10,
                        3,
                        label="综合理解题",
                        brief="这是一道综合理解题：围绕一个主题（成长、友谊、规则、责任都行）给出一则材料，"
                        "小问是：材料说明了什么、结合所学谈谈理解、自己该怎么做。",
                    ),
                    Slot(
                        "theme",
                        10,
                        3,
                        label="时政探究题",
                        brief="这是一道时政探究题：给一则近一年的时政材料（国家发展、科技进步、民生、外交都行），"
                        "小问是：材料反映了什么、取得成就的原因、青少年的担当。",
                    ),
                    Slot(
                        "theme",
                        10,
                        4,
                        label="案例分析题",
                        brief="这是一道案例分析题：给一个生活中的案例（权利受到侵犯、消费纠纷、校园欺凌、"
                        "网络安全都行），小问是：当事人的什么权利或者义务、依据哪部法律该怎么处理、从中得到什么启示。",
                    ),
                ],
            )
        ],
        note="开卷笔试（可以带课本和笔记）。中考里道德与法治满分 60 分：统一考试 30 分、"
        "日常考核 30 分，这份卷子照统一考试的卷面出，满分 30 分。",
        basis="满分构成、开卷、40 分钟对着市教委的中招政策和学业水平考试实施办法核的；"
        "三道综合题（综合理解题、时政探究题、案例分析题）对着公开的考情资料核的；"
        "每道 10 分是我们自己定的（三道共 30 分）",
    ),
    # 高考这四科的等级考：闭卷、60 分钟、满分 100 分，试卷由若干选择题和综合题构成。
    # 每种题几道、每题几分没找到原卷，照往年的样子定：20 道选择题各 2 分，综合题共 60 分。
    ("history", qtypes.SENIOR): Paper(
        "高考",
        60,
        [
            Section("选择题", _same("choice", 2, 20, [1] * 4 + [2] * 8 + [3] * 7 + [4])),
            Section("综合题", [Slot("theme", 15, 3), Slot("theme", 20, 4), Slot("discuss", 25, 4)]),
        ],
        note=_SENIOR_NOTE,
        basis="闭卷、60 分钟、满分 100 分，题型有单项选择、简答、论述："
        "对着市教委公布的 2025 年等级考命题要求核的；中国史约占 60%、世界史约占 40%；"
        "20 道选择题、3 道综合题各几分没找到原卷，是照往年卷子的样子定的",
    ),
    ("politics", qtypes.SENIOR): Paper(
        "高考",
        60,
        [
            Section("选择题", _same("choice", 2, 20, [1] * 3 + [2] * 8 + [3] * 7 + [4] * 2)),
            Section("综合题", _rows("theme", (15, 20, 25), (3, 4, 4))),
        ],
        note=_SENIOR_NOTE,
        basis="闭卷、60 分钟、满分 100 分，试卷由选择题和综合题构成："
        "对着市教委公布的 2025 年等级考命题要求核的；"
        "内容是必修四个模块加时事政治；20 道选择题、3 道综合题各几分没找到原卷，是我们自己定的",
    ),
    ("geography", qtypes.SENIOR): Paper(
        "高考",
        60,
        [
            Section("选择题", _same("choice", 2, 20, [1] * 3 + [2] * 8 + [3] * 7 + [4] * 2)),
            Section("综合题", _same("theme", 20, 3, (3, 4, 4))),
        ],
        note=_SENIOR_NOTE,
        basis="闭卷、60 分钟、满分 100 分，试卷由选择题和综合题构成："
        "对着市教委公布的 2025 年等级考命题要求核的；"
        "20 道选择题、3 道综合题各几分没找到原卷，是我们自己定的",
    ),
    ("biology", qtypes.SENIOR): Paper(
        "高考",
        60,
        [
            Section("选择题", _same("choice", 2, 20, [1] * 3 + [2] * 8 + [3] * 7 + [4] * 2)),
            Section("综合题", _same("theme", 20, 3, (3, 4, 4))),
        ],
        note=_SENIOR_NOTE,
        basis="闭卷、60 分钟、满分 100 分，试卷由选择题和综合题构成："
        "对着市教委公布的 2025 年等级考命题要求核的；"
        "20 道选择题、3 道综合题各几分没找到原卷，是我们自己定的",
    ),
}


def blueprint(subject: str, stage: str) -> Paper:
    """这个学段这一科的卷面：每一道题的位置，照上海中考、高考卷的题型、题量、分值排。

    题库里收着这一科更新的真题（全的、每道题有分值的），就照真题排：哪一年换了卷面，这里跟着换。
    """
    try:
        paper = BLUEPRINTS[(subject, stage)]
    except KeyError:
        raise MockError(_reason(subject, stage)) from None
    real = exam_book.latest(subject, stage) if subject in FOLLOWS_REAL else None
    if real is None:
        return paper
    try:
        return from_real(real, paper)
    except ValueError:
        # 真题上没记分值、认不出题型：排不成，还是照原来核过的卷面。
        return paper


# 真题的大题名里带着题型。
_SECTION_KIND = (("选择", "choice"), ("填空", "fill"), ("解答", "solve"), ("计算", "calc"))
# 一大题里的题前易后难：第几档到第几档。最后一道解答题是压轴。
_RAMP = {"choice": (1, 3), "multi": (2, 3), "fill": (2, 4), "solve": (3, 5), "calc": (3, 4)}
_KIND_NAME = {
    "choice": "单项选择",
    "multi": "选择",
    "fill": "填空",
    "solve": "解答",
    "calc": "计算",
}


def _tier(kind: str, index: int, count: int, *, final: bool = False) -> int:
    """一大题里第 index 道（共 count 道）出第几档。"""
    low, high = _RAMP.get(kind, (3, 4))
    if final and kind == "solve":
        return 5  # 压轴
    return low + (high - low) * (index - 1) // max(1, count - 1)


def _whole(score: float) -> float:
    """分值是整数的就写成整数（17.0 写成 17）。"""
    return int(score) if float(score).is_integer() else score


def from_real(real: RealPaper, base: Paper) -> Paper:
    """照题库里的一份真题排卷面。排不成（没记分值、认不出题型）就报 ValueError。"""
    subject, stage = real.subject, real.stage
    catalogue = {item.code for item in qtypes.types_of(subject, stage)}
    questions = real.questions
    if len(questions) > 40 or any(question.score <= 0 for question in questions):
        raise ValueError("题库里这份卷子没有逐题的分值")
    # 各题的分加起来得对得上满分：家长自己存的卷子分值记错了，不拿它排卷面。
    if real.total > 0 and abs(sum(question.score for question in questions) - real.total) > 0.5:
        raise ValueError("题库里这份卷子各题的分加起来对不上满分")
    sections = []
    for part in real.sections:
        kinds = []
        for question in part.questions:
            kind = question.qtype if question.qtype in catalogue else ""
            if not kind:
                kind = next(
                    (
                        code
                        for word, code in _SECTION_KIND
                        if word in part.name and code in catalogue
                    ),
                    "",
                )
            kinds.append(kind)
        known = [kind for kind in kinds if kind]
        if not known:
            raise ValueError("认不出题型")
        if all(kind == known[0] for kind in kinds):
            count = len(part.questions)
            pieces = [
                Slot(known[0], _whole(question.score), _tier(known[0], index, count))
                for index, question in enumerate(part.questions, 1)
            ]
        elif "theme" in catalogue:
            # 一大题里小问的种类混着（综合题里嵌着选择、填空、简答）：整大题算一道综合题，
            # 小问的构成说给出题员。
            counted = Counter(kind or "简答" for kind in kinds)
            said = "、".join(
                f"{_KIND_NAME.get(kind, kind)} {number} 道" for kind, number in counted.items()
            )
            pieces = [
                Slot(
                    "theme",
                    _whole(sum(question.score for question in part.questions)),
                    3,
                    label=part.name,
                    brief=f"照真题的样子：这一大题共 {len(kinds)} 道小问（{said}），"
                    f"主题是“{part.name}”。",
                )
            ]
        else:
            raise ValueError("认不出题型")
        sections.append(Section(part.name, pieces))
    # 综合题整大题算一道，各大题前易后难；最后一大题的最后一道解答题是压轴。
    last = len(sections) - 1
    for at, section in enumerate(sections):
        if len(section.slots) == 1 and section.slots[0].qtype == "theme" and sections != [section]:
            only = section.slots[0]
            section.slots[0] = Slot(
                only.qtype, only.score, 3 + at // (last // 2 + 1), only.label, only.brief
            )
        if at == last and section.slots[-1].qtype == "solve":
            final = section.slots[-1]
            section.slots[-1] = Slot(
                final.qtype,
                final.score,
                _tier(final.qtype, len(section.slots), len(section.slots), final=True),
                final.label,
                final.brief,
            )
    said = "、".join(f"{section.name} {len(section.slots)} 题" for section in sections)
    same = [slot.qtype for section in sections for slot in section.slots] == [
        slot.qtype for slot in slots(base)
    ]
    return Paper(
        real.stage,
        real.minutes or base.minutes,
        sections,
        note=base.note,
        # 页面上这句话后面自己加句号，这里不带。
        basis=f"照题库里 {exam_rules.paper_label(real.key)}排的：{said}，每题的分值照真题"
        f"（{real.kind}）" + ("" if same else "；题库里收进更新的一年，这里就跟着换"),
    )


def _reason(subject: str, stage: str) -> str:
    """这个学段这一科为什么出不了卷。"""
    if stage == qtypes.JUNIOR and subject in NO_JUNIOR_EXAM:
        return NO_JUNIOR_EXAM[subject]
    return NOT_READY


def _yuan(slot: Slot, spec: qtypes.QType | None) -> float:
    return YUAN_BY_TYPE.get(slot.qtype, YUAN_SINGLE if spec is None or spec.single else YUAN_SET)


SCOPE_NOTE = (
    "知识地图里这一科的内容记到{grade}为止，这里能勾的章、出的题都照{grade}的；"
    "后面年级的内容要补的话进“知识地图”。"
)
SCOPE_NOTE_STAGE = (
    "毕业班了：中考、高考卷的范围是整个学段（{span}），能勾的章、出的题都照这个范围。"
)


def _scoping_grade(db: Session, student: Student, subject: str) -> int:
    """开卷按哪个年级的章挑知识点：就是孩子这个年级。

    知识地图里这一科的内容记到低年级为止的（地理的高中内容都记在高一），孩子到了高二、高三
    也还要考：就用这个学段里有内容的最高的那个年级，页面上照实说。
    """
    if kb.chapters_for_grade(db, student.grade, subject=subject):
        return student.grade
    stage = qtypes.stage_of(student.grade)
    for grade in range(student.grade - 1, 0, -1):
        if qtypes.stage_of(grade) != stage:
            break
        if kb.chapters_for_grade(db, grade, subject=subject):
            return grade
    return student.grade


def scope_grades(db: Session, student: Student, subject: str) -> list[int]:
    """模拟卷照哪几个年级的章出。平时就照这个年级；初三、高三的模拟卷是中考、高考卷，
    范围是整个学段（预备班到初三、高一到高三），只看本年级就漏了前几年学的。"""
    top = _scoping_grade(db, student, subject)
    if student.grade not in GRADUATION_GRADES:
        return [top]
    stage = qtypes.stage_of(top)
    lowest = min(grade for grade in range(6, 13) if qtypes.stage_of(grade) == stage)
    return [
        grade
        for grade in range(lowest, top + 1)
        if kb.chapters_for_grade(db, grade, subject=subject)
    ] or [top]


def _span(grades: Sequence[int]) -> str:
    return (
        grade_label(grades[0]) + "到" + grade_label(grades[-1])
        if len(grades) > 1
        else grade_label(grades[0])
    )


def form(db: Session, student: Student, subject: str) -> dict:
    """开一场模拟考试之前给家长看的：这一科有没有、卷子长什么样、能考哪些章、大概多久多少钱。"""
    grades = scope_grades(db, student, subject)
    grade = grades[-1]
    chapters = [
        {**chapter, "grade": at}
        for at in grades
        for chapter in kb.chapters_for_grade(db, at, subject=subject)
    ]
    taught = progress.taught_kps(db, student, subject=subject)
    listed = [
        {
            "key": chapter["key"],
            "name": chapter["name"],
            "kps": len(chapter["kps"]),
            "taught": sum(1 for kp in chapter["kps"] if taught is None or kp.id in taught),
            **({"grade": grade_label(chapter["grade"])} if len(grades) > 1 else {}),
        }
        for chapter in chapters
    ]
    if subject not in SUBJECTS:
        return {
            "available": False,
            "subject": subject,
            "reason": NOT_READY,
            "chapters": listed,
            "known": taught is not None,
        }
    if not any(row["kps"] for row in listed):
        return {
            "available": False,
            "subject": subject,
            "reason": NOT_STARTED,
            "chapters": listed,
            "known": taught is not None,
        }
    stage = qtypes.stage_of(student.grade)
    if (subject, stage) not in BLUEPRINTS:
        return {
            "available": False,
            "subject": subject,
            "reason": _reason(subject, stage),
            "chapters": listed,
            "known": taught is not None,
        }
    paper = blueprint(subject, stage)
    rows = slots(paper)
    specs = [qtypes.get(slot.qtype, subject, stage) for slot in rows]
    sets = any(spec is not None and not spec.single for spec in specs)
    return {
        "available": True,
        "subject": subject,
        "stage": stage,
        "style": paper.style,
        "minutes": paper.minutes,
        "questions": len(rows),
        "total_score": sum(slot.score for slot in rows),
        "sections": [
            {
                "name": section.shown,
                "count": len(section.slots),
                "scores": [slot.score for slot in section.slots],
            }
            for section in paper.sections
        ],
        "note": paper.note,
        "basis": paper.basis,
        "chapters": listed,
        "known": taught is not None,
        # 这一科的内容在知识地图里记到低年级为止时，说一声照哪个年级的出；
        # 毕业班说一声照整个学段出；别的时候是空。
        "scope": SCOPE_NOTE_STAGE.format(span=_span(grades))
        if len(grades) > 1
        else SCOPE_NOTE.format(grade=grade_label(grade))
        if grade != student.grade
        else "",
        "scope_grades": grades,
        "predict": can_predict(subject, stage),
        "predict_basis": predict_basis(subject, stage) if can_predict(subject, stage) else "",
        "minutes_est": MINUTES_EST_SETS if sets else MINUTES_EST,
        "cost_est": round(
            sum(_yuan(slot, spec) for slot, spec in zip(rows, specs, strict=True)), 2
        ),
    }


# ---------- 开一场 ----------


def _scope(
    db: Session, student: Student, *, subject: str, chapters: Sequence[str], taught: set[str] | None
) -> list[str]:
    """考哪些知识点：勾了的章里的（一章都没勾就是全部）。家长说过讲到哪了，就只考学过的。

    薄弱的排前面（一张卷子里先保证考到），别的照课本顺序。
    """
    weak = {row["kp_id"] for row in worksheets.weak_points(db, student, subject)}
    # 平时照这个年级的章；初三、高三照整个学段（中考、高考的范围，见 scope_grades）。
    grades = scope_grades(db, student, subject)

    def take(only_taught: bool) -> list[str]:
        return [
            kp.id
            for grade in grades
            for chapter in kb.chapters_for_grade(db, grade, subject=subject)
            if not chapters or chapter["key"] in chapters
            for kp in chapter["kps"]
            if taught is None or not only_taught or kp.id in taught
        ]

    picked = take(True)
    if len(picked) < LEAST:
        # 刚开学，学过的太少，出不成一整份：把没学的也带上。
        picked = take(False)
    if not picked:
        raise MockError(NOT_STARTED)
    return [kp_id for kp_id in picked if kp_id in weak] + [
        kp_id for kp_id in picked if kp_id not in weak
    ]


def _spread(
    db: Session, picked: Sequence[str], paper: Paper, subject: str, stage: str
) -> list[str]:
    """卷面上每一道题考哪个知识点；成套的题（阅读、作文）这里是它优先围绕的那一个。

    配这个知识点的题型排在最前（默写配“古诗文默写”，见 qtypes 里每种题型的 fits 和上面的 FOCUS）；
    其余的轮着用，勾的少就转回来再考一遍（题型、档位多半不一样）。
    picked 是薄弱在前的顺序：轮着用的时候先保证考到薄弱的。
    """
    names = {kp_id: kb.kp_name(db, kp_id) or "" for kp_id in picked}
    used = dict.fromkeys(picked, 0)
    out = []
    for slot in slots(paper):
        spec = qtypes.get(slot.qtype, subject, stage)
        wanted = FOCUS.get(slot.qtype, ()) + (spec.fits if spec is not None else ())

        def rank(kp_id: str, wanted: tuple[str, ...] = wanted) -> tuple[bool, int, int]:
            return (not names[kp_id].startswith(wanted), used[kp_id], picked.index(kp_id))

        chosen = min(picked, key=rank)
        used[chosen] += 1
        out.append(chosen)
    return out


@dataclass(frozen=True)
class Hint:
    """押题卷上一道题的依据：围着哪个知识点出、给出题员的话、给家长看的话。"""

    kp_id: str
    brief: str
    reason: str


def can_predict(subject: str, stage: str) -> bool:
    """这一科这个学段能不能出押题卷：题库里有真题，或者有人整理过历年卷面的排法。"""
    return bool(exam_book.papers(subject, stage)) or exam_rules.notes(subject, stage) is not None


def predict_basis(subject: str, stage: str) -> str:
    """押题是照什么押的，一句实话。"""
    report = exam_rules.examine(subject, stage)
    book = exam_rules.notes(subject, stage)
    said = []
    if report.papers:
        kinds = "、".join(
            sorted({f"{paper.key} 年的卷子（{paper.kind}）" for paper in report.papers})
        )
        said.append(f"题库里有 {kinds}")
    if book is not None:
        said.append("历年卷面的排法是按公开的考情资料整理的")
    return "；".join(said) + "。押题是把最可能考的排进来，不保证考到；题目都是新出的，不是原题。"


def _hints(
    db: Session, subject: str, stage: str, paper: Paper, picked: Sequence[str]
) -> list[Hint]:
    """押题卷上每一道题围着哪个知识点出：先照真题的排法找常考的考点，对不上孩子学过的，就轮着用。"""
    report = exam_rules.examine(subject, stage)
    book = exam_rules.notes(subject, stage)
    rows = slots(paper)
    names = {kp_id: kb.kp_name(db, kp_id) or "" for kp_id in picked}
    spread = _spread(db, picked, paper, subject, stage)
    used = dict.fromkeys(picked, 0)
    for kp_id in spread:
        used[kp_id] += 1
    out, at = [], 0
    for section in paper.sections:
        for position in range(1, len(section.slots) + 1):
            at += 1
            history = exam_rules.at(report, at, len(rows))
            note = exam_rules.note_for(book, section.name, position)
            topics = list(note.topics) if note is not None else []
            topics += [tag for seen in history for tag in seen.tags if tag not in topics]
            # 常考的考点里，孩子这科勾上的知识点有对得上的，就围着它出；对不上的照旧轮着用。
            kp_id, on_topic = "", False
            for topic in topics:
                fitting = [one for one in picked if exam_rules.matches(topic, names[one])]
                if fitting:
                    kp_id = min(fitting, key=lambda one: (used[one], picked.index(one)))
                    on_topic = True
                    break
            if on_topic:
                used[spread[at - 1]] -= 1
                used[kp_id] += 1
            else:
                kp_id = spread[at - 1]
            # 对不上孩子学过的知识点（预备班做中考卷、语文英语的现代文这类）：照常考的考点出，
            # 不说“围着哪个知识点出”，免得出题员被带偏。
            said = names[kp_id] if on_topic else ""
            out.append(
                Hint(
                    kp_id,
                    _predict_brief(topics, note, history, said),
                    _predict_reason(topics, note, history, said),
                )
            )
    return out


def _predict_brief(topics: list[str], note, history, kp_name: str) -> str:
    """给出题员的：这一道考什么、怎么考是按真题的排法定的；题目要新出。"""
    said = "## 押题依据：这一道考什么、怎么考，是按真题的排法定的\n"
    if topics:
        said += f"常考：{'、'.join(topics[:3])}。"
        said += (
            f"这一道围着“{kp_name}”出。\n" if kp_name else "这一道照这些考点出，不要换成别的。\n"
        )
    if note is not None and note.how:
        said += f"常见的考法：{note.how}\n"
    for seen in history[:3]:
        said += f"题库里：{exam_rules.describe(seen)}。\n"
    said += (
        "题目要新出：不要照抄题库里或者任何一年的原题，换一个情境、换一组数据；"
        "题目的骨架和难度照上面说的来。"
    )
    return said


def _predict_reason(topics: list[str], note, history, kp_name: str) -> str:
    """给家长看的：这一道为什么这么押，一两句。"""
    said = f"常考 {'、'.join(topics[:3])}。" if topics else ""
    if not history:
        said = said or "按历年卷面的排法出。"
        said += "题库里还没有这一年的卷子。"
    else:
        said += "".join(exam_rules.describe(seen) + "。" for seen in history[:2])
    return said + (f" 这一道围着“{kp_name}”出。" if kp_name else " 这一道照常考的考点出。")


def create(
    db: Session,
    student: Student,
    *,
    subject: str,
    chapters: Sequence[str] = (),
    stretch: bool = False,
    predict: bool = False,
) -> MockExam:
    """开一场模拟考试：照卷面结构排好每一道题考什么、出第几档，题目后台出。

    出题见 worksheets.Maker。plan 每一道记 [题型, 分值, 档位, 补充要求]，页面按它给分、排版。
    predict 是押题卷：每一道考什么按真题的排法定（见 _hints），题目照旧是新出的。
    """
    stage = qtypes.stage_of(student.grade)
    if predict and not can_predict(subject, stage):
        raise MockError(NO_PATTERNS.format(subject=subject_book.name(subject)))
    paper = blueprint(subject, stage)
    picked = _scope(
        db,
        student,
        subject=subject,
        chapters=chapters,
        taught=progress.taught_kps(db, student, subject=subject),
    )
    rows = slots(paper)
    hints = _hints(db, subject, stage, paper, picked) if predict else []
    serial = (
        len(
            db.scalars(
                select(MockExam.id).where(
                    MockExam.student_id == student.id, MockExam.subject == subject
                )
            ).all()
        )
        + 1
    )
    # 拔高：整体高一档，最高第 6 档。
    tiers = [min(6, slot.tier + int(stretch)) for slot in rows]
    sheet = Worksheet(
        student_id=student.id,
        subject=subject,
        title=(TITLE_PREDICT if predict else TITLE).format(
            style=paper.style,
            grade=grade_label(student.grade),
            subject=subject_book.name(subject),
            serial=serial,
        ),
        tier_mode=worksheets.MOCK,
        kp_ids=list(picked),
        qtypes=dict(Counter(slot.qtype for slot in rows)),
    )
    db.add(sheet)
    db.flush()
    placed = [hint.kp_id for hint in hints] if hints else _spread(db, picked, paper, subject, stage)
    for at, (slot, tier, kp_id) in enumerate(zip(rows, tiers, placed, strict=True), 1):
        db.add(
            WorksheetItem(
                student_id=student.id,
                worksheet_id=sheet.id,
                at=at,
                kp_id=kp_id,
                qtype=slot.qtype,
                tier=tier,
            )
        )
    exam = MockExam(
        student_id=student.id,
        worksheet_id=sheet.id,
        subject=subject,
        style=paper.style,
        minutes=paper.minutes,
        total_score=sum(slot.score for slot in rows),
        stretch=stretch,
        plan=[
            [
                slot.qtype,
                slot.score,
                tier,
                slot.brief + ("\n" + hint.brief if hint else ""),
            ]
            for slot, tier, hint in zip(rows, tiers, hints or [None] * len(rows), strict=True)
        ],
        predict=predict,
        reasons=[hint.reason for hint in hints] if hints else None,
    )
    db.add(exam)
    db.commit()
    db.refresh(exam)
    return exam


def get(db: Session, exam_id: int, *, student_id: int | None = None) -> MockExam | None:
    exam = db.get(MockExam, exam_id)
    if exam is None or (student_id is not None and exam.student_id != student_id):
        return None
    return exam


def brief_of(db: Session, sheet_id: int, at: int) -> str:
    """这张模拟卷上第 at 道题的补充要求（见 blueprint）。不是模拟卷、那一道没有补充要求，都是空。

    出题的人（worksheets）来问，不反过来：这里要出题，互相引用，所以那边是用到的时候才导入这一段。
    """
    plan = db.scalars(select(MockExam.plan).where(MockExam.worksheet_id == sheet_id)).first()
    if not plan or not 1 <= at <= len(plan) or len(plan[at - 1]) < 4:
        return ""
    return str(plan[at - 1][3])


# ---------- 看 ----------


def _shape(exam: MockExam) -> Paper | None:
    """这场考试开的时候照的是哪份卷面。开完以后卷面结构改过版（题数、题型对不上）就返回空，页面按题型分块。"""
    try:
        paper = blueprint(exam.subject, exam.style)
    except MockError:
        return None
    if [slot.qtype for slot in slots(paper)] != [row[0] for row in exam.plan or []]:
        return None
    return paper


def info(db: Session, exam: MockExam) -> dict:
    """这场考试自己的事：照哪种卷子出的、限时多久、卷面分几大题、卷子出好没有。"""
    sheet = db.get(Worksheet, exam.worksheet_id)
    paper = _shape(exam)
    sections, at = [], 0
    for section in paper.sections if paper is not None else []:
        # 每一大题里的题在卷面上是第几道；成套的题带上小标题。
        parts = [
            {"at": at + index, "label": slot.label} for index, slot in enumerate(section.slots, 1)
        ]
        at += len(section.slots)
        sections.append({"name": section.shown, "parts": parts})
    return {
        "id": exam.id,
        "subject": exam.subject,
        "style": exam.style,
        "minutes": exam.minutes,
        "total_score": exam.total_score,
        "stretch": exam.stretch,
        # 押题卷：每一道题为什么这么押（和卷面上的题一一对应），照的是题库里哪几份真题。
        "predict": bool(exam.predict),
        "reasons": list(exam.reasons or []),
        "papers": [
            {"year": real.year, "season": real.season, "title": real.title, "kind": real.kind}
            for real in exam_book.papers(exam.subject, exam.style)
        ]
        if exam.predict
        else [],
        "note": paper.note if paper is not None else "",
        "basis": paper.basis if paper is not None else "",
        "sections": sections,
        "status": sheet.status if sheet is not None else "",
    }


def view(db: Session, exam: MockExam) -> dict:
    """一场模拟考试现在的样子：卷子（和练习卷一个样子，每道题多一个分值），加上考试自己的事。"""
    sheet = db.get(Worksheet, exam.worksheet_id)
    body = worksheets.view(db, sheet)
    scores = {at: row[1] for at, row in enumerate(exam.plan or [], 1)}
    for row in body["items"]:
        row["score"] = scores.get(row["at"])
    body["mock"] = info(db, exam)
    return body


def of_student(db: Session, student_id: int, *, subject: str = "") -> list[dict]:
    """一个孩子的模拟考试，新开的在前。说了 subject 就只看那一科的。"""
    exams = db.scalars(
        select(MockExam).where(MockExam.student_id == student_id).order_by(MockExam.id.desc())
    ).all()
    rows = []
    for exam in exams:
        if subject and exam.subject != subject:
            continue
        sheet = db.get(Worksheet, exam.worksheet_id)
        states = [row.status for row in worksheets.items_of(db, exam.worksheet_id)]
        rows.append(
            {
                **info(db, exam),
                "title": sheet.title if sheet is not None else "",
                "created_at": iso_z(exam.created_at),
                "total": len(states),
                "ready": states.count(worksheets.OK),
                "failed": states.count(worksheets.FAILED),
            }
        )
    return rows


def remove(db: Session, exam: MockExam) -> None:
    """删掉这场模拟考试：卷子和它上面的题的安排一起删（出好的题留在题库里，以后还能练到）。"""
    sheet_id = exam.worksheet_id
    # 先删考试自己：它还指着那张卷子，不先删，卷子删不掉。
    db.delete(exam)
    db.flush()
    sheet = db.get(Worksheet, sheet_id)
    if sheet is not None:
        worksheets.remove(db, sheet)
