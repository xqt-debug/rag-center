"""按扩展名选择文件的解析和分块方法。"""

from pathlib import Path

from ....errors import DomainError
from ...files.media import IMAGE_TYPES
from .chunking import chunk_pages
from .excel import parse_xlsx, split_xlsx
from .image import parse_image
from .markdown import parse_markdown
from .pdf import parse_pdf
from .powerpoint import parse_pptx, split_pptx
from .txt import parse_txt
from .types import FormatHandler, ParsedDocument
from .word import parse_docx, split_docx

_IMAGE_HANDLER = FormatHandler(parse_image, chunk_pages)
_FORMAT_HANDLERS = {
    ".txt": FormatHandler(parse_txt, chunk_pages),
    ".md": FormatHandler(parse_markdown, chunk_pages),
    ".pdf": FormatHandler(parse_pdf, chunk_pages),
    ".docx": FormatHandler(parse_docx, split_docx),
    ".pptx": FormatHandler(parse_pptx, split_pptx),
    ".xlsx": FormatHandler(parse_xlsx, split_xlsx),
    **dict.fromkeys(IMAGE_TYPES, _IMAGE_HANDLER),
}


def resolve_format_handler(filename: str) -> FormatHandler:
    extension = Path(filename).suffix.lower()
    try:
        return _FORMAT_HANDLERS[extension]
    except KeyError:
        raise DomainError("unsupported_type", "文件格式不受支持") from None


def parse_document(path: str, filename: str) -> ParsedDocument:
    return resolve_format_handler(filename).parse(path, filename, None)
