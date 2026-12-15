# 作者: Niles Yang，商用必究
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app import dates
from app.db.base import Base


def _utcnow() -> datetime:
    """每一行记下自己是什么时候写的。时钟在 app.dates，换时钟时它也跟着走。"""
    return dates.now_utc()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class StudentScopedMixin:
    """带上这个混入的表都是学生私有数据。

    隔离测试会检查：每一张这样的表都有非空的 student_id 列，并且外键指向 students。
    新增学生私有表时必须继承它。
    """

    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), nullable=False, index=True)


# 下面这些是流程里会用到的取值。存进数据库的就是这些字符串。


class SessionStatus(StrEnum):
    ACTIVE = "active"  # 正在练
    WAITING = "waiting"  # 等人确认
    PAUSED = "paused"  # 暂停
    ENDED = "ended"  # 已结束


class ItemStatus(StrEnum):
    PREPARING = "preparing"  # 出题或读题中
    CONFIRMING = "confirming"  # 等学生确认题目读得对不对
    READY = "ready"  # 可以作答
    GRADING = "grading"  # 批改中
    GRADED = "graded"  # 批改完
    SKIPPED = "skipped"  # 学生跳过
    VOID = "void"  # 作废，不出给学生


class ItemSource(StrEnum):
    COACH = "coach"  # 教练出的
    PHOTO = "photo"  # 学生自己拍的
    REVIEW = "review"  # 错题的变式题，到期复习用
    PAPER = "paper"  # 试卷讲解里的题


class Speaker(StrEnum):
    STUDENT = "student"
    COACH = "coach"
    SYSTEM = "system"


class TurnKind(StrEnum):
    MESSAGE = "message"  # 说话
    HINT = "hint"  # 提示
    SOLUTION = "solution"  # 看解答
    GRADING = "grading"  # 批改结果
    NOTE = "note"  # 系统提示


class ArtifactKind(StrEnum):
    QUESTION_PHOTO = "question_photo"  # 题目照片
    WORK_PHOTO = "work_photo"  # 作答照片
    ANSWER_TEXT = "answer_text"  # 打字提交的作答
    PAPER_PAGE = "paper_page"  # 试卷的一页
    PAPER_ITEM = "paper_item"  # 从试卷页上裁下来的一道题
    SOURCE_PAGE = "source_page"  # 挑题用的一页：PDF 拆出来的，或者一整页的照片


class MemoryKind(StrEnum):
    OBSERVATION = "observation"  # 长期观察
    EXPLANATION = "explanation"  # 有效讲法
    PREFERENCE = "preference"  # 喜好和习惯
    FACT = "fact"  # 家长补充的事实
    INTEREST = "interest"  # 探索时表现出的兴趣
    CONCLUSION = "conclusion"  # 每周巩固时提炼出的结论


class RunStatus(StrEnum):
    RUNNING = "running"  # 在跑
    WAITING = "waiting"  # 等人确认
    DONE = "done"  # 跑完
    FAILED = "failed"  # 失败


class StepStatus(StrEnum):
    PENDING = "pending"  # 没轮到
    RUNNING = "running"  # 在跑
    WAITING = "waiting"  # 等人确认
    DONE = "done"  # 做完
    SKIPPED = "skipped"  # 跳过
    FAILED = "failed"  # 失败


class ConfirmationKind(StrEnum):
    WORK_READ = "work_read"  # 作答读得对不对
    QUESTION_READ = "question_read"  # 题目读得对不对
    GRADING = "grading"  # 请人判断对错
    PAPER_READ = "paper_read"  # 卷子读得对不对


class ConfirmationStatus(StrEnum):
    PENDING = "pending"  # 等待
    ACCEPTED = "accepted"  # 看过，没问题
    EDITED = "edited"  # 改过
    REJECTED = "rejected"  # 读错了，重来


class PaperStatus(StrEnum):
    IMPORTING = "importing"  # 录入员在读
    CONFIRMING = "confirming"  # 等人对照确认
    READY = "ready"  # 已入库
    FAILED = "failed"  # 读不出来


class MistakeStatus(StrEnum):
    OPEN = "open"  # 在复习中
    MASTERED = "mastered"  # 五轮复习都过了
    RETIRED = "retired"  # 家长收起


class ReviewStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    SKIPPED = "skipped"  # 这一轮复习没过，后面的作废，从头再来


class PlanStatus(StrEnum):
    ACTIVE = "active"
    DONE = "done"
    EXPIRED = "expired"  # 那一天过去了，没做完


class WeeklyPlanStatus(StrEnum):
    DRAFT = "draft"  # 草案，等家长确认；学生可以商量
    CONFIRMED = "confirmed"
    CLOSED = "closed"  # 这一周过完了


class ReportKind(StrEnum):
    BASELINE = "baseline"  # 起点报告
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    EXAM = "exam"  # 考后复盘
    GAP = "gap"  # 补漏诊断：学过、还没测过的知识点
    BRIDGE = "bridge"  # 学年衔接：升年级时写，上一学年到哪儿了、开学先补什么


