# 作者: Niles Yang，商用必究
from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.llm.types import ContentPart

# 再大对识别帮助有限，只会增加传输量和耗时。
MAX_SIDE = 1600
JPEG_QUALITY = 88


def text_part(text: str) -> ContentPart:
    return {"type": "text", "text": text}


def image_part(data: bytes, media_type: str = "image/jpeg") -> ContentPart:
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}}


def load_image_part(
    path: Path, *, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY
) -> ContentPart:
    """读一张图，转成 JPEG 并限制边长后放进消息。"""
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
    return image_part(buffer.getvalue())


def load_page(path: Path) -> Image.Image:
    """读一页存下来的图，边长限制到送模型时的大小。裁题时要用和送模型时同一尺寸的图，位置才对得上。"""
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        return image.copy()


def grid_image_part(path: Path) -> ContentPart:
    """把一页图加上方格和刻度再送：每格是页宽、页高的十分之一，边上标 0 到 1000。

    模型估题目框的位置，没有刻度时差得多；画了刻度，上下沿大多能落在 1 厘米以内。
    """
    image = load_page(path)
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for step in range(1, 10):
        x, y = width * step // 10, height * step // 10
        draw.line([(x, 0), (x, height)], fill=(90, 140, 230), width=1)
        draw.line([(0, y), (width, y)], fill=(90, 140, 230), width=1)
    for step in range(11):
        label = str(step * 100)
        draw.text((width * step // 10 + 2, 2), label, fill=(200, 40, 40))
        draw.text((2, height * step // 10 + 2), label, fill=(200, 40, 40))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return image_part(buffer.getvalue())


def probe_image_png(digits: str = "47") -> bytes:
    """生成一张写着两个数字的图，用来探测模型能不能读图。"""
    image = Image.new("RGB", (240, 110), "white")
    draw = ImageDraw.Draw(image)
    draw.text((44, 14), digits, fill="black", font=ImageFont.load_default(size=72))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
