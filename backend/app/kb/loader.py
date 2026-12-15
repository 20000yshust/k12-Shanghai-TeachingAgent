# 作者: Niles Yang，商用必究
"""知识库数据文件：格式校验和载入。

数据文件是 app/kb/data/<学科>/<地区>.yaml，一个学科一份。载入是幂等的：重复跑只会更新，不会重复建。
家长在知识地图页改过的行（edited_at 有值）不被覆盖，免得校对成果被冲掉。

载入之后库和这一份数据文件对齐（refresh）：文件里删掉的知识点退场。退场只删没人用、家长也没改过的，
见 retire。应用启动时拿数据文件的指纹比一比，改过的才重新载入（harness/subjects.py）。
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import JSON, delete, select
from sqlalchemy.orm import Session

from app.db.models import AppMeta, KnowledgePoint, KpGradeRequirement, KpPrerequisite
from app.files import files_in
from app.llm.usage import utcnow

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_FILE = DATA_DIR / "math" / "shanghai.yaml"  # 数学的那一份；别的学科在旁边的目录里
# app_meta 里记着每个学科上次载入时数据文件的指纹，键是这个前缀加学科名。
FINGERPRINT_PREFIX = "kb_file:"

Level = Literal["识记", "理解", "掌握", "运用"]
Unit = Literal["章", "单元"]
GRADES = (6, 7, 8, 9, 10, 11, 12)
# 知识点上记的章名：“第 3 章 …”或者“第 3 单元 …”；章号没接着排的年级前面还有册名。
# 怎么从章名里认出章号和名字，见 app.kb.store。

# 数据文件里写错的字段名直接报错，不要悄悄忽略。
STRICT = ConfigDict(extra="forbid")


class KbPoint(BaseModel):
    """一个知识点。不写的项用所在章的默认值。"""

    model_config = STRICT

    # 形如 M6-0103：学科字母、年级、章序两位、知识点序号两位。
    # 章序是所在章在这个年级里排第几（从 01 起，衔接复习章是 00），不是课本上的章号。
    id: str = Field(pattern=r"^[A-Z]\d{1,2}-\d{4}$")
    name: str = Field(min_length=1, max_length=60)
    sections: str = ""  # 课本上的小节，写给人校对用
    level: Level | None = None
    cap: int | None = Field(default=None, ge=1, le=6)
    strand: str | None = None
    requires: list[str] = []


class KbChapter(BaseModel):
    model_config = STRICT

    number: int  # 课本上的章号（语文、英语是单元号）
    name: str = Field(min_length=1)
    # 哪一册。一个年级里章号没接着排的（英语每册都从 Unit 1 开始，物理高二从第 12 章回到第 1 章），
    # 章名前面要带上它，不然分不清是哪一册的。
    volume: str = ""
    strand: str = ""
    level: Level = "掌握"
    cap: int | None = Field(default=None, ge=1, le=6)
    points: list[KbPoint] = Field(min_length=1)


class KbGrade(BaseModel):
    model_config = STRICT

    grade: int = Field(ge=6, le=12)
    name: str = Field(min_length=1)
    default_cap: int = Field(default=6, ge=1, le=6)
    chapters: list[KbChapter] = Field(min_length=1)


class KbData(BaseModel):
    model_config = STRICT

    subject: str = Field(min_length=1, pattern=r"^[a-z][a-z_]*$")
    # 知识点编号开头的字母。不给就取学科名的首字母；首字母撞了的（化学、语文）要在文件里写明。
    code: str = Field(default="", pattern=r"^[A-Z]$")
    # 课本上怎么称呼一章：数学、物理、化学叫章，语文、英语叫单元。
    unit: Unit = "章"
    region: str = Field(min_length=1)
    textbook: str = ""
    edition_note: str = ""
    sources: list[str] = []
    # 这个学科在哪些年级开：都在 6 到 12 之间，从小到大排，不必连着。
    # 物理、化学八年级、九年级才开始；上海地理六、七年级开，初二初三不开，高中再开。
    grades: list[KbGrade] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> KbData:
        self.code = self.code or self.subject[:1].upper()
        covered = [item.grade for item in self.grades]
        if len(set(covered)) != len(covered):
            raise ValueError("一个学科每个年级只能写一次")
        if sorted(covered) != [item.grade for item in self.grades]:
            raise ValueError("一个学科的年级要从小到大排")
        seen: dict[str, int] = {}
        for item in self.grades:
            # 编号里的两位是这一章在这个年级里排第几，不是课本上的章号（物理九年级从第 10 章排起）。
            # 章号是 0 的是课本前面加的衔接复习章，一定排在最前面，编号记 00。
            start = 0 if item.chapters[0].number == 0 else 1
            for number, chapter in enumerate(item.chapters, start=start):
                for point in chapter.points:
                    grade_part, tail = point.id.split("-")
                    if point.id in seen:
                        raise ValueError(f"知识点编号重复：{point.id}")
                    if grade_part != f"{self.code}{item.grade}" or tail[:2] != f"{number:02d}":
                        raise ValueError(f"{point.id} 的编号和它所在的年级、章对不上")
                    seen[point.id] = item.grade
            for chapter in item.chapters:
                if self._restarts(item) and not chapter.volume:
                    raise ValueError(
                        f"{item.grade} 年级的章号没有接着排，每一章都要写明在哪一册（volume）"
                    )
        for item in self.grades:
            for chapter in item.chapters:
                for point in chapter.points:
                    for prerequisite in point.requires:
                        if prerequisite == point.id:
                            raise ValueError(f"{point.id} 把自己写成了先修")
                        if prerequisite not in seen:
                            raise ValueError(
                                f"{point.id} 的先修 {prerequisite} 不在本学科的数据文件里"
                            )
        return self

    @staticmethod
    def _restarts(item: KbGrade) -> bool:
        """这个年级的章号是不是没有接着排：后面又用到了前面用过的章号（英语每册都从 Unit 1
        开始），或者章号回头了（物理高二：必修第三册第 9–12 章，选择性必修第一册从第 1 章排起）。
        这样的年级光看章号分不清是哪一册的，章名前面要带册名。"""
        numbers = [chapter.number for chapter in item.chapters]
        return len(set(numbers)) != len(numbers) or numbers != sorted(numbers)

    def chapter_label(self, item: KbGrade, chapter: KbChapter) -> str:
        """知识点上记的章名。章号没接着排的年级前面带上册名；别的不带（数学的章名一直是这样的，不改）。"""
        lead = f"{chapter.volume} " if self._restarts(item) else ""
        return f"{lead}第 {chapter.number} {self.unit} {chapter.name}"

    def rows(self) -> Iterator[KpRow]:
        """摊平成一行一个知识点，默认值都填好。"""
        for item in self.grades:
            for chapter in item.chapters:
                for position, point in enumerate(chapter.points, start=1):
                    sections = f"课本 {point.sections}" if point.sections else ""
                    yield KpRow(
                        id=point.id,
                        grade=item.grade,
                        position=position,
                        chapter=self.chapter_label(item, chapter),
                        name=point.name,
                        description="，".join(part for part in (chapter.volume, sections) if part),
                        strand=point.strand or chapter.strand,
                        level=point.level or chapter.level,
                        tier_cap=point.cap or chapter.cap or item.default_cap,
                        requires=tuple(point.requires),
                    )


class KpRow(BaseModel):
    id: str
    grade: int
    position: int
    chapter: str
    name: str
    description: str
    strand: str
    level: str
    tier_cap: int
    requires: tuple[str, ...]


def data_files() -> list[Path]:
    """每个学科的数据文件，按学科名排。插件带进来的学科（应用自己的文件夹里还没有的）也在。"""
    return files_in(DATA_DIR, "*/*.yaml")


def read(path: Path | None = None) -> KbData:
    """读出并校验一个数据文件（不给就是数学的）。格式不对直接报错，并指出是哪里。"""
    path = path or DATA_FILE
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return KbData.model_validate(data)


def read_all() -> list[KbData]:
    """所有学科的数据文件。哪一份格式不对，报错里带上是哪个学科的。"""
    found: list[KbData] = []
    for path in data_files():
        try:
            found.append(read(path))
        except ValidationError as error:
            raise ValueError(f"{path.parent.name} 的数据文件有问题：{error}") from error
    check_codes(found)
    return found


def check_codes(datas: list[KbData]) -> None:
    """两个学科的知识点编号不能开同一个头。"""
    codes: dict[str, str] = {}
    for data in datas:
        other = codes.get(data.code)
        if other is not None:
            raise ValueError(f"{other} 和 {data.subject} 的编号字母都是 {data.code}，得分开")
        codes[data.code] = data.subject


def subject_file(subject: str) -> Path | None:
    """一个学科的数据文件：它的目录里排在第一的那份。没有这个目录、目录里没有数据文件，回 None。"""
    path = DATA_DIR / subject
    files = files_in(path, "*.yaml")
    return files[0] if files else None


def read_subject(subject: str) -> KbData | None:
    """读一个学科的数据文件。没有这个学科的数据文件就回 None。"""
    path = subject_file(subject)
    return read(path) if path else None


def fingerprint(path: Path) -> str:
    """一个数据文件现在的指纹。启动时拿它和上次载入时记下的比，文件没改就不用再载入。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_current(db: Session, subject: str, path: Path) -> bool:
    """库里的这一科是不是就是照现在这个数据文件载入的。没记过指纹的（老版本的库）都当不是。"""
    row = db.get(AppMeta, f"{FINGERPRINT_PREFIX}{subject}")
    return row is not None and row.value == fingerprint(path)


