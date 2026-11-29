"""TXT 和 Markdown 共用的 UTF-8 读取和校验。"""

from pathlib import Path

from ....errors import require
from .types import MAX_TEXT_CHARACTERS, ParsedDocument, TextBlock


def read_utf8_text(path: str) -> ParsedDocument:
    text = Path(path).read_bytes().decode("utf-8-sig")
    require(text.strip(), "empty_document", "文件没有可检索文本")
    require(len(text) <= MAX_TEXT_CHARACTERS, "text_limit", "提取文本超过处理上限")
    return ParsedDocument([TextBlock(text)], page_count=0)
