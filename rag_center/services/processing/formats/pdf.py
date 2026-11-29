"""PDF 文本提取与页码保留。"""

import io
from pathlib import Path

from pypdf import PdfReader

from ....errors import require
from .types import MAX_TEXT_CHARACTERS, ParsedDocument, TextBlock

MAX_PDF_PAGES = 500


def parse_pdf(path: str, _filename: str, _provided_text: str | None) -> ParsedDocument:
    """保留 PDF 的物理页码，即使空白页未提取出文本也不重新编号。"""
    reader = PdfReader(io.BytesIO(Path(path).read_bytes()))
    require(not reader.is_encrypted, "encrypted_pdf", "暂不支持加密 PDF，请解密后上传")
    require(len(reader.pages) <= MAX_PDF_PAGES, "page_limit", "PDF 超过 500 页处理上限")
    pages, length = [], 0
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        length += len(text)
        require(length <= MAX_TEXT_CHARACTERS, "text_limit", "提取文本超过处理上限")
        if text.strip():
            pages.append(TextBlock(text, page=number))
    require(pages, "ocr_required", "PDF 没有可提取文本，扫描件需要先进行 OCR")
    return ParsedDocument(pages, page_count=len(reader.pages))