def remember(db: Session, subject: str, path: Path) -> None:
    """记下这一科是照哪份数据文件载入的。"""
    db.merge(AppMeta(key=f"{FINGERPRINT_PREFIX}{subject}", value=fingerprint(path)))
    db.commit()


def sync(db: Session, data: KbData) -> dict:
    """把一份数据文件载入数据库。已有的行更新，没有的新建，家长改过的不动。"""
    existing = {kp.id: kp for kp in db.scalars(select(KnowledgePoint)).all()}
    report = {"created": 0, "updated": 0, "kept": 0, "prerequisites": 0}
    for row in data.rows():
        kp = existing.get(row.id)
        if kp is None:
            kp = KnowledgePoint(id=row.id)
            db.add(kp)
            report["created"] += 1
        elif kp.edited_at is not None:
            report["kept"] += 1
        else:
            report["updated"] += 1
        # 归类跟着数据文件走；名称和要求，家长改过就不覆盖。
        kp.subject, kp.grade, kp.position = data.subject, row.grade, row.position
        kp.strand, kp.chapter = row.strand, row.chapter
        if kp.edited_at is not None:
            continue
        kp.name, kp.description = row.name, row.description
        required = db.get(KpGradeRequirement, (row.id, row.grade))
        if required is None:
            required = KpGradeRequirement(kp_id=row.id, grade=row.grade)
            db.add(required)
        if required.edited_at is None:
            required.requirement, required.tier_cap = row.level, row.tier_cap

    rows = list(data.rows())
    # 先修关系没有逐条改过的记录，这个学科的整个按数据文件重来；别的学科的不动。
    db.execute(delete(KpPrerequisite).where(KpPrerequisite.kp_id.in_([row.id for row in rows])))
    for row in rows:
        for prerequisite in row.requires:
            db.add(KpPrerequisite(kp_id=row.id, prerequisite_id=prerequisite))
            report["prerequisites"] += 1
    db.commit()
    return report