class DiagnosisKind(StrEnum):
    BASELINE = "baseline"  # 初始化时看起点
    EXAM = "exam"  # 考后复盘：看这份卷子
    GAP = "gap"  # 补漏：试卷没覆盖到的知识点


class ExtensionStatus(StrEnum):
    CANDIDATE = "candidate"  # 登记了，还没抽检
    APPROVED = "approved"  # 抽检过，可以推荐
    RETIRED = "retired"


class Student(Base, TimestampMixin):
    __tablename__ = "students"

    # 带默认值的字段必须写成 mapped_column(default=...)。
    # 直接写 `x: Mapped[str] = "默认值"` 不会生成列：值只留在内存里的对象上，下次读出来就丢了。
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    nickname: Mapped[str] = mapped_column(default="")
    grade: Mapped[int]  # 6–12，见 app.grades
    semester: Mapped[str] = mapped_column(default="")  # 例如 2026-2027-1
    textbook_editions: Mapped[dict] = mapped_column(JSON, default=dict)
    selected_subjects: Mapped[list] = mapped_column(JSON, default=list)
    coach_name: Mapped[str] = mapped_column(default="教练")
    theme_color: Mapped[str] = mapped_column(default="#3b6ef5")
    avatar: Mapped[str] = mapped_column(default="🦊")
    # created → papers_entered → calibrated → active
    onboarding_state: Mapped[str] = mapped_column(default="created")
    daily_limit_minutes: Mapped[int | None] = mapped_column(default=None)
    # 这个孩子卷子上的题（家长在确认卡上核过的），要不要放进公共题库给另一个孩子练。作答不进公共库。
    share_questions: Mapped[bool] = mapped_column(default=True)
    archived_at: Mapped[datetime | None] = mapped_column(default=None)
    # 本阶段的主攻学科：学科 → 排计划的份数（1 到 5），没写的算 1。优势科低频保鲜、弱科集中火力，
    # 家长定（见 planning.weights_of）。
    subject_weights: Mapped[dict] = mapped_column(JSON, default=dict)


class LlmCallLog(Base):
    """每次调用模型的用量和耗时。student_id 可以为空：系统级的调用不属于哪个学生。"""

    __tablename__ = "llm_call_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    purpose: Mapped[str]
    role: Mapped[str | None]
    student_id: Mapped[int | None] = mapped_column(
        ForeignKey("students.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str]
    model: Mapped[str]
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    # 思考消耗的 token，已包含在 output_tokens 里。
    reasoning_tokens: Mapped[int] = mapped_column(default=0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    success: Mapped[bool] = mapped_column(default=True)
    error: Mapped[str | None]
    detail: Mapped[dict | None] = mapped_column(JSON, default=None)


class AppMeta(Base):
    __tablename__ = "app_meta"

    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str]


class KnowledgePoint(Base, TimestampMixin):
    """知识库里的一个知识点。公共数据，所有学生共用，不含任何学生的内容。"""

    __tablename__ = "knowledge_points"

    id: Mapped[str] = mapped_column(primary_key=True)  # 形如 M6-0103
    subject: Mapped[str] = mapped_column(default="math", index=True)
    grade: Mapped[int] = mapped_column(index=True)  # 第一次正式学的年级，6–12
    strand: Mapped[str] = mapped_column(default="")  # 领域，例如 数与代数
    chapter: Mapped[str] = mapped_column(default="")  # 章
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    position: Mapped[int] = mapped_column(default=0)  # 章内顺序
    # 家长在知识地图页改过的时间。载入知识库时不覆盖改过的行，免得校对成果被冲掉。
    edited_at: Mapped[datetime | None] = mapped_column(default=None)


class KpGradeRequirement(Base):
    """某个年级对某个知识点要求到什么程度。同一个知识点可以在不同年级有不同要求。"""

    __tablename__ = "kp_grade_requirements"

    kp_id: Mapped[str] = mapped_column(ForeignKey("knowledge_points.id"), primary_key=True)
    grade: Mapped[int] = mapped_column(primary_key=True)
    requirement: Mapped[str] = mapped_column(default="")  # 例如 理解 / 掌握 / 运用
    tier_cap: Mapped[int] = mapped_column(default=3)  # 这个年级最高练到第几档，1–6
    edited_at: Mapped[datetime | None] = mapped_column(default=None)


class KpPrerequisite(Base):
    """先修关系：学会 prerequisite_id 才能学 kp_id。"""

    __tablename__ = "kp_prerequisites"

    kp_id: Mapped[str] = mapped_column(ForeignKey("knowledge_points.id"), primary_key=True)
    prerequisite_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_points.id"), primary_key=True
    )


class Question(Base, TimestampMixin):
    """题库。只放验题员验过的题，所有学生共用。

    来源有三种：教练出的；从卷子上录进来的（家长在确认卡上核过）；孩子拍来、家长同意共享的。
    孩子自己拍的题默认不进这里：那是学生私有的，只存在他自己的会话里。
    """

    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math", index=True)
    source: Mapped[str] = mapped_column(default="coach")  # coach / paper / shared
    origin: Mapped[str] = mapped_column(default="")  # 从哪来的，一句话；不写是哪个孩子的
    tags: Mapped[list] = mapped_column(JSON, default=list)  # 公共库里筛选用，比如 期中、2025
    # 这道题是为哪个孩子录进来、给他出的。空的是公共的，谁都能用。
    # 不为空的归那个孩子：他开着“题目贡献到公共库”，别的孩子也能用（见 harness/bank.py）。
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("students.id"), default=None, index=True
    )
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    grade: Mapped[int] = mapped_column(default=0)  # 出题时按哪个年级出的
    difficulty_tier: Mapped[int] = mapped_column(default=2)
    question_type: Mapped[str] = mapped_column(default="")
    stem: Mapped[str]
    solution_steps: Mapped[list] = mapped_column(JSON, default=list)
    final_answer: Mapped[str]
    key_idea: Mapped[str] = mapped_column(default="")  # 一句话的关键思路，给教练出提示用
    verification: Mapped[dict | None] = mapped_column(JSON, default=None)  # 验题员的解答
    figures: Mapped[dict | None] = mapped_column(
        JSON, default=None
    )  # 配图的画法，见 harness.drawing
    # 这道题主要用到哪个思想方法（分类讨论、数形结合、守恒法……）：学科包里目录的编号，
    # 出题员提议、代码按目录核过；没提议的按知识点名字和关键思路里的词对出来
    # （见 packs.methods_of）。
    methods: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(default="active", index=True)  # active / retired
    retired_reason: Mapped[str] = mapped_column(default="")
    times_used: Mapped[int] = mapped_column(default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)


