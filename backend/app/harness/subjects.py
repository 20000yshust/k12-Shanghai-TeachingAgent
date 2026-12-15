# 作者: Niles Yang，商用必究
"""这个应用有哪些学科、一个孩子学哪几科。

引擎不分学科：学科只决定用哪个学科包、看哪一份知识库。会话记下自己的学科，
其余的地方（出题、批改、教练、记忆）都照会话的学科取。
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KnowledgePoint, Student
from app.files import files_in
from app.kb import loader
from app.kb import store as kb
from app.packs import SubjectPack, list_subject_packs, load_subject_pack

log = logging.getLogger(__name__)

# 排序用：语数英在前，理化在后，再是生地史政。
DEFAULT_ORDER = (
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


def known() -> list[str]:
    """装了的学科包。"""
    return sorted(
        list_subject_packs(),
        key=lambda subject: (
            DEFAULT_ORDER.index(subject) if subject in DEFAULT_ORDER else 99,
            subject,
        ),
    )


def name(subject: str) -> str:
    try:
        return load_subject_pack(subject).name
    except KeyError:
        return subject


def of_kp(db: Session, kp_id: str) -> str:
    """一个知识点属于哪一科。编号是空的，或者知识库里已经没有它了，就当是数学。"""
    point = kb.get_kp(db, kp_id)
    return point.subject if point is not None else "math"


def pack(subject: str) -> SubjectPack:
    """一个学科的学科包。"""
    return load_subject_pack(subject)


def grades(db: Session) -> dict[str, set[int]]:
    """每个学科的知识库里有哪几个年级的知识点。"""
    found: dict[str, set[int]] = {}
    for subject, grade in db.execute(select(KnowledgePoint.subject, KnowledgePoint.grade)).all():
        found.setdefault(subject, set()).add(grade)
    return found


@functools.cache
def _first_in(path: Path) -> int | None:
    """一个学科目录里数据文件的第一个年级。按目录记下来，不用每次都读文件。"""
    files = files_in(path, "*.yaml")
    if not files:
        return None
    try:
        data = loader.read(files[0])
    except Exception as error:  # 数据文件写得再乱也不能让别的地方跟着出错
        log.warning("%s 的知识库数据文件有问题：%s", path.name, error)
        return None
    return data.grades[0].grade if data.grades else None


def first_grade(subject: str) -> int | None:
    """这一科几年级开课：数据文件里的第一个年级。没有数据文件、读不出来，都是 None。"""
    return _first_in(loader.DATA_DIR / subject)


def started(db: Session, subject: str, grade: int) -> bool:
    """这个学科到这个年级开课了没有。

    知识库里载了这一科，就看它最早的年级；还没载入的看数据文件：
    知识库没载进来，孩子档案里也不该少了这一科。
    """
    levels = grades(db).get(subject, set())
    first = min(levels) if levels else first_grade(subject)
    return first is not None and first <= grade


def of_grade(db: Session, grade: int) -> list[str]:
    """这个年级开了课的学科。物理八年级才有，化学九年级才有。"""
    return [subject for subject in known() if started(db, subject, grade)]


def of_student(db: Session, student: Student) -> list[str]:
    """这个孩子学哪几科：档案里选了的；没选就按年级，开了课的都算。

    选了的里面还没开课的也留着：孩子想提前学是他的事。名单永远不会是空的。
    """
    chosen = [subject for subject in (student.selected_subjects or []) if subject in known()]
    return chosen or of_grade(db, student.grade)


def catalogue(db: Session) -> list[dict]:
    """给界面用的学科清单：装了的每个学科，知识库里有哪几个年级，叫什么。"""
    covered = grades(db)
    return [
        {"id": subject, "name": name(subject), "grades": sorted(covered.get(subject, set()))}
        for subject in known()
    ]


def sync_at_start(db: Session) -> dict[str, dict]:
    """应用启动时把每个学科的数据文件和库对一遍。

    - 知识库里还没有这一科的：照数据文件载入。
    - 载入过、数据文件也没改过：不动，家长校对过的照旧。
    - 数据文件改了（升级应用带来了新的知识库）：这一科重新载入。家长改过的行不动；文件里删掉的知识点
      退场，家长改过、或者库里还有记录用到的留着（见 app.kb.loader.refresh）。

    数据文件读不出来的、编号字母和库里已有的学科撞了的，跳过并记一条日志，不耽误启动。
    """
    present = set(grades(db))
    report: dict[str, dict] = {}
    for subject in known():
        path = loader.subject_file(subject)
        if path is None:
            continue
        try:
            if subject in present and loader.is_current(db, subject, path):
                continue
            data = loader.read(path)
        except Exception as error:  # 数据文件是随应用发的，写得再乱也不能让应用起不来
            log.warning("%s 的知识库数据文件有问题，这一科没有载入：%s", subject, error)
            continue
        taken = db.scalar(
            select(KnowledgePoint.id)
            .where(KnowledgePoint.subject != subject, KnowledgePoint.id.like(f"{data.code}%"))
            .limit(1)
        )
        if taken is not None:
            log.warning("%s 的知识点编号和库里已有的 %s 撞了，这一科先不载入", subject, taken)
            continue
        report[subject] = loader.refresh(db, data)
        loader.remember(db, subject, path)
        log.info("启动时载入了 %s 的知识库：%s", subject, report[subject])
    return report
