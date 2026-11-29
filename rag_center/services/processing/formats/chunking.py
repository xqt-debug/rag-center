"""保留原始引用位置的通用文本分块。"""

from ....errors import require
from .types import PageText

CHUNK_SIZE = 800
CHUNK_OVERLAP = 120
CHUNK_PROFILE = "split800-120-v1"
MAX_CHUNKS = 5000


def chunk_pages(pages: list[PageText]) -> list[PageText]:
    """对每个文本单元单独分块，保留原有页码或图片帧号。"""
    pieces = []
    for page, content in pages:
        for start in range(0, len(content), CHUNK_SIZE - CHUNK_OVERLAP):
            value = content[start : start + CHUNK_SIZE].strip()
            if value:
                pieces.append((page, value))
            if start + CHUNK_SIZE >= len(content):
                break
    require(len(pieces) <= MAX_CHUNKS, "chunk_limit", "文本块数量超过处理上限")
    return pieces