class PracticeSession(Base, TimestampMixin, StudentScopedMixin):
    """一次练习会话。"""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math")
    # active 正在练；waiting 等人确认；paused 暂停；ended 已结束
    status: Mapped[str] = mapped_column(default="active", index=True)
    waiting_for: Mapped[str] = mapped_column(default="")  # 等的是哪一类确认
    # coach 教练出题；photo 拍自己的题；plan 按今天的计划练；review 试卷讲解；explore 课外探索
    mode: Mapped[str] = mapped_column(default="coach")
    focus_kp_id: Mapped[str] = mapped_column(default="", index=True)  # 这次主练的知识点
    # 组合题练习围着转的几个知识点（两到三个）。只练一个的这里空着，记在上面的 focus_kp_id 里。
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    # 讲解和探索不围着某一个知识点转，另记它们挂着的那份卷子、那份计划、那个话题。
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), default=None)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("daily_plans.id"), default=None)
    title: Mapped[str] = mapped_column(default="")  # 探索的话题，或者讲解的卷子名
    ended_at: Mapped[datetime | None] = mapped_column(default=None)
    # student / time_up / daily_limit / paused。time_up、daily_limit 是 0.3.2 以前到点收尾留下的：
    # 现在不按时间收尾了，老记录里还在。
    end_reason: Mapped[str] = mapped_column(default="")
    # 练了多久（秒），结束时写的；练习记录、周报、画像读的都是它。
    elapsed_seconds: Mapped[int] = mapped_column(default=0)
    # 有效作答时长：只算孩子在练的那几段，一段一段记（见 harness/active.py）。
    # v16 以前只有上面那一栏，记的是“从开练到结束过了多久”，开着页面睡一觉也算在练。
    active_seconds: Mapped[int] = mapped_column(default=0)  # 记下来的几段加起来
    active_since: Mapped[datetime | None] = mapped_column(
        default=None
    )  # 这一段从哪一刻起；空的是现在没在练
    summary: Mapped[dict | None] = mapped_column(JSON, default=None)
    feedback_rating: Mapped[int | None] = mapped_column(default=None)
    feedback_note: Mapped[str] = mapped_column(default="")


class SessionItem(Base, TimestampMixin, StudentScopedMixin):
    """会话里的一道题，连同学生的作答和批改。"""

    __tablename__ = "session_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id"), index=True)
    position: Mapped[int] = mapped_column(default=1)  # 这是会话里的第几题
    source: Mapped[str] = mapped_column(default="coach")  # coach / photo
    question_id: Mapped[int | None] = mapped_column(ForeignKey("questions.id"), default=None)
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    tier: Mapped[int] = mapped_column(default=2)
    stem: Mapped[str] = mapped_column(default="")
    figure_note: Mapped[str] = mapped_column(default="")
    solution_steps: Mapped[list] = mapped_column(JSON, default=list)
    final_answer: Mapped[str] = mapped_column(default="")
    key_idea: Mapped[str] = mapped_column(default="")  # 一句话的关键思路，给教练出提示用
    # preparing 出题或读题中；confirming 等学生确认题目；ready 可以作答；grading 批改中；
    # graded 批改完；skipped 学生跳过；void 作废
    status: Mapped[str] = mapped_column(default="preparing", index=True)
    max_hint_level: Mapped[int] = mapped_column(default=0)  # 学生点到过的最高提示等级
    viewed_solution: Mapped[bool] = mapped_column(default=False)
    attempts: Mapped[int] = mapped_column(default=0)
    grading: Mapped[dict | None] = mapped_column(JSON, default=None)
    solved: Mapped[bool] = mapped_column(default=False)  # 这次会话里最终做对过
    # 这道题从哪来：试卷上的哪一题、哪一次到期复习、哪道错题的变式。
    paper_item_id: Mapped[int | None] = mapped_column(ForeignKey("paper_items.id"), default=None)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("reviews.id"), default=None)
    mistake_id: Mapped[int | None] = mapped_column(ForeignKey("mistakes.id"), default=None)
    # 解题辅导的题（学生自己带来的）配的图：画法、要的哪种图、解答分几步、画得怎么样
    # （见 harness/drawing.py）。练习、练习卷的题图存在题库那道题上，这里空着。
    figures: Mapped[dict | None] = mapped_column(JSON, default=None)
    # 这道题在这次练习里是干什么的：空的是正式的题；warm 是开头的热身题（练新课之前，
    # 先把久没练的先修知识点唤醒，见 Engine.begin）。
    role: Mapped[str] = mapped_column(default="")


