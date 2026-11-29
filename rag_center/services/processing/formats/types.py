"""各格式处理器与 Worker 共用的数据结构。"""

from collections.abc import Callable
from dataclasses import dataclass

MAX_TEXT_CHARACTERS = 2_000_000

PageText = tuple[int | None, str]


@dataclass(frozen=True)
class ParsedDocument:
    pages: list[PageText]
    page_count: int

    @property
    def text(self) -> str:
        return "\n\n".join(content for _, content in self.pages)


@dataclass(frozen=True)
class FormatHandler:
    parse: Callable[[str, str, str | None], ParsedDocument]
    split: Callable[[list[PageText]], list[PageText]]
