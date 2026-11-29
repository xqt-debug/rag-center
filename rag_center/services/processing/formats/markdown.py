"""Markdown 文件解析。"""

from .text import read_utf8_text
from .types import ParsedDocument


def parse_markdown(path: str, _filename: str, _provided_text: str | None) -> ParsedDocument:
    return read_utf8_text(path)
