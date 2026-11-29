"""提取图片的配套正文或 OCR 结果。"""

from pathlib import Path

from ...files.media import validate_image
from ...files.ocr import extract_image_text
from .types import ParsedDocument, TextBlock


def parse_image(path: str, filename: str, provided_text: str | None) -> ParsedDocument:
    # 配套正文随版本保存，任务重试或重建索引时仍优先使用同一份正文。
    if provided_text is not None:
        return ParsedDocument([TextBlock(provided_text)], page_count=0)

    body = Path(path).read_bytes()
    validate_image(filename, body)
    return ParsedDocument([TextBlock(text, page=frame) for frame, text in extract_image_text(body)], 0)
