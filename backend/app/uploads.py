# 作者: Niles Yang，商用必究
"""学生上传的照片：校验、转正、压缩后存成文件。PDF 拆成一页一张图。"""

from __future__ import annotations

import io
from pathlib import Path
from uuid import uuid4

import pypdfium2 as pdfium
from PIL import Image, ImageOps

from app.llm.images import JPEG_QUALITY, MAX_SIDE

UPLOAD_DIR = "uploads"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
# PDF 每一页按长边多少像素渲染。比送模型时的上限大一些，缩下去还清楚。
PDF_LONG_SIDE = 2000
# 页面很小的 PDF 最多放大这么多倍，免得一张小卡片渲染成上万像素。
PDF_MAX_SCALE = 3.0


class UploadError(Exception):
    """这个文件不能当照片用。话是给学生看的。"""


def is_pdf(data: bytes) -> bool:
    """是不是 PDF。文件头前面允许有一点杂字节，所以看开头一小段。"""
    return b"%PDF-" in data[:1024]


def _store(image: Image.Image, data_dir: Path) -> tuple[str, str]:
    """把一张图缩到模型能读的大小，存成 JPEG。返回（相对数据目录的路径, 文件类型）。"""
    image = image.convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    relative = Path(UPLOAD_DIR) / f"{uuid4().hex}.jpg"
    full = Path(data_dir) / relative
    full.parent.mkdir(parents=True, exist_ok=True)
    image.save(full, format="JPEG", quality=JPEG_QUALITY)
    return str(relative), "image/jpeg"


def save(data: bytes, data_dir: Path) -> tuple[str, str]:
    """把上传的图存成 JPEG：按拍摄方向转正，边长限制到模型能读的大小。

    返回（相对数据目录的路径, 文件类型）。
    """
    if not data:
        raise UploadError("没有收到文件")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError("这张照片太大了，换一张小一点的")
    try:
        with Image.open(io.BytesIO(data)) as source:
            # 手机拍的照片方向记在文件里，不转正的话模型看到的是躺着的。
            image = ImageOps.exif_transpose(source).convert("RGB")
    except Exception as error:
        raise UploadError("这个文件不是图片，或者已经损坏") from error
    return _store(image, data_dir)


def save_pages(data: bytes, data_dir: Path, *, max_pages: int) -> list[tuple[str, str]]:
    """把上传的文件拆成几页存起来：图片就是一页，PDF 每页一页。

    按页序返回每一页的（路径, 类型）。页数超了或者文件打不开，一个都不存。
    """
    if not data:
        raise UploadError("没有收到文件")
    if not is_pdf(data):
        return [save(data, data_dir)]
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError("这个 PDF 太大了，换小一点的")
    return [_store(image, data_dir) for image in _pdf_pages(data, max_pages=max_pages)]


def _pdf_pages(data: bytes, *, max_pages: int) -> list[Image.Image]:
    """PDF 的每一页渲染成一张图。"""
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        raise UploadError("这个 PDF 打不开：可能损坏了，或者设了密码") from error
    with document:
        count = len(document)
        if count == 0:
            raise UploadError("这个 PDF 里一页都没有")
        if count > max_pages:
            raise UploadError(f"这个 PDF 有 {count} 页，一次最多传 {max_pages} 页。先拆开再传")
        images = []
        for index in range(count):
            page = document[index]
            width, height = page.get_size()
            scale = min(PDF_MAX_SCALE, PDF_LONG_SIDE / max(width, height, 1))
            try:
                images.append(page.render(scale=scale).to_pil())
            except pdfium.PdfiumError as error:
                raise UploadError(f"这个 PDF 的第 {index + 1} 页显示不出来") from error
        return images
