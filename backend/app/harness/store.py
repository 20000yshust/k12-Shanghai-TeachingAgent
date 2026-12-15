# 作者: Niles Yang，商用必究
"""读写流程里的数据：决策日志、会话、对话记录、确认事项、流水线。

规矩只有一条：学生私有数据的每次读写都认 student_id。
挂在会话下面的记录（题目、对话、确认事项）一律从会话对象上取 student_id，不给错配的机会。
业务逻辑在 sessions 和 pipelines 里，这里只有读写。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Artifact,
    ArtifactKind,
    Confirmation,
    ConfirmationStatus,
    DecisionRow,
    Mistake,
    Paper,
    PaperItem,
    PipelineRun,
    PipelineStep,
    PracticeSession,
    RunStatus,
    SessionItem,
    SessionStatus,
    SessionTurn,
    Speaker,
    StepStatus,
    TurnKind,
)
from app.harness.invoke import DecisionEntry, to_row
from app.llm.usage import utcnow
from app.uploads import UPLOAD_DIR

__all__ = [
    "ArtifactKind",
    "ConfirmationStatus",
    "DbDecisionLog",
    "RunStatus",
    "SessionStatus",
    "Speaker",
    "StepStatus",
    "TurnKind",
    "add_artifact",
    "add_item",
    "add_turn",
    "artifacts_of_item",
    "create_session",
    "current_item",
    "fail_run",
    "finish_step",
    "get_confirmation",
    "get_item",
    "get_run",
    "get_session",
    "items_of",
    "list_confirmations",
    "list_decisions",
    "list_turns",
    "open_confirmation",
    "pending_confirmation",
    "pending_confirmations",
    "resolve_confirmation",
    "sessions_of",
    "set_run_status",
    "start_run",
    "step_outputs",
]


# ---------- 决策日志 ----------


class DbDecisionLog:
    """把决策日志写进数据库：每次调用模型一行，把关后回填。"""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def record(self, entry: DecisionEntry) -> None:
        row = DecisionRow(**to_row(entry))
        with self._sessions() as db:
            db.add(row)
            db.commit()
        entry.id = row.id

    def update(self, entry: DecisionEntry) -> None:
        with self._sessions() as db:
            row = db.get(DecisionRow, entry.id)
            if row is None:
                return
            row.status = entry.status
            row.final = entry.final
            row.changes = [asdict(change) for change in entry.changes]
            row.error = entry.error
            db.commit()


def decisions_of(db: Session, session_id: int) -> list[DecisionRow]:
    """一次练习里的全部模型调用，按先后。给导出回放样本用。"""
    return list(
        db.scalars(
            select(DecisionRow).where(DecisionRow.session_id == session_id).order_by(DecisionRow.id)
        ).all()
    )


def list_decisions(
    db: Session,
    *,
    student_id: int | None = None,
    role: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[DecisionRow], int]:
    """决策日志，新的在前。返回（这一页，总数）。"""
    conditions = []
    if student_id is not None:
        conditions.append(DecisionRow.student_id == student_id)
    if role:
        conditions.append(DecisionRow.role == role)
    if status:
        conditions.append(DecisionRow.status == status)
    rows = db.scalars(
        select(DecisionRow)
        .where(*conditions)
        .order_by(DecisionRow.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(DecisionRow).where(*conditions)) or 0
    return list(rows), total


# ---------- 会话和会话里的题 ----------


def create_session(
    db: Session,
    *,
    student_id: int,
    mode: str,
    focus_kp_id: str = "",
    title: str = "",
    subject: str = "math",
    kp_ids: list[str] | None = None,
) -> PracticeSession:
    """开一次会话。subject 是这次算哪一科的：出题、批改、教练都照它取学科包。

    kp_ids 是组合题练习围着转的几个知识点；只练一个的用 focus_kp_id。
    """
    session = PracticeSession(
        student_id=student_id,
        mode=mode,
        subject=subject,
        focus_kp_id=focus_kp_id,
        kp_ids=list(kp_ids or []),
        title=title,
        status=SessionStatus.ACTIVE,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def focus_kps(practice: PracticeSession) -> list[str]:
    """这次练习围着哪几个知识点转，出题、换题、备题都按这一组来。

    组合题练习是 kp_ids 里的几个；只练一个的记在 focus_kp_id 里；
    解题辅导、探索、讲评这些不围着某个知识点转的，是空的（题上各自挂了知识点）。
    """
    return list(practice.kp_ids) or ([practice.focus_kp_id] if practice.focus_kp_id else [])


def get_session(
    db: Session, session_id: int, *, student_id: int | None = None
) -> PracticeSession | None:
    """取一次会话。给了 student_id 就只认这个学生的：别人的会话等于不存在。"""
    session = db.get(PracticeSession, session_id)
    if session is None or (student_id is not None and session.student_id != student_id):
        return None
    return session


def sessions_of(db: Session, student_id: int) -> list[PracticeSession]:
    """一个孩子的全部会话，新的在前。"""
    return list(
        db.scalars(
            select(PracticeSession)
            .where(PracticeSession.student_id == student_id)
            .order_by(PracticeSession.id.desc())
        ).all()
    )


def artifacts_of_item(db: Session, item_id: int) -> list[Artifact]:
    return list(
        db.scalars(select(Artifact).where(Artifact.item_id == item_id).order_by(Artifact.id)).all()
    )


def add_item(db: Session, practice: PracticeSession, **fields: object) -> SessionItem:
    """往会话里加一道题，排在最后。学生归属从会话上取。"""
    position = (
        db.scalar(
            select(func.max(SessionItem.position)).where(SessionItem.session_id == practice.id)
        )
        or 0
    ) + 1
    item = SessionItem(
        student_id=practice.student_id, session_id=practice.id, position=position, **fields
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def get_item(db: Session, item_id: int) -> SessionItem | None:
    return db.get(SessionItem, item_id)


def items_of(db: Session, practice: PracticeSession) -> list[SessionItem]:
    return list(
        db.scalars(
            select(SessionItem)
            .where(SessionItem.session_id == practice.id)
            .order_by(SessionItem.position)
        ).all()
    )


def current_item(db: Session, practice: PracticeSession) -> SessionItem | None:
    """会话里最后加的那道题。"""
    return db.scalars(
        select(SessionItem)
        .where(SessionItem.session_id == practice.id)
        .order_by(SessionItem.position.desc())
        .limit(1)
    ).first()


# ---------- 对话记录 ----------


def add_turn(
    db: Session,
    practice: PracticeSession,
    *,
    speaker: Speaker | str,
    kind: TurnKind | str,
    text: str,
    meta: dict | None = None,
) -> SessionTurn:
    """对话记录只增不改。序号是会话内的先后顺序。

    这句话记在会话里最后一道题上：换了一道题以后说的，就是那道题上的话。
    """
    seq = (
        db.scalar(select(func.max(SessionTurn.seq)).where(SessionTurn.session_id == practice.id))
        or 0
    ) + 1
    current = current_item(db, practice)
    turn = SessionTurn(
        student_id=practice.student_id,
        session_id=practice.id,
        seq=seq,
        speaker=speaker,
        kind=kind,
        text=text,
        meta=meta,
        item_id=current.id if current is not None else None,
    )
    db.add(turn)
    db.commit()
    db.refresh(turn)
    return turn


def list_turns(db: Session, practice: PracticeSession) -> list[SessionTurn]:
    return list(
        db.scalars(
            select(SessionTurn)
            .where(SessionTurn.session_id == practice.id)
            .order_by(SessionTurn.seq)
        ).all()
    )


def turns_of_item(db: Session, item_id: int) -> list[SessionTurn]:
    """一道题上的对话：从这道题出来，到下一道题出来之前。"""
    return list(
        db.scalars(
            select(SessionTurn).where(SessionTurn.item_id == item_id).order_by(SessionTurn.seq)
        ).all()
    )


# ---------- 上传的东西 ----------


def add_artifact(
    db: Session,
    *,
    kind: ArtifactKind | str,
    practice: PracticeSession | None = None,
    student_id: int | None = None,
    item_id: int | None = None,
    path: str = "",
    media_type: str = "",
    text: str = "",
    transcription: dict | None = None,
) -> Artifact:
    """记一张照片或一段打字的作答。还没开会话时直接给 student_id。"""
    owner = practice.student_id if practice is not None else student_id
    if owner is None:
        raise ValueError("上传的内容必须属于一个学生")
    artifact = Artifact(
        student_id=owner,
        session_id=practice.id if practice is not None else None,
        item_id=item_id,
        kind=kind,
        path=path,
        media_type=media_type,
        text=text,
        transcription=transcription,
    )
    db.add(artifact)
    db.commit()
    db.refresh(artifact)
    return artifact


# 传上来这么久还没被用上的图片，启动时清掉。
ORPHAN_AFTER = timedelta(hours=24)


def sweep_orphan_uploads(db: Session, data_dir: Path, *, now: datetime | None = None) -> int:
    """传上来却一直没被用上的图片，连文件一起删掉。返回删了几张。应用启动时调用一次。

    没用上：没挂在任何会话或题上，也没有卷子、错题指着它。多半是传了又换了一张，或者走到一半没往下走。
    传上来不到一天的不动：它可能正走在入库的路上。
    """
    keep = set(
        db.scalars(
            select(Artifact.id).where(
                (Artifact.session_id.is_not(None)) | (Artifact.item_id.is_not(None))
            )
        ).all()
    )
    for pages in db.scalars(select(Paper.pages)).all():
        keep.update(int(page) for page in pages or [])
    keep.update(
        db.scalars(
            select(PaperItem.answer_artifact_id).where(PaperItem.answer_artifact_id.is_not(None))
        ).all()
    )
    keep.update(
        db.scalars(
            select(Mistake.photo_artifact_id).where(Mistake.photo_artifact_id.is_not(None))
        ).all()
    )
    moment = (now or utcnow()) - ORPHAN_AFTER
    root = Path(data_dir).resolve()
    folder = root / UPLOAD_DIR
    removed = 0
    for artifact in db.scalars(select(Artifact).where(Artifact.created_at < moment)).all():
        if artifact.id in keep:
            continue
        full = (root / artifact.path).resolve() if artifact.path else None
        db.delete(artifact)
        # 只删 uploads 里自己的那个文件；路径记坏了就不碰磁盘。
        if full is not None and full.is_relative_to(folder):
            full.unlink(missing_ok=True)
        removed += 1
    db.commit()
    return removed


# ---------- 确认事项 ----------


def open_confirmation(
    db: Session,
    *,
    kind: str,
    payload: dict,
    practice: PracticeSession | None = None,
    student_id: int | None = None,
    item_id: int | None = None,
    run_id: int | None = None,
    paper_id: int | None = None,
) -> Confirmation:
    """流程停下来，开一张确认卡。payload 是给人看的内容：图片地址、转写文字。"""
    owner = practice.student_id if practice is not None else student_id
    if owner is None:
        raise ValueError("确认事项必须属于一个学生")
    confirmation = Confirmation(
        student_id=owner,
        session_id=practice.id if practice is not None else None,
        paper_id=paper_id,
        item_id=item_id,
        kind=kind,
        status=ConfirmationStatus.PENDING,
        payload=payload,
        run_id=run_id,
    )
    db.add(confirmation)
    db.commit()
    db.refresh(confirmation)
    return confirmation


def get_confirmation(
    db: Session, confirmation_id: int, *, student_id: int | None = None
) -> Confirmation | None:
    confirmation = db.get(Confirmation, confirmation_id)
    if confirmation is None or (student_id is not None and confirmation.student_id != student_id):
        return None
    return confirmation


def pending_confirmation(db: Session, practice: PracticeSession) -> Confirmation | None:
    return db.scalars(
        select(Confirmation)
        .where(
            Confirmation.session_id == practice.id,
            Confirmation.status == ConfirmationStatus.PENDING,
        )
        .order_by(Confirmation.id.desc())
        .limit(1)
    ).first()


def pending_confirmations(db: Session, practice: PracticeSession) -> list[Confirmation]:
    return list(
        db.scalars(
            select(Confirmation).where(
                Confirmation.session_id == practice.id,
                Confirmation.status == ConfirmationStatus.PENDING,
            )
        ).all()
    )


def resolve_confirmation(
    db: Session, confirmation: Confirmation, *, status: str, resolution: dict | None = None
) -> Confirmation:
    confirmation.status = status
    confirmation.resolution = resolution
    confirmation.resolved_at = utcnow()
    db.commit()
    db.refresh(confirmation)
    return confirmation


def list_confirmations(
    db: Session, *, student_id: int | None = None, status: str | None = None, limit: int = 200
) -> list[Confirmation]:
    conditions = []
    if student_id is not None:
        conditions.append(Confirmation.student_id == student_id)
    if status:
        conditions.append(Confirmation.status == status)
    return list(
        db.scalars(
            select(Confirmation).where(*conditions).order_by(Confirmation.id.desc()).limit(limit)
        ).all()
    )


# ---------- 流水线 ----------


def start_run(
    db: Session,
    *,
    kind: str,
    steps: Sequence[str],
    practice: PracticeSession | None = None,
    student_id: int | None = None,
    context: dict | None = None,
    paper_id: int | None = None,
) -> PipelineRun:
    """开一条流水线：先把每一步登记成"没轮到"，跑一步销一步。"""
    owner = practice.student_id if practice is not None else student_id
    if owner is None:
        raise ValueError("流水线必须属于一个学生")
    run = PipelineRun(
        student_id=owner,
        session_id=practice.id if practice is not None else None,
        paper_id=paper_id,
        kind=kind,
        status=RunStatus.RUNNING,
        context=context or {},
    )
    db.add(run)
    db.flush()
    for seq, name in enumerate(steps, start=1):
        db.add(PipelineStep(run_id=run.id, seq=seq, name=name, status=StepStatus.PENDING))
    db.commit()
    db.refresh(run)
    return run


def get_run(db: Session, run_id: int, *, student_id: int | None = None) -> PipelineRun | None:
    run = db.get(PipelineRun, run_id)
    if run is None or (student_id is not None and run.student_id != student_id):
        return None
    return run


def step_outputs(db: Session, run: PipelineRun) -> dict[str, object]:
    """已经做完的步骤的产出。续跑时从这里接着往下，不重做。"""
    rows = db.scalars(
        select(PipelineStep).where(
            PipelineStep.run_id == run.id, PipelineStep.status == StepStatus.DONE
        )
    ).all()
    return {row.name: row.output for row in rows}


def finish_step(
    db: Session,
    run: PipelineRun,
    name: str,
    output: object | None = None,
    status: StepStatus | str = StepStatus.DONE,
) -> None:
    step = db.scalars(
        select(PipelineStep).where(PipelineStep.run_id == run.id, PipelineStep.name == name)
    ).one()
    step.status = status
    step.output = output  # type: ignore[assignment]
    db.commit()


def set_run_status(db: Session, run: PipelineRun, status: RunStatus | str) -> None:
    run.status = status
    db.commit()


def fail_run(db: Session, run: PipelineRun, error: str) -> None:
    run.status = RunStatus.FAILED
    run.error = error
    db.commit()
