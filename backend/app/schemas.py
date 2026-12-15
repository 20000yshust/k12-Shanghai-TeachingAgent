# 作者: Niles Yang，商用必究
"""接口收发的数据格式。"""

from __future__ import annotations

import math
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.db.models import Student
from app.grades import grade_label
from app.llm.types import Capabilities
from app.packs import StageConfig, stage_for_grade

AVATARS = ["🦊", "🐼", "🐯", "🐰", "🐸", "🐙", "🦉", "🐳"]


def iso_z(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class StageRef(BaseModel):
    id: str
    name: str

    @classmethod
    def of(cls, stage: StageConfig) -> StageRef:
        return cls(id=stage.id, name=stage.name)


class StudentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    nickname: str = Field(default="", max_length=50)
    grade: int = Field(ge=6, le=12, description="6–12，见 app.grades")
    semester: str = Field(default="", max_length=20)
    textbook_editions: dict[str, str] = {}
    selected_subjects: list[str] = []
    coach_name: str = Field(default="教练", min_length=1, max_length=30)
    theme_color: str = "#3b6ef5"
    avatar: str = Field(default="🦊", max_length=8)
    daily_limit_minutes: int | None = Field(default=None, ge=5, le=300)


class StudentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    nickname: str | None = Field(default=None, max_length=50)
    grade: int | None = Field(default=None, ge=6, le=12)
    semester: str | None = Field(default=None, max_length=20)
    textbook_editions: dict[str, str] | None = None
    selected_subjects: list[str] | None = None
    coach_name: str | None = Field(default=None, min_length=1, max_length=30)
    theme_color: str | None = None
    avatar: str | None = Field(default=None, max_length=8)
    daily_limit_minutes: int | None = Field(default=None, ge=5, le=300)
    share_questions: bool | None = None
    # 主攻学科各几份（1 到 5），没写的是 1。写的要是开着的学科。
    subject_weights: dict[str, int] | None = None

    @field_validator("subject_weights")
    @classmethod
    def _weights_ok(cls, weights: dict[str, int] | None) -> dict[str, int] | None:
        """只留开着的学科、1 到 5 的份数；别的丢掉，不报错（家长改档案不该被一个数卡住）。"""
        if weights is None:
            return None
        from app.harness import subjects as subject_book

        return {
            subject: value
            for subject, value in weights.items()
            if subject in subject_book.known() and isinstance(value, int) and 1 <= value <= 5
        }


class PromotionOut(BaseModel):
    """要不要提醒家长给孩子升年级。高三没有再高的年级，to_grade 就是空的。"""

    to_grade: int | None = None
    due: bool = False


class PromoteIn(BaseModel):
    """升年级。不说升到几年级就是升一级；新开的课要加哪几科；备注可写可不写。"""

    to_grade: int | None = Field(default=None, ge=6, le=12)
    subjects: list[str] = []
    note: str = Field(default="", max_length=300)


class StudentRead(BaseModel):
    id: int
    name: str
    nickname: str
    grade: int
    grade_label: str
    stage: StageRef
    semester: str
    textbook_editions: dict[str, str]
    selected_subjects: list[str]
    coach_name: str
    theme_color: str
    avatar: str
    onboarding_state: str
    daily_limit_minutes: int | None
    share_questions: bool
    created_at: str
    # 主攻学科各几份（1 到 5）：排计划时那一科多排。
    subject_weights: dict[str, int] = {}
    # 这个孩子学的每一科：档案里选了的；没选就按年级，开了课的都算。
    subjects: list[str] = []
    promotion: PromotionOut = PromotionOut()

    @classmethod
    def of(
        cls,
        student: Student,
        *,
        subjects: list[str] | None = None,
        promotion: PromotionOut | None = None,
    ) -> StudentRead:
        return cls(
            subjects=subjects or [],
            promotion=promotion or PromotionOut(),
            id=student.id,
            name=student.name,
            nickname=student.nickname,
            grade=student.grade,
            grade_label=grade_label(student.grade),
            stage=StageRef.of(stage_for_grade(student.grade)),
            semester=student.semester,
            textbook_editions=student.textbook_editions,
            selected_subjects=student.selected_subjects,
            coach_name=student.coach_name,
            theme_color=student.theme_color,
            avatar=student.avatar,
            onboarding_state=student.onboarding_state,
            daily_limit_minutes=student.daily_limit_minutes,
            share_questions=student.share_questions,
            subject_weights=dict(student.subject_weights or {}),
            created_at=iso_z(student.created_at),
        )


class CapabilitiesOut(BaseModel):
    chat: bool
    vision: bool
    json_schema: bool
    json_object: bool
    embedding: bool
    thinking: bool
    context_window: int | None
    model: str
    base_url: str
    probed_at: str | None
    is_mock: bool
    notes: list[str]

    @classmethod
    def of(cls, capabilities: Capabilities) -> CapabilitiesOut:
        return cls(**asdict(capabilities))


class EntryOut(BaseModel):
    """一个接入口：界面上点一下就把地址和模型名填好。三个口的定义在 app/entries.py。"""

    id: str
    name: str
    base_url: str
    model: str
    key: str = Field(description="这个口的密钥在 backend/.env 里写的变量名")
    note: str


class LlmSettingsOut(BaseModel):
    base_url: str
    model: str
    embedding_model: str | None
    context_window: int | None
    use_mock: bool
    mode: str = Field(description="环境变量指定的模式：auto、mock 或 openai")
    active_provider: str
    api_key_configured: bool
    api_key_source: str | None
    key_host: str = Field(
        description="密钥在钥匙串里记在哪个名下：接口的主机名，编程套餐的口后面带一段路径"
    )
    key_variable: str = Field(description="这个口的密钥在 backend/.env 里写的变量名")
    entries: list[EntryOut] = Field(description="三个接入口，界面上照它列")
    entry: EntryOut | None = Field(
        default=None, description="现在的地址是哪个口；自己搭的网关之类是 None"
    )
    env_file: str
    capabilities: CapabilitiesOut | None


class LlmSettingsIn(BaseModel):
    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    embedding_model: str | None = None
    context_window: int | None = Field(default=None, gt=0)
    use_mock: bool = False

    @field_validator("base_url")
    @classmethod
    def _must_be_http(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("接口地址必须以 http:// 或 https:// 开头")
        return value

    @field_validator("model", "embedding_model")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class TestChatOut(BaseModel):
    content: str
    provider: str
    model: str
    latency_ms: int
    input_tokens: int
    output_tokens: int


class UsageRow(BaseModel):
    id: int
    ts: str
    purpose: str
    role: str | None
    student_id: int | None
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    latency_ms: int
    success: bool
    error: str | None


class UsageTotals(BaseModel):
    calls: int
    successful: int
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int


class UsagePage(BaseModel):
    rows: list[UsageRow]
    totals: UsageTotals


class FeatureOut(BaseModel):
    """一个能关的功能开着没有（见 app/plugins.py）。"""

    id: str
    name: str
    what: str = ""
    on: bool = True


class HealthOut(BaseModel):
    status: str
    version: str
    notice: str
    active_provider: str
    is_mock: bool
    data_dir: str
    database: str
    schema_version: int
    students: int
    features: list[FeatureOut] = []


# ---------- 练习、知识库、记忆 ----------


class StartIn(BaseModel):
    """开始一次练习：选一个知识点，或者选几个开组合题（kp_ids）；或者解题辅导，拍一道自己的题
    （artifact_id），或者把题目打进来（text）；或者错题复习（review），把到期的错题一道一道做变式题。"""

    student_id: int
    kp_id: str = Field(default="", max_length=20)
    # 组合题：把这几个知识点串起来出的题，可以跨科。只给一个就当成单独练它。
    # 几个知识点串成组合题。不设业务上的上限；这里的数只是挡住离谱的请求。
    kp_ids: list[str] = Field(default_factory=list, max_length=100)
    artifact_id: int | None = None
    text: str = Field(default="", max_length=4000)
    review: bool = False
    diagnose: bool = False  # 补漏诊断：学过、可还没练过的知识点，每个做一道题
    paper_id: int | None = None  # 讲评一份入库的卷子：卷面上没拿到分的题一道一道讲
    explore: bool = False  # 课外探索：带着 text 里的问题来聊，没有题目
    # 混合盲测：kp_ids 是合起来测的几个知识点（都练稳过的），题卡上不写考哪个。
    mix: bool = False
    subject: str = Field(
        default="", max_length=20
    )  # 解题辅导、探索、复习、诊断是哪一科的；不说就是他学的第一科


class ProgressIn(BaseModel):
    """学校讲到哪了：本年级每一章的状态。

    键是章的名字，值是 taught（学过了）或 current（正在学）。
    """

    subject: str = Field(default="math", max_length=20)
    chapters: dict[str, str] = Field(default_factory=dict)
    note: str = Field(default="", max_length=300)


class HelpReadIn(BaseModel):
    """读一页，看上面有哪几道题。"""

    student_id: int
    artifact_id: int
    subject: str = Field(default="", max_length=20)  # 这是哪一科的题


class HelpStartIn(BaseModel):
    """从这一页上挑出的那道题，开一次解题辅导。"""

    student_id: int
    artifact_id: int
    box: list[int] = Field(min_length=4, max_length=4)
    # 这道题是录入员从页上读出来的第几道、题干开头是什么：后台照着把上下沿定位准再裁。
    # 孩子自己拖过框、或者自己框出来的，不带这两项，就按给的框裁。
    number: str = Field(default="", max_length=20)
    head: str = Field(default="", max_length=120)
    # 同一批传进来挑题的页：没用上的删掉，不留垃圾文件。
    uploaded: list[int] = Field(default_factory=list, max_length=16)
    subject: str = Field(default="", max_length=20)  # 这是哪一科的题

    @field_validator("box", mode="before")
    @classmethod
    def _box_whole(cls, value: object) -> object:
        """孩子自己在图上拖出来的框，是拿鼠标位置换算成千分比的，带着小数：取整收下。

        不为这个把孩子挡回去。页面那一头也取整了（papers/geometry.ts），这里兜底：
        浏览器里还是旧页面的时候照样能用。
        """
        if not isinstance(value, list):
            return value
        return [
            round(number) if isinstance(number, float) and math.isfinite(number) else number
            for number in value
        ]


class ActionIn(BaseModel):
    """练习中学生的一个动作。只有用到的字段有值。"""

    action: Literal[
        "say",
        "hint",
        "view_solution",
        "submit",
        "draft",
        "confirm",
        "next_question",
        "reopen_reading",
        "add_own_question",
        "variant",
    ]
    text: str = Field(default="", max_length=4000)
    level: int = Field(default=0, ge=0, le=4)
    artifact_id: int | None = None
    confirmation_id: int | None = None
    status: Literal["accepted", "rejected"] = "accepted"
    lines: list[str] | None = None
    stem: str = Field(default="", max_length=4000)
    figure_note: str = Field(default="", max_length=1000)
    # 换题时顺便说一句太难还是太简单：由代码调一档，不由模型定。
    direction: Literal["easier", "harder"] | None = None


class ResolveIn(BaseModel):
    """处理一张确认卡。

    练习里的确认卡改转写；卷子的确认卡交回核对过的每一道题。
    items 里是读数原样带回，改过的字段是新的。
    exam_date 没提就留着建档那天填的；提了（空的也算）以这次的为准。
    """

    status: Literal["accepted", "rejected"] = "accepted"
    lines: list[str] | None = None
    stem: str = Field(default="", max_length=4000)
    figure_note: str = Field(default="", max_length=1000)
    items: list[dict] | None = Field(default=None, max_length=200)
    title: str = Field(default="", max_length=120)
    exam_date: str | None = Field(default=None, max_length=20)
    total_score: float | None = Field(default=None, ge=0, le=1000)
    score: float | None = Field(default=None, ge=0, le=1000)


class PaperCreateIn(BaseModel):
    """导入一份卷子：每一页先上传（kind 填 paper_page），再把编号按页序交上来。"""

    student_id: int
    artifact_ids: list[int] = Field(min_length=1, max_length=16)
    subject: str = Field(default="math", max_length=20)
    title: str = Field(default="", max_length=120)
    exam_date: str = Field(default="", max_length=20)


class SolutionIn(BaseModel):
    """改一份入库卷子上一道题的参考解答。证明题可以不写最终答案。"""

    solution_steps: list[str] = Field(min_length=1, max_length=60)
    final_answer: str = Field(default="", max_length=400)
    key_idea: str = Field(default="", max_length=300)


class PaperUpdateIn(BaseModel):
    """改一份卷子的标题、考试日期、分数、备注。没给的字段不动。"""

    title: str | None = Field(default=None, min_length=1, max_length=120)
    exam_date: str | None = Field(default=None, max_length=20)
    total_score: float | None = Field(default=None, ge=0, le=1000)
    score: float | None = Field(default=None, ge=0, le=1000)
    note: str | None = Field(default=None, max_length=500)


class PresenceIn(BaseModel):
    """练习页报一声：孩子还在看（active），或者页面切到后台、离开练习页了。"""

    active: bool = True


class FeedbackIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=500)


class KpEditIn(BaseModel):
    """家长在知识地图页改一个知识点。"""

    name: str | None = Field(default=None, min_length=1, max_length=60)
    requirement: str | None = Field(default=None, max_length=200)
    tier_cap: int | None = Field(default=None, ge=1, le=6)


class MemoryIn(BaseModel):
    """家长补充一条关于孩子的事实。"""

    student_id: int
    kind: Literal["preference", "fact"] = "fact"
    text: str = Field(min_length=1, max_length=500)
    kp_ids: list[str] = Field(default_factory=list, max_length=10)
    # 这条是哪一科的。空着是不分科，练哪一科都带着。
    subject: str = Field(default="", max_length=20)
    # 家长写的多半是长期的；临时的（这周考试、最近生病）说个有效期，到了就不再带给教练。
    expires: Literal["长期", "仅本周", "30天内"] = "长期"

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        """只有空格等于没写。存进去的是去掉首尾空格的说法。"""
        text = text.strip()
        if not text:
            raise ValueError("写点内容")
        return text


class MemoryEditIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    # 以下几样不给就是不改。
    subject: str | None = Field(default=None, max_length=20)
    kind: Literal["preference", "fact"] | None = None
    kp_ids: list[str] | None = Field(default=None, max_length=10)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        text = text.strip()
        if not text:
            raise ValueError("写点内容")
        return text


class RetireIn(BaseModel):
    reason: str = Field(default="", max_length=300)


class TagsIn(BaseModel):
    """改一道题的标签。个数和长短的规矩在接口里查，为的是回一句看得懂的话。"""

    tags: list[str] = Field(default_factory=list, max_length=20)


class SiteIn(BaseModel):
    """白名单里的一个站点。"""

    host: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=60)
    note: str = Field(default="", max_length=300)