def _mentioned(value: object, wanted: set[str]) -> set[str]:
    """value 里出现了哪些编号：value 本身就是编号，或者列表、字典里（可以嵌套）有它。"""
    if isinstance(value, str):
        return {value} & wanted
    found: set[str] = set()
    if isinstance(value, dict):
        parts = value.values()
    elif isinstance(value, (list, tuple)):
        parts = value
    else:
        return found
    for part in parts:
        found |= _mentioned(part, wanted)
    return found


def referenced(db: Session, ids: Iterable[str]) -> set[str]:
    """这些知识点编号还出现在库里的哪些地方。知识库自己的三张表不算。

    挨个查每张表里以 kp_id 结尾的栏和存着列表、字典的栏：栏里直接写着这个编号，或者列表、字典里
    嵌着它，都算用到。
    """
    wanted = set(ids)
    found: set[str] = set()
    own = (KnowledgePoint, KpGradeRequirement, KpPrerequisite)
    for mapper in KnowledgePoint.registry.mappers:
        if mapper.class_ in own:
            continue
        columns = [
            column
            for column in mapper.selectable.columns
            if column.key.endswith("kp_id") or isinstance(column.type, JSON)
        ]
        for row in db.execute(select(*columns)).all() if columns else ():
            for value in row:
                found |= _mentioned(value, wanted)
    return found


