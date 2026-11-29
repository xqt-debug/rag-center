"""保留原始引用位置的通用文本分块。"""

from collections.abc import Iterator
from dataclasses import replace

from ....errors import require
from .types import TextBlock

CHUNK_SIZE = 800
CHUNK_OVERLAP = 120
CHUNK_PROFILE = "split800-120-v1"
MAX_CHUNKS = 5000


def split_text(text: str, size: int = CHUNK_SIZE) -> Iterator[str]:
    for start in range(0, len(text), size - CHUNK_OVERLAP):
        value = text[start : start + size].strip()
        if value:
            yield value
        if start + size >= len(text):
            break


def collect_chunks(chunks: Iterator[TextBlock]) -> list[TextBlock]:
    result = []
    for chunk in chunks:
        require(len(result) < MAX_CHUNKS, "chunk_limit", "文本块数量超过处理上限")
        result.append(chunk)
    return result


def chunk_pages(blocks: list[TextBlock]) -> list[TextBlock]:
    """对每个文本单元单独分块，保留原有页码或图片帧号。"""
    return collect_chunks(replace(block, text=text) for block in blocks for text in split_text(block.text))