class ExtensionItemIn(BaseModel):
    """登记一条课外材料。"""

    title: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="", max_length=20)
    # 这条材料是哪一科的。不写就照挂的知识点定。
    subject: str = Field(default="", max_length=20)
    license_tag: str = Field(default="", max_length=60)
    kp_ids: list[str] = Field(default_factory=list, max_length=20)
    summary: str = Field(default="", max_length=600)
    # 站点不让程序抓的，家长把正文贴进来
    text: str = Field(default="", max_length=20000)


class ExtensionEditIn(BaseModel):
    """改一条材料的标题、类型、学科、授权标签、摘要。"""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    kind: str | None = Field(default=None, max_length=20)
    subject: str | None = Field(default=None, max_length=20)
    license_tag: str | None = Field(default=None, max_length=60)
    summary: str | None = Field(default=None, max_length=600)
    text: str | None = Field(default=None, max_length=20000)


class PickIn(BaseModel):
    """点开推荐里的第几条，从 0 数。"""

    index: int = Field(ge=0, le=9)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=200)


class WeekTalkIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        """只有空格等于没说。"""
        text = text.strip()
        if not text:
            raise ValueError("说点什么")
        return text


class WeekChangeIn(BaseModel):
    """家长直接改周计划的一处。和教练提的改动是同一种东西，过同一套规则。"""

    op: Literal["move", "skip", "add"] = "move"
    day: str = ""
    kind: Literal["practice", "review", "diagnose", "mix"] = "practice"
    kp_id: str = ""
    to: str = ""
    # 复习、诊断是哪一科的。一科一条，不说是哪一科，同一天有两科的复习就对不上是哪一条。
    subject: str = Field(default="", max_length=20)


