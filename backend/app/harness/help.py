"""解题辅导的选题：孩子带一道难题来，先得把这道题从一页上挑出来。

那一页是 PDF 拆出来的一页，或者一整页的照片，上面通常有好几道题。
录入员先读出这一页有哪几道（题号、题干开头、大概位置），孩子点出要问的那一道，
代码把这道题从页面上裁下来，之后就和拍的一道题一样了。
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.agents.roles import paper_reading_request
from app.db.models import ArtifactKind
from app.harness import crops
from app.harness.fallbacks import paper_reading_fallback
from app.harness.guards import valid_box
from app.harness.invoke import invoke
from app.harness.runtime import Runtime
from app.harness.store import add_artifact
from app.llm.images import grid_image_part, load_page
from app.packs import load_subject_pack
from app.uploads import save as save_upload

# 每道题给界面看的题干开头有多长：够孩子认出是哪一道就行。
HEAD = 60


class HelpError(Exception):
    """这道题挑不出来。话是给孩子看的。"""


async def read_page(
    runtime: Runtime, *, student_id: int, path: Path, subject: str = "math"
) -> dict:
    """录入员读这一页上有哪几道题。只读不存：孩子选了哪一道才开始一次辅导。"""
    outcome = await invoke(
        runtime.provider,
        paper_reading_request(
            load_subject_pack(subject), page_number=1, image=grid_image_part(path)
        ),
        student_id=student_id,
        log=runtime.log,
        fallback=paper_reading_fallback(),
        sleep=runtime.sleep,
    )
    page = outcome.finalise()
    questions = [
        {
            "number": question.number,
            "head": " ".join(question.stem.split())[:HEAD],
            "box": list(question.box),
            "continued": question.continued,
        }
        for question in page.questions
        if valid_box(question.box)
    ]
    return {
        "questions": questions,
        "notes": list(page.unclear),
        "read_failed": outcome.used_fallback,
    }


def crop_question(
    db: Session, *, student_id: int, path: Path, box: list[int], data_dir: Path
) -> int:
    """把挑中的题从这一页上裁下来，存成一张题目照片。

    上下沿照着页面上的行吸附、左右按整栏裁（见 crops）；框落在空白处裁不出来时，按给的框硬裁。
    """
    page = crops.Page(load_page(path))
    piece = page.crop(box)
    if piece is None:
        frame = (
            max(0, min(1000, box[0])) * page.width // 1000,
            max(0, min(1000, box[1])) * page.height // 1000,
            max(0, min(1000, box[2])) * page.width // 1000,
            max(0, min(1000, box[3])) * page.height // 1000,
        )
        if frame[2] - frame[0] >= 8 and frame[3] - frame[1] >= 8:
            piece = page.image.crop(frame)
    if piece is None:
        raise HelpError("这个框太小了，裁不出题目。把框拖大一点，把整道题框进去。")
    relative, media_type = save_upload(crops.jpeg_bytes(piece), data_dir)
    return add_artifact(
        db,
        kind=ArtifactKind.QUESTION_PHOTO,
        student_id=student_id,
        path=relative,
        media_type=media_type,
    ).id