class SessionTurn(Base, StudentScopedMixin):
    """对话记录里的一句话：学生说的、教练说的、系统提示。只增不改。"""

    __tablename__ = "session_turns"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id"), index=True)
    seq: Mapped[int] = mapped_column(default=0)  # 会话内的先后顺序
    speaker: Mapped[str] = mapped_column(default="coach")  # student / coach / system
    # message 说话；hint 提示；solution 看解答；grading 批改结果；note 系统提示
    kind: Mapped[str] = mapped_column(default="message")
    text: Mapped[str] = mapped_column(default="")
    meta: Mapped[dict | None] = mapped_column(JSON, default=None)  # 动作、提示等级、被改写的记录
    # 这句话是在哪道题上说的。讲评试卷时，界面上按题把对话分开。
    item_id: Mapped[int | None] = mapped_column(ForeignKey("session_items.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Artifact(Base, StudentScopedMixin):
    """学生上传的东西：拍的照片，或者打字提交的作答。"""

    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("session_items.id"), default=None)
    # question_photo 题目照片；work_photo 作答照片；answer_text 打字的作答
    kind: Mapped[str] = mapped_column(default="work_photo")
    path: Mapped[str] = mapped_column(default="")  # 相对数据目录的路径；打字提交的没有
    media_type: Mapped[str] = mapped_column(default="")
    text: Mapped[str] = mapped_column(default="")  # 打字提交的内容
    transcription: Mapped[dict | None] = mapped_column(JSON, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class MemoryItem(Base, TimestampMixin, StudentScopedMixin):
    """教练对一个学生的长期记忆。删掉只是隐藏，不真删。"""

    __tablename__ = "memory_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    # observation 长期观察；explanation 有效讲法；preference 喜好和习惯；fact 家长补充的事实
    kind: Mapped[str] = mapped_column(default="observation")
    text: Mapped[str]
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    error_type: Mapped[str] = mapped_column(default="")
    # 是哪一科的。空着表示不分科：练哪一科都带给教练。以前记下的都是空着的。
    subject: Mapped[str] = mapped_column(default="")
    source_session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    hidden_at: Mapped[datetime | None] = mapped_column(default=None)
    # 这条记忆被见过几回。模型说“这条和已经知道的那条是同一件事”，或者文字几乎一样的又来了，
    # 就给那条加一，不另记一条。
    evidence_count: Mapped[int] = mapped_column(default=1)
    # 家长写的短期备注到什么时候为止；空的是长期有效。到期了的不再带给教练（见 memory.expire）。
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    # 被哪一条长期结论取代了；空的是没被取代。
    superseded_by: Mapped[int | None] = mapped_column(default=None)
    # 收起来的原因，说给家长听的；没收起来是空的。
    hidden_why: Mapped[str] = mapped_column(default="")


class StudentKpState(Base, TimestampMixin, StudentScopedMixin):
    """一个学生对一个知识点的掌握度和当前练的档位。数字全部由代码算。"""

    __tablename__ = "student_kp_states"

    __table_args__ = (UniqueConstraint("student_id", "kp_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kp_id: Mapped[str] = mapped_column(index=True)
    rating: Mapped[float] = mapped_column(default=1.0)  # 掌握度，放在 1–5 的难度档尺度上
    tier: Mapped[int] = mapped_column(default=1)  # 当前练的档位
    attempts: Mapped[int] = mapped_column(default=0)
    correct: Mapped[int] = mapped_column(default=0)
    streak: Mapped[int] = mapped_column(default=0)
    last_practised_at: Mapped[datetime | None] = mapped_column(default=None)


class DecisionRow(Base, StudentScopedMixin):
    """决策日志：每次调用模型，模型提议了什么，把关后用了什么。"""

    __tablename__ = "decision_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    ts: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    purpose: Mapped[str]
    role: Mapped[str] = mapped_column(index=True)
    # accepted 采纳；rewritten 改写；fallback 兜底；failed 失败；running 未结
    status: Mapped[str] = mapped_column(default="running", index=True)
    proposal: Mapped[str] = mapped_column(default="")
    final: Mapped[str] = mapped_column(default="")
    changes: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(default="")
    attempts: Mapped[int] = mapped_column(default=0)
    latency_ms: Mapped[int] = mapped_column(default=0)


class Confirmation(Base, TimestampMixin, StudentScopedMixin):
    """要人来确认的事。流程停在这里等，确认后接着跑。"""

    __tablename__ = "confirmations"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    # 不属于任何一次练习的确认卡，挂在它所属的那份卷子上。
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), default=None)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("session_items.id"), default=None)
    # work_read 作答读得对不对；question_read 题目读得对不对；
    # grading 请人判断对错；paper_read 卷子读得对不对
    kind: Mapped[str] = mapped_column(default="work_read")
    # pending 等待；accepted 看过没问题；edited 改过；rejected 读错了，重来
    status: Mapped[str] = mapped_column(default="pending", index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)  # 给人看的：图片地址、转写文字
    resolution: Mapped[dict | None] = mapped_column(JSON, default=None)
    run_id: Mapped[int | None] = mapped_column(default=None)  # 等它的那条流水线
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)


