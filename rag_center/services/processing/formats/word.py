"""按正文顺序提取 Word 段落和表格，再按章节或数据行分块。"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby, takewhile
from typing import TYPE_CHECKING

import docx
from docx.oxml.ns import qn
from docx.table import Table, _Cell

from .chunking import CHUNK_SIZE, collect_chunks, split_text
from .office import collect_office_text, load_office
from .types import ParsedDocument, TextBlock, WordLocation

if TYPE_CHECKING:
    from docx.document import Document as WordDocument
    from docx.text.paragraph import Paragraph


@dataclass(frozen=True)
class _WordBlock(TextBlock):
    header: bool = False


def _opt_outline(element) -> int | None:
    outline = element.xpath("./w:pPr/w:outlineLvl/@w:val")
    if outline and outline[0] in "012345678" and len(outline[0]) == 1:
        return int(outline[0]) + 1
    return None


def _heading_level(paragraph: Paragraph) -> int | None:
    level = _opt_outline(paragraph._p)
    if level is not None:
        return level
    style = paragraph.style
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        level = _opt_outline(style.element)
        if level is not None:
            return level
        heading = re.fullmatch(r"Heading([1-9])", style.style_id, flags=re.IGNORECASE)
        if heading:
            return int(heading[1])
        style = style.base_style
    return None


def _table_blocks(table: Table, number: int, headings: list[str]) -> Iterator[TextBlock]:
    for row_number, row in enumerate(table.rows, 1):
        # 逐个读取物理单元格，合并单元格的内容只提取一次。
        cells = [_Cell(cell, table).text.strip() for cell in row._tr.tc_lst]
        if not any(cells):
            continue
        markers = row._tr.xpath("./w:trPr/w:tblHeader")
        header = bool(markers and markers[0].get(qn("w:val"), "true") not in {"0", "false", "off"})
        location: WordLocation = {
            "kind": "word",
            "headings": headings,
            "table": number,
            "row_start": row_number,
            "row_end": row_number,
        }
        yield _WordBlock(" | ".join(cells), source_location=location, header=header)


def _document_blocks(document: WordDocument) -> Iterator[TextBlock]:
    headings = {}
    paragraph_number = table_number = 0
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            table_number += 1
            yield from _table_blocks(item, table_number, list(headings.values()))
            continue
        paragraph_number += 1
        text = item.text.strip()
        if not text:
            continue
        level = _heading_level(item)
        if level is not None:
            headings = {depth: title for depth, title in headings.items() if depth < level}
            headings[level] = text[:200]
        location: WordLocation = {
            "kind": "word",
            "headings": list(headings.values()),
            "paragraph_start": paragraph_number,
            "paragraph_end": paragraph_number,
        }
        yield _WordBlock(text, source_location=location)


def parse_docx(path: str, _filename: str, _provided_text: str | None) -> ParsedDocument:
    return collect_office_text(_document_blocks(load_office(path, ".docx", docx.Document)))


def _location(block: TextBlock) -> WordLocation:
    location = block.source_location
    assert location is not None and location["kind"] == "word"
    return location


def _group_key(block: TextBlock) -> tuple[tuple[str, ...], int | None]:
    location = _location(block)
    return tuple(location["headings"]), location.get("table")


def _ranged_chunk(blocks: list[TextBlock], prefix: str) -> TextBlock:
    start, end = _location(blocks[0]), _location(blocks[-1])
    location = start.copy()
    if "table" in start:
        location["row_end"] = end["row_end"]
    else:
        location["paragraph_end"] = end["paragraph_end"]
    return TextBlock(prefix + "\n\n".join(block.text for block in blocks), source_location=location)


def _split_group(blocks: Iterator[TextBlock], prefix: str = "") -> Iterator[TextBlock]:
    batch = []
    size = 0
    budget = CHUNK_SIZE - len(prefix)
    for block in blocks:
        length = len(block.text)
        if batch and size + 2 + length > budget:
            yield _ranged_chunk(batch, prefix)
            batch, size = [], 0
        if length > budget:
            for part in split_text(block.text, budget):
                yield TextBlock(prefix + part, source_location=block.source_location)
        else:
            size += length + (2 if batch else 0)
            batch.append(block)
    if batch:
        yield _ranged_chunk(batch, prefix)


def _chunks(blocks: list[TextBlock]) -> Iterator[TextBlock]:
    for (_, table), group in groupby(blocks, key=_group_key):
        if table is None:
            yield from _split_group(group)
            continue
        # 表头只从明确标为重复表头的连续首行获取，避免把普通数据猜成表头。
        rows = list(group)
        headers = list(takewhile(lambda block: isinstance(block, _WordBlock) and block.header, rows))
        yield from _split_group(iter(headers))
        prefix = "\n\n".join(block.text for block in headers)
        prefix = prefix + "\n\n" if prefix and len(prefix) + 2 <= CHUNK_SIZE // 2 else ""
        yield from _split_group(iter(rows[len(headers) :]), prefix)


def split_docx(blocks: list[TextBlock]) -> list[TextBlock]:
    return collect_chunks(_chunks(blocks))
