"""只读提取普通 Excel 表格，按行分块并保留实际单元格位置。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, time
from functools import partial
from itertools import chain, groupby, islice
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from openpyxl.cell.read_only import ReadOnlyCell
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.workbook import Workbook

from ....errors import DomainError, require
from .chunking import CHUNK_SIZE, collect_chunks, split_text
from .office import collect_office_text, load_office
from .types import ExcelLocation, ParsedDocument, TextBlock

MAX_EXCEL_SHEETS = 32
MAX_EXCEL_ROWS_PER_SHEET = 10_000
MAX_EXCEL_COLUMNS = 128
MAX_EXCEL_SCANNED_CELLS = 250_000
_HEADER_SAMPLE_ROWS = 4
_MAX_LABEL_LENGTH = 64


@dataclass(frozen=True)
class _Field:
    column: int
    label: str
    value: str

    @property
    def text(self) -> str:
        return f"{self.label}：{self.value}"


@dataclass(frozen=True)
class _ExcelRow(TextBlock):
    number: int = 0
    fields: tuple[_Field, ...] = ()


_VisibleRow = tuple[str, int, tuple[ReadOnlyCell, ...]]


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (date, time)):
        return value.isoformat()
    return str(value).strip()


def _populated_rows(workbook: Workbook) -> Iterator[_VisibleRow]:
    sheets = workbook.worksheets
    require(len(sheets) <= MAX_EXCEL_SHEETS, "excel_limit", "Excel 的工作表数量超过处理上限")
    scanned_cells = 0
    for sheet in sheets:
        if sheet.sheet_state != "visible":
            continue
        # 只读模式依赖文件声明的范围。重新按实际行读取，避免过小的范围把数据悄悄截断。
        sheet.reset_dimensions()
        for number, row in enumerate(sheet.iter_rows(), 1):
            require(number <= MAX_EXCEL_ROWS_PER_SHEET, "excel_limit", "Excel 的行号超过处理上限")
            require(len(row) <= MAX_EXCEL_COLUMNS, "excel_limit", "Excel 的列数超过处理上限")
            scanned_cells += max(1, len(row))
            require(scanned_cells <= MAX_EXCEL_SCANNED_CELLS, "excel_limit", "Excel 的扫描量超过处理上限")
            cells = tuple(cell for cell in row if _cell_text(cell.value))
            if cells:
                yield sheet.title, number, cells


def _headings(first: tuple[ReadOnlyCell, ...], following: list[_VisibleRow]) -> dict[int, str]:
    # 首行全是标签，且有表头样式或后续列出现类型变化时，才把它用于命名字段。
    # 首行也会单独进入索引，避免把文本型首条记录丢掉。
    if any(not isinstance(cell.value, str) or cell.data_type == "e" for cell in first):
        return {}
    labels = {cell.column: " ".join(cell.value.split()) for cell in first}
    styled = all(cell.font is not None and cell.font.bold for cell in first)
    mixed = any(
        cell.column in labels and not isinstance(cell.value, str)
        for _, _, cells in following
        for cell in cells
    )
    if not (styled or mixed):
        return {}
    counts = Counter(label.casefold() for label in labels.values())
    return {
        column: label
        for column, label in labels.items()
        if len(label) <= _MAX_LABEL_LENGTH and counts[label.casefold()] == 1
    }


def _location(sheet: str, number: int, first: int, last: int) -> ExcelLocation:
    start = f"{get_column_letter(first)}{number}"
    end = f"{get_column_letter(last)}{number}"
    return {"kind": "excel", "sheet": sheet, "range": start if first == last else f"{start}:{end}"}


def _prefix(sheet: str, number: int) -> str:
    return f"{sheet[:80]} · 第 {number} 行\n"


def _row_block(
    sheet: str, number: int, cells: tuple[ReadOnlyCell, ...], headings: dict[int, str]
) -> _ExcelRow:
    fields = []
    for cell in cells:
        column = get_column_letter(cell.column)
        label = f"{column}（{headings[cell.column]}）" if cell.column in headings else column
        fields.append(_Field(cell.column, label, _cell_text(cell.value)))
    return _ExcelRow(
        _prefix(sheet, number) + " | ".join(field.text for field in fields),
        source_location=_location(sheet, number, fields[0].column, fields[-1].column),
        number=number,
        fields=tuple(fields),
    )


def _blocks(workbook: Workbook) -> Iterator[TextBlock]:
    for sheet, rows in groupby(_populated_rows(workbook), key=lambda row: row[0]):
        _, number, first = next(rows)
        following = list(islice(rows, _HEADER_SAMPLE_ROWS))
        headings = _headings(first, following)
        yield _row_block(sheet, number, first, {})
        for _, number, cells in chain(following, rows):
            yield _row_block(sheet, number, cells, headings)


def parse_xlsx(path: str, _filename: str, _provided_text: str | None) -> ParsedDocument:
    opener = partial(load_workbook, read_only=True, data_only=True, keep_links=False)
    try:
        workbook = load_office(path, ".xlsx", opener)
        try:
            return collect_office_text(_blocks(workbook))
        finally:
            workbook.close()
    except (InvalidFileException, ParseError, IndexError, KeyError, ValueError):
        raise DomainError("invalid_office", "Excel 文件内部结构无效") from None


def _long_row_chunks(row: _ExcelRow, sheet: str) -> Iterator[TextBlock]:
    prefix = _prefix(sheet, row.number)
    budget = CHUNK_SIZE - len(prefix)
    group = []
    length = 0
    for field in row.fields:
        field_length = len(field.text)
        if group and length + 3 + field_length > budget:
            yield TextBlock(
                prefix + " | ".join(item.text for item in group),
                source_location=_location(sheet, row.number, group[0].column, group[-1].column),
            )
            group, length = [], 0
        if field_length > budget:
            label = f"{field.label}："
            location = _location(sheet, row.number, field.column, field.column)
            for text in split_text(field.value, budget - len(label)):
                yield TextBlock(prefix + label + text, source_location=location)
        else:
            length += field_length + (3 if group else 0)
            group.append(field)
    if group:
        yield TextBlock(
            prefix + " | ".join(item.text for item in group),
            source_location=_location(sheet, row.number, group[0].column, group[-1].column),
        )


def _chunks(blocks: list[TextBlock]) -> Iterator[TextBlock]:
    for block in blocks:
        if len(block.text) <= CHUNK_SIZE:
            yield block
        else:
            assert isinstance(block, _ExcelRow) and block.source_location is not None
            assert block.source_location["kind"] == "excel"
            yield from _long_row_chunks(block, block.source_location["sheet"])


def split_xlsx(blocks: list[TextBlock]) -> list[TextBlock]:
    return collect_chunks(_chunks(blocks))