class PipelineRun(Base, TimestampMixin, StudentScopedMixin):
    """一条流水线的一次运行：出题、读题、批改、收尾。"""

    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), default=None)
    kind: Mapped[str] = mapped_column(
        default=""
    )  # prepare_item / read_question / grade / wrap_up / intake_paper …
    # running 在跑；waiting 等人确认；done 跑完；failed 失败
    status: Mapped[str] = mapped_column(default="running", index=True)
    context: Mapped[dict] = mapped_column(JSON, default=dict)  # 这条流水线的输入
    error: Mapped[str] = mapped_column(default="")


class PipelineStep(Base):
    """流水线里的一步。做完的记下产出，续跑时直接用。"""

    __tablename__ = "pipeline_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    seq: Mapped[int] = mapped_column(default=0)
    name: Mapped[str] = mapped_column(default="")
    # pending 没轮到；running 在跑；waiting 等人确认；done 做完；skipped 跳过；failed 失败
    status: Mapped[str] = mapped_column(default="pending")
    output: Mapped[dict | None] = mapped_column(JSON, default=None)
    error: Mapped[str] = mapped_column(default="")


# ---------- 试卷 ----------
# 日期一律存本地的 ISO 日期（"2026-12-12"），不带时间：到期、按天算的计划都只看日期。


class Paper(Base, TimestampMixin, StudentScopedMixin):
    """一份录进来的卷子：孩子考过的试卷、带批改的练习。"""

    __tablename__ = "papers"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math")
    title: Mapped[str] = mapped_column(default="")  # 卷首读出来的标题，家长可以改
    grade: Mapped[int] = mapped_column(default=0)  # 这份卷子是几年级的
    exam_date: Mapped[str] = mapped_column(default="")  # 哪天考的，没填就空
    total_score: Mapped[float | None] = mapped_column(default=None)
    score: Mapped[float | None] = mapped_column(default=None)  # 实得总分
    # importing 录入员在读；confirming 等人对照确认；ready 已入库；failed 读不出来
    status: Mapped[str] = mapped_column(default="importing", index=True)
    pages: Mapped[list] = mapped_column(JSON, default=list)  # 每一页照片的编号，按页序
    note: Mapped[str] = mapped_column(default="")
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    # 自己出的练习卷、模拟卷做完回填进来的：是哪一张卷子。拍照录进来的卷子这里是空的。
    worksheet_id: Mapped[int | None] = mapped_column(ForeignKey("worksheets.id"), default=None)
    # 孩子做完这份卷子用了几分钟（回填时家长填的）。限时卷看配速用；拍照录的卷子不知道，是空的。
    minutes_taken: Mapped[int | None] = mapped_column(default=None)


class PaperItem(Base, TimestampMixin, StudentScopedMixin):
    """卷子上的一道题：题目、孩子当时的作答、老师的记号、参考解答。"""

    __tablename__ = "paper_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    position: Mapped[int] = mapped_column(default=1)
    number: Mapped[str] = mapped_column(default="")  # 题号，照卷面的写法
    page: Mapped[int] = mapped_column(default=1)  # 在第几页
    box: Mapped[list] = mapped_column(JSON, default=list)  # [x0, y0, x1, y1]，相对页宽页高的千分比
    stem: Mapped[str] = mapped_column(default="")
    options: Mapped[list] = mapped_column(JSON, default=list)
    kind: Mapped[str] = mapped_column(default="solve")  # choice / fill / solve
    figure_note: Mapped[str] = mapped_column(default="")
    student_answer: Mapped[str] = mapped_column(default="")  # 读出来的手写作答
    # 这道题连同作答在卷面上的截图，讲评时给孩子看
    answer_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("artifacts.id"), default=None)
    # 老师给的记号：none / correct / wrong / partial / blank
    mark: Mapped[str] = mapped_column(default="none")
    score_full: Mapped[float | None] = mapped_column(default=None)
    score_got: Mapped[float | None] = mapped_column(default=None)
    teacher_comment: Mapped[str] = mapped_column(default="")
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    tier: Mapped[int] = mapped_column(default=3)
    # 参考解答由验题员独立解出来，在确认卡上核过。以后的讲解以它为准。
    solution_steps: Mapped[list] = mapped_column(JSON, default=list)
    final_answer: Mapped[str] = mapped_column(default="")
    key_idea: Mapped[str] = mapped_column(default="")
    # 卷面上没有老师的记号时，由批改员判。
    grading: Mapped[dict | None] = mapped_column(JSON, default=None)
    error_type: Mapped[str] = mapped_column(default="")
    first_error_step: Mapped[int | None] = mapped_column(default=None)
    question_id: Mapped[int | None] = mapped_column(ForeignKey("questions.id"), default=None)
    reviewed: Mapped[bool] = mapped_column(default=False)  # 试卷讲解里讲过没有