class WeekAdjustIn(BaseModel):
    changes: list[WeekChangeIn] = Field(min_length=1, max_length=12)


class FillItemIn(BaseModel):
    """练习卷上的一道题回填：对错、得分、作答。至少给一样。

    主观题（作文、阅读、简答）带了作答、没给分的，按采分点批，得分和对错由批改结果来。
    """

    at: int = Field(ge=1, le=200)
    mark: Literal["correct", "partial", "wrong", "blank"] | None = None
    score_full: float | None = Field(default=None, gt=0, le=1000)
    score_got: float | None = Field(default=None, ge=0, le=1000)
    error_type: str = Field(default="", max_length=20)
    answer_text: str = Field(default="", max_length=4000)


class SheetFillIn(BaseModel):
    """练习卷做完了，一键回填：每一道题的对错或得分（或者只拍作答，打了字）。"""

    items: list[FillItemIn] = Field(min_length=1, max_length=200)
    minutes: int | None = Field(default=None, ge=1, le=600)
    exam_date: str = Field(default="", max_length=20)


class ReviseIn(BaseModel):
    """主观题的第二稿（升格）：改过的全文。"""

    text: str = Field(min_length=1, max_length=4000)


class WeekConfirmIn(BaseModel):
    note: str = Field(default="", max_length=300)
    # 谁定的：家长，还是学生自己（初中起才行，见 weekly.confirm）。
    by: Literal["parent", "student"] = "parent"


