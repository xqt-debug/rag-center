"""提取幻灯片可读文本，并在同一张幻灯片内分块。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from typing import TYPE_CHECKING

import pptx
from pptx.enum.shapes import MSO_SHAPE_TYPE

from .chunking import CHUNK_SIZE, collect_chunks, split_text
from .office import collect_office_text, load_office
from .types import ParsedDocument, SlideLocation, TextBlock

if TYPE_CHECKING:
    from pptx.presentation import Presentation as SlideDeck


def _slide_text(shapes, title_id: int | None) -> Iterator[str]:
    pending = [iter(shapes)]
    while pending:
        shape = next(pending[-1], None)
        if shape is None:
            pending.pop()
        elif shape.shape_id == title_id:
            continue
        elif shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            pending.append(iter(shape.shapes))
        elif shape.has_text_frame and shape.text.strip():
            yield shape.text.strip()
        elif shape.has_table:
            for row in shape.table.rows:
                cells = [cell.text.strip() if not cell.is_spanned else "" for cell in row.cells]
                if any(cells):
                    yield " | ".join(cells)


def _slide_blocks(deck: SlideDeck) -> Iterator[TextBlock]:
    for number, slide in enumerate(deck.slides, 1):
        title_shape = slide.shapes.title
        title = " ".join(title_shape.text.split()) if title_shape is not None else ""
        location: SlideLocation = {"kind": "slide", "slide": number, "title": title[:200]}
        texts = [title] if title else []
        texts.extend(_slide_text(slide.shapes, title_shape.shape_id if title_shape is not None else None))
        if texts:
            yield TextBlock("\n\n".join(texts), source_location=location)


def parse_pptx(path: str, _filename: str, _provided_text: str | None) -> ParsedDocument:
    return collect_office_text(_slide_blocks(load_office(path, ".pptx", pptx.Presentation)))


def _chunks(blocks: list[TextBlock]) -> Iterator[TextBlock]:
    for block in blocks:
        if len(block.text) <= CHUNK_SIZE:
            yield block
            continue
        location = block.source_location
        assert location is not None and location["kind"] == "slide"
        prefix = location["title"] + "\n\n" if location["title"] else ""
        content = block.text.removeprefix(prefix)
        for text in split_text(content, CHUNK_SIZE - len(prefix)):
            yield replace(block, text=prefix + text)


def split_pptx(blocks: list[TextBlock]) -> list[TextBlock]:
    return collect_chunks(_chunks(blocks))