# ---------- 错题和复习 ----------


class Mistake(Base, TimestampMixin, StudentScopedMixin):
    """一道错题：练习里没做出来的，或者卷子上做错的。变式题照着它出。"""

    __tablename__ = "mistakes"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math")
    source: Mapped[str] = mapped_column(default="session_item")  # session_item / paper_item
    source_id: Mapped[int] = mapped_column(default=0)
    origin: Mapped[str] = mapped_column(default="")  # 从哪来的，一句话：哪次练习、哪份卷子的第几题
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    error_type: Mapped[str] = mapped_column(default="")
    tier: Mapped[int] = mapped_column(default=3)
    stem: Mapped[str] = mapped_column(default="")
    student_answer: Mapped[str] = mapped_column(default="")
    first_error_step: Mapped[int | None] = mapped_column(default=None)
    solution_steps: Mapped[list] = mapped_column(JSON, default=list)
    final_answer: Mapped[str] = mapped_column(default="")
    photo_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("artifacts.id"), default=None)
    # open 复习中；mastered 五轮都过了；retired 家长收起
    status: Mapped[str] = mapped_column(default="open", index=True)
    times_reviewed: Mapped[int] = mapped_column(default=0)
    times_correct: Mapped[int] = mapped_column(default=0)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
    closed_at: Mapped[datetime | None] = mapped_column(default=None)
    note: Mapped[str] = mapped_column(default="")
    # 这道错题走哪条复习路线（见 harness/mistakes.py）：slip 手误一类的，两轮轻量复核；
    # gap 概念、策略一类的，五轮，变式题换外壳。记下的时候按错因定。
    lane: Mapped[str] = mapped_column(default="")


class Review(Base, TimestampMixin, StudentScopedMixin):
    """一次到期复习：哪道错题、第几次、哪天到期。错题按 1、3、7、15、30 天各重做一次变式题。"""

    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("mistake_id", "cycle", "sequence"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    mistake_id: Mapped[int] = mapped_column(ForeignKey("mistakes.id"), index=True)
    cycle: Mapped[int] = mapped_column(default=1)  # 第几轮。复习没过就从头再来一轮
    sequence: Mapped[int] = mapped_column(default=1)  # 这一轮里的第几次，1 到 5
    interval_days: Mapped[int] = mapped_column(default=1)
    due_day: Mapped[str] = mapped_column(default="", index=True)  # 哪天到期
    # pending 没到或没做；done 做了；skipped 这一轮没过，后面的作废
    status: Mapped[str] = mapped_column(default="pending", index=True)
    result: Mapped[str] = mapped_column(default="")  # correct / wrong
    session_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("session_items.id"), default=None
    )
    question_id: Mapped[int | None] = mapped_column(ForeignKey("questions.id"), default=None)
    done_at: Mapped[datetime | None] = mapped_column(default=None)


# ---------- 计划和报告 ----------


