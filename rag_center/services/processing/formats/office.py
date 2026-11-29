"""Office 解析器共用的容器校验、正文限制和格式错误。"""

from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path
from typing import TypeVar
from zipfile import BadZipFile

from lxml.etree import XMLSyntaxError

from ....errors import DomainError, require
from ...files.office_package import validate_office_package
from .types import MAX_TEXT_CHARACTERS, ParsedDocument, TextBlock

_OfficeDocument = TypeVar("_OfficeDocument")
_MAX_OFFICE_BLOCKS = 50_000


def load_office(
    path: str, extension: str, open_document: Callable[[BytesIO], _OfficeDocument]
) -> _OfficeDocument:
    body = Path(path).read_bytes()
    validate_office_package(extension, body, check_xml=True)
    try:
        return open_document(BytesIO(body))
    except (BadZipFile, KeyError, ValueError, OSError, XMLSyntaxError):
        raise DomainError("invalid_office", "Office 文件内部结构无效") from None


def collect_office_text(blocks: Iterator[TextBlock]) -> ParsedDocument:
    result = []
    text_length = 0
    for block in blocks:
        text_length += len(block.text) + (2 if result else 0)
        require(text_length <= MAX_TEXT_CHARACTERS, "text_limit", "提取文本超过处理上限")
        require(len(result) < _MAX_OFFICE_BLOCKS, "office_limit", "Office 内容条目数超过处理上限")
        result.append(block)
    require(result, "empty_office", "Office 文件没有可检索的文本")
    return ParsedDocument(result, page_count=0)