def retire(db: Session, data: KbData) -> dict:
    """数据文件里已经没有的、这一学科的知识点退场。

    删掉的只是没人用、家长也没改过的。家长改过的不动（校对成果还在它身上）；
    库里还有记录用到它的也不动（删了那些记录就对不上号），留一条日志说明。
    """
    kept = {row.id for row in data.rows()}
    orphans = db.scalars(
        select(KnowledgePoint).where(
            KnowledgePoint.subject == data.subject,
            KnowledgePoint.id.not_in(kept),
        )
    ).all()
    if not orphans:
        return {"retired": 0, "stranded": 0}
    edited = {kp.id for kp in orphans if kp.edited_at is not None}
    used = referenced(db, [kp.id for kp in orphans if kp.id not in edited])
    stranded = edited | used
    going = [kp.id for kp in orphans if kp.id not in stranded]
    if going:
        db.execute(delete(KpGradeRequirement).where(KpGradeRequirement.kp_id.in_(going)))
        db.execute(
            delete(KpPrerequisite).where(
                (KpPrerequisite.kp_id.in_(going)) | (KpPrerequisite.prerequisite_id.in_(going))
            )
        )
        db.execute(delete(KnowledgePoint).where(KnowledgePoint.id.in_(going)))
    if stranded:
        log.warning(
            "%s 的数据文件里已经没有这些知识点，库里还留着：家长改过的 %d 个，还有记录用到的 %d 个",
            data.subject,
            len(edited),
            len(used - edited),
        )
    db.commit()
    return {"retired": len(going), "stranded": len(stranded)}


def refresh(db: Session, data: KbData) -> dict:
    """把一份数据文件载入数据库，载完让库和它对齐：已有的行更新，没有的新建，家长改过的不动，
    文件里删掉的退场。"""
    report = sync(db, data)
    report.update(retire(db, data))
    return report


def sync_all(db: Session, datas: list[KbData] | None = None) -> dict:
    """把几份数据文件都载入，数字合在一起，另按学科分开记。"""
    total = {
        "created": 0,
        "updated": 0,
        "kept": 0,
        "prerequisites": 0,
        "retired": 0,
        "stranded": 0,
        "subjects": {},
    }
    for data in datas if datas is not None else read_all():
        report = refresh(db, data)
        total["subjects"][data.subject] = report
        for key in ("created", "updated", "kept", "prerequisites", "retired", "stranded"):
            total[key] += report[key]
    return total


def mark_edited(
    db: Session, kp: KnowledgePoint | None = None, required: KpGradeRequirement | None = None
) -> None:
    """家长改过哪行就记哪行：记下时间，以后载入数据文件时不再覆盖它。没改的不记，
    这样数据文件里后来改对了的名字还能跟着更新。"""
    now = utcnow()
    if kp is not None:
        kp.edited_at = now
    if required is not None:
        required.edited_at = now