class DailyPlan(Base, TimestampMixin, StudentScopedMixin):
    """一天的计划：由周期引擎排，今天是哪几件事。"""

    __tablename__ = "daily_plans"
    __table_args__ = (UniqueConstraint("student_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[str] = mapped_column(default="")
    # 每一项：{kind: review / practice / diagnose, kp_id, tier, minutes, review_ids, title}
    entries: Mapped[list] = mapped_column(JSON, default=list)
    minutes: Mapped[int] = mapped_column(default=0)
    # active 还没做完；done 做完了；expired 那一天过去了
    status: Mapped[str] = mapped_column(default="active", index=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    note: Mapped[str] = mapped_column(default="")


class WeeklyPlan(Base, TimestampMixin, StudentScopedMixin):
    """一周的计划。先是草案，学生可以商量，家长确认了才算数。"""

    __tablename__ = "weekly_plans"
    __table_args__ = (UniqueConstraint("student_id", "week_start"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    week_start: Mapped[str] = mapped_column(default="")  # 周一的日期
    # {goal, focus: [知识点编号], sessions: [{day, minutes, kind, kp_id}], note}
    draft: Mapped[dict] = mapped_column(JSON, default=dict)
    talk: Mapped[list] = mapped_column(JSON, default=list)  # 学生和教练商量计划的来回
    # draft 草案；confirmed 家长确认了；closed 这一周过完了
    status: Mapped[str] = mapped_column(default="draft", index=True)
    parent_note: Mapped[str] = mapped_column(default="")
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    closed_at: Mapped[datetime | None] = mapped_column(default=None)
    # 谁定的这一周：parent 家长；student 孩子自己（家长放手的学段才许，见 weekly.confirm）。
    # 以前的都是家长定的，这里是空的。
    confirmed_by: Mapped[str] = mapped_column(default="")


class Report(Base, TimestampMixin, StudentScopedMixin):
    """一份报告：起点报告、周报、月报、考后复盘。数字由代码算，结论由模型写、过关卡。"""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math")
    # baseline 起点；weekly 周；monthly 月；exam 考后复盘
    kind: Mapped[str] = mapped_column(default="weekly", index=True)
    title: Mapped[str] = mapped_column(default="")
    period_start: Mapped[str] = mapped_column(default="")
    period_end: Mapped[str] = mapped_column(default="")
    numbers: Mapped[dict] = mapped_column(JSON, default=dict)
    # 每条结论：{text, evidence: [{kind, id, label}]}，证据指向原题，能点回去
    conclusions: Mapped[list] = mapped_column(JSON, default=list)
    narrative: Mapped[str] = mapped_column(default="")
    source_id: Mapped[int | None] = mapped_column(default=None)  # 来自哪份卷子


class Diagnosis(Base, TimestampMixin, StudentScopedMixin):
    """诊断员的一次判断：哪些知识点稳、哪些不稳、哪些不会。"""

    __tablename__ = "diagnoses"

    id: Mapped[int] = mapped_column(primary_key=True)
    # baseline 初始化时看起点；gap 补漏，看试卷没覆盖到的知识点
    kind: Mapped[str] = mapped_column(default="baseline")
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), default=None)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    # 每条：{kp_id, status: mastered / shaky / missing, evidence}
    findings: Mapped[list] = mapped_column(JSON, default=list)
    focus: Mapped[list] = mapped_column(JSON, default=list)  # 建议先补的，最多三个
    note: Mapped[str] = mapped_column(default="")


class TierChange(Base, StudentScopedMixin):
    """一次升档或降档：谁定的、为什么。"""

    __tablename__ = "tier_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("session_items.id"), default=None)
    kp_id: Mapped[str] = mapped_column(default="", index=True)
    from_tier: Mapped[int] = mapped_column(default=0)
    to_tier: Mapped[int] = mapped_column(default=0)
    reason: Mapped[str] = mapped_column(default="")
    decided_by: Mapped[str] = mapped_column(default="code")  # code / coach / student
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Consolidation(Base, TimestampMixin, StudentScopedMixin):
    """一周的记忆巩固：合并了哪些情景，提炼出了什么结论。"""

    __tablename__ = "consolidations"

    id: Mapped[int] = mapped_column(primary_key=True)
    week_start: Mapped[str] = mapped_column(default="")
    merged: Mapped[int] = mapped_column(default=0)
    notes: Mapped[list] = mapped_column(JSON, default=list)


# ---------- 进度和学年 ----------


class StudyProgress(Base, TimestampMixin, StudentScopedMixin):
    """学校讲到哪了。补漏诊断和排计划都只看到这里为止的知识点。"""

    __tablename__ = "study_progress"
    __table_args__ = (UniqueConstraint("student_id", "subject", "grade"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math")
    grade: Mapped[int] = mapped_column(default=0)
    # 本年级每一章的状态：{"第 3 章 …": "taught" | "current"}。没写的章是还没讲。
    chapter_states: Mapped[dict] = mapped_column(JSON, default=dict)
    upto_kp_id: Mapped[str] = mapped_column(
        default=""
    )  # 讲到的最后一个知识点（照上面的状态算出来的）
    note: Mapped[str] = mapped_column(default="")


class GradeMove(Base, StudentScopedMixin):
    """升了一个年级。掌握度留着，档位上限按新年级重新看。"""

    __tablename__ = "grade_moves"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_grade: Mapped[int] = mapped_column(default=0)
    to_grade: Mapped[int] = mapped_column(default=0)
    note: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


# ---------- 课外知识探索 ----------


class ExploreTopic(Base, TimestampMixin, StudentScopedMixin):
    """孩子探索过的一个话题：他问了什么，挂了哪些知识点。不算掌握度，算每日时长。"""

    __tablename__ = "explore_topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), default=None)
    subject: Mapped[str] = mapped_column(default="math")
    question: Mapped[str] = mapped_column(default="")  # 他一开始问的
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(default="")  # 聊完记下的：他想知道什么，聊到了哪里
    plan_pending: Mapped[bool] = mapped_column(default=False)  # 开始探索时今天的计划还没做完
    seconds: Mapped[int] = mapped_column(default=0)
    # 推荐员为这个话题挑的材料，一条一项：{id, title, url, reason, kp_ids, license_tag, opened}。
    picks: Mapped[list] = mapped_column(JSON, default=list)


class Recommendation(Base, TimestampMixin, StudentScopedMixin):
    """推荐员一周挑的一次课外内容。"""

    __tablename__ = "recommendations"

    id: Mapped[int] = mapped_column(primary_key=True)
    week_start: Mapped[str] = mapped_column(default="", index=True)
    # 每项：{title, url, reason, kp_ids, license_tag}
    items: Mapped[list] = mapped_column(JSON, default=list)
    # pending 还没看；opened 点开过；dismissed 不感兴趣
    status: Mapped[str] = mapped_column(default="pending")
    feedback: Mapped[str] = mapped_column(default="")


class Worksheet(Base, TimestampMixin, StudentScopedMixin):
    """家长针对孩子的薄弱点出的一张练习卷：打印出来在纸上做，导出成 PDF。"""

    __tablename__ = "worksheets"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(default="math")
    title: Mapped[str] = mapped_column(default="")
    # drafting 还在出；ready 出好了；interrupted 出到一半停了（应用关掉），可以接着出
    status: Mapped[str] = mapped_column(default="drafting", index=True)
    # 档位怎么定的：now 现在练到第几档就出第几档；up 比现在高一档；或者直接是第几档（"3" 到 "6"）
    tier_mode: Mapped[str] = mapped_column(default="up")
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    # 针对哪些知识点、勾了哪些题型（题型编号：出几道）。两种都没勾的卷子开不了。
    # v12 以前开的卷子这两列是空的：知识点从题目上倒推，题型算没勾。
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    qtypes: Mapped[dict] = mapped_column(JSON, default=dict)


class WorksheetItem(Base, TimestampMixin, StudentScopedMixin):
    """练习卷上的一道题：针对哪个知识点、第几档、出出来的是题库里的哪一道。"""

    __tablename__ = "worksheet_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    worksheet_id: Mapped[int] = mapped_column(ForeignKey("worksheets.id"), index=True)
    at: Mapped[int] = mapped_column(default=1)  # 卷子上第几题
    # 单题：kp_id 是它考的知识点。成套的题型（阅读、作文）：kp_id 是这一篇优先围绕的知识点，不绑死。
    kp_id: Mapped[str] = mapped_column(default="")
    qtype: Mapped[str] = mapped_column(default="")  # 题型编号；空的是没勾题型的卷子
    tier: Mapped[int] = mapped_column(default=3)
    question_id: Mapped[int | None] = mapped_column(ForeignKey("questions.id"), default=None)
    # pending 还没出；ok 出好了；failed 几回都没对上，这一题空着
    status: Mapped[str] = mapped_column(default="pending", index=True)
    note: Mapped[str] = mapped_column(default="")  # 没出出来的原因


class MockExam(Base, TimestampMixin, StudentScopedMixin):
    """一场模拟考试：一张照上海中考、高考卷的题型出的整卷，就是练习卷表里的一张。

    卷面上的题就是那张练习卷的题（worksheet_items）。这里只记考试自己的事。
    """

    __tablename__ = "mock_exams"

    id: Mapped[int] = mapped_column(primary_key=True)
    worksheet_id: Mapped[int] = mapped_column(ForeignKey("worksheets.id"), unique=True)
    subject: Mapped[str] = mapped_column(default="math")
    style: Mapped[str] = mapped_column(default="")  # 中考 / 高考
    minutes: Mapped[int] = mapped_column(default=0)  # 限时几分钟
    total_score: Mapped[float | None] = mapped_column(default=None)  # 满分
    stretch: Mapped[bool] = mapped_column(default=False)  # 拔高：整体高一档
    # 出卷时每一道题的位置：[题型编号, 分值, 档位, 补充要求]，按卷面顺序。
    # 孩子升了学段以后也照这份算分。
    plan: Mapped[list] = mapped_column(JSON, default=list)
    # 押题卷：每一道考什么是按真题的排法定的（见 app.exams）。
    # reasons 是每一道的依据，给家长看的话。
    predict: Mapped[bool] = mapped_column(default=False)
    reasons: Mapped[list | None] = mapped_column(JSON, default=None)


# ---------- 拓展库（公共数据，不含孩子的内容） ----------


class ExtensionSite(Base):
    """白名单：家长允许孩子看的站点。给孩子的链接只能出自这里。"""

    __tablename__ = "extension_sites"

    id: Mapped[int] = mapped_column(primary_key=True)
    host: Mapped[str] = mapped_column(unique=True)  # 域名，例如 baike.baidu.com
    name: Mapped[str] = mapped_column(default="")
    note: Mapped[str] = mapped_column(default="")
    allowed_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ExtensionItem(Base, TimestampMixin):
    """拓展库里的一条：文章、视频或者小仿真。登记授权，挂知识点，写中文摘要。"""

    __tablename__ = "extension_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(default="")
    url: Mapped[str] = mapped_column(default="", index=True)
    host: Mapped[str] = mapped_column(default="", index=True)
    kind: Mapped[str] = mapped_column(default="")  # article / video / simulation
    subject: Mapped[str] = mapped_column(default="math")  # 这条材料是哪一科的
    license_tag: Mapped[str] = mapped_column(default="")  # 授权标签，推荐时原样带给学生
    kp_ids: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(default="")
    # candidate 登记了没抽检；approved 抽检过，可以推荐；retired 下架
    status: Mapped[str] = mapped_column(default="candidate", index=True)
    source: Mapped[str] = mapped_column(default="")  # 家长登记，还是推荐员提议
    checked_at: Mapped[datetime | None] = mapped_column(default=None)
    times_opened: Mapped[int] = mapped_column(default=0)
    # 抓下来的正文，最多两万字。推荐员挑材料、写摘要时看。
    text: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(default="")  # 抽检时写的一句