class WorksheetIn(BaseModel):
    """家长开一张练习卷：针对这几个薄弱点出题。"""

    student_id: int
    subject: str = Field(default="math", max_length=20)
    # 一个都不挑也行：只勾整篇的题型（阅读、作文）的时候，不用挑知识点。
    kp_ids: list[str] = Field(default_factory=list, max_length=15)
    per_kp: int = Field(default=1, ge=1, le=3)
    tier_mode: str = Field(default="up", max_length=4)
    # 勾上的题型和各出几道，题型编号是 harness.qtypes 里定的：{"reading": 2}。
    # 一个都不给，就照老样子出解答题（文科是填空题）。
    qtypes: dict[str, int] = Field(default_factory=dict)
    # 组合题：几个知识点串成一道题，排在卷子最后。0 是不出。
    combo_size: int = Field(default=0, ge=0, le=3)
    combo_count: int = Field(default=0, ge=0, le=6)


class MockIn(BaseModel):
    """家长开一场模拟考试。"""

    student_id: int
    subject: str = Field(default="math", max_length=20)
    # 考哪几章（章的名字，照知识地图上的）；一个都不给就是这一年级的全部。
    chapters: list[str] = Field(default_factory=list, max_length=80)
    stretch: bool = False  # 拔高：整体高一档
    # 押题卷：每一道考什么按真题的排法定，题目照旧新出。
    predict: bool = False


class AskIn(BaseModel):
    """问怎么用：家长问一句这个应用怎么用。"""

    # 长不长得过分由“问怎么用”自己用中文说，这里的上限只挡住离谱的。
    text: str = Field(min_length=1, max_length=1000)
    # 这段对话的编号。接着上一段问就带上；另起一段不带。
    thread_id: str = Field(default="", max_length=40)
