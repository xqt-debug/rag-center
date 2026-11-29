"""各格式处理器与 Worker 共用的数据结构。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

MAX_TEXT_CHARACTERS = 2_000_000


class WordLocation(TypedDict):
    kind: Literal["word"]
    headings: list[str]
    paragraph_start: NotRequired[int]
    paragraph_end: NotRequired[int]
    table: NotRequired[int]
    row_start: NotRequired[int]
    row_end: NotRequired[int]


class SlideLocation(TypedDict):
    kind: Literal["slide"]
    slide: int
    title: str


class ExcelLocation(TypedDict):
    kind: Literal["excel"]
    sheet: str
    range: str


@dataclass(frozen=True)
class TextBlock:
    text: str
    page: int | None = None
    source_location: WordLocation | SlideLocation | ExcelLocation | None = None


@dataclass(frozen=True)
class ParsedDocument:
    blocks: list[TextBlock]
    page_count: int

    @property
    def text(self) -> str:
        return "\n\n".join(block.text for block in self.blocks)


@dataclass(frozen=True)
class FormatHandler:
    parse: Callable[[str, str, str | None], ParsedDocument]
    split: Callable[[list[TextBlock]], list[TextBlock]]
