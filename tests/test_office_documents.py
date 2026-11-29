"""从上传到查询的 Office 格式回归检查。"""

from datetime import date
from io import BytesIO
from xml.etree.ElementTree import fromstring, tostring
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from openpyxl import Workbook
from openpyxl.styles import Font
from pptx import Presentation
from pptx.util import Inches

from rag_center.errors import DomainError
from rag_center.services.files.office_package import validate_office_package
from rag_center.services.processing.formats.excel import parse_xlsx, split_xlsx


def _bytes(document) -> bytes:
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _upload(service, principal, base_id, filename, body, **target):
    ticket = service.run(
        principal,
        "prepare_document_upload",
        {"knowledge_base_id": base_id, "filename": filename, "size": len(body), **target},
    )
    service.receive_upload(ticket["upload_url"].rsplit("/", 1)[1], body)
    return ticket["upload_id"]


def _publish(service, worker, principal, base_id, filename, body):
    upload_id = _upload(service, principal, base_id, filename, body)
    document = service.run(
        principal,
        "create_document",
        {"knowledge_base_id": base_id, "name": filename, "upload_id": upload_id},
    )
    assert worker.tick()
    job = service.run(principal, "get_ingestion_job", {"job_id": document["job_id"]})
    assert job["status"] == "ready", job.get("error")
    return document


def _search(service, principal, query):
    return service.run(principal, "search", {"query": query, "mode": "keyword"})["results"]


def test_docx_preserves_document_order_and_references_table_rows(system):
    service, worker, principal, _, _ = system
    base = service.run(principal, "create_knowledge_base", {"name": "Word 资料"})
    word = Document()
    word.add_heading("费用规则", level=1)
    word.add_heading("差旅标准", level=2)
    word.add_paragraph("BeforeTable")
    table = word.add_table(rows=3, cols=2)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    table.cell(0, 0).text, table.cell(0, 1).text = "Item", "Rule"
    table.cell(1, 0).text = "A" * 770
    table.cell(2, 0).text, table.cell(2, 1).text = "Hotel", "RowBeacon"
    word.add_paragraph("AfterTable")
    body = _bytes(word)
    document = _publish(service, worker, principal, base["id"], "差旅.DOCX", body)

    text = service.run(principal, "read_document", {"document_id": document["id"]})["text"]
    assert text.index("BeforeTable") < text.index("RowBeacon") < text.index("AfterTable")
    hit = _search(service, principal, "RowBeacon")[0]
    assert "Item | Rule" in hit["text"]
    assert hit["page"] is None
    assert hit["source_location"] == {
        "kind": "word",
        "headings": ["费用规则", "差旅标准"],
        "table": 1,
        "row_start": 3,
        "row_end": 3,
    }
    assert "费用规则 › 差旅标准 · 表 1，第 3 行" in hit["citation"]
    excerpt = service.run(
        principal,
        "get_document_excerpt",
        {"document_id": document["id"], "chunk_id": hit["chunk_id"], "context": 0},
    )
    assert excerpt["chunks"][0]["source_location"] == hit["source_location"]

    ticket = service.run(principal, "download_document", {"document_id": document["id"]})
    path, _ = service.resolve_download(ticket["url"].rsplit("/", 1)[1])
    with open(path, "rb") as original:
        assert original.read() == body


def test_pptx_keeps_original_slide_numbers_and_titles_in_long_chunks(system):
    service, worker, principal, _, _ = system
    base = service.run(principal, "create_knowledge_base", {"name": "PPT 资料"})
    deck = Presentation()
    first = deck.slides.add_slide(deck.slide_layouts[5])
    first.shapes.title.text = "结构概览"
    deck.slides.add_slide(deck.slide_layouts[6])
    third = deck.slides.add_slide(deck.slide_layouts[5])
    third.shapes.title.text = "部署策略"
    group = third.shapes.add_group_shape()
    textbox = group.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(2))
    textbox.text = "state " * 260 + "SlideBeacon"
    table = third.shapes.add_table(1, 2, Inches(1), Inches(3), Inches(4), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Environment", "TableBeacon"
    third.notes_slide.notes_text_frame.text = "PrivateSpeakerNotes"
    document = _publish(service, worker, principal, base["id"], "部署.PPTX", _bytes(deck))

    hit = _search(service, principal, "SlideBeacon")[0]
    assert hit["text"].startswith("部署策略\n\n")
    assert hit["source_location"] == {"kind": "slide", "slide": 3, "title": "部署策略"}
    assert hit["citation"] == "部署.PPTX · 第 3 张 · 部署策略"
    assert _search(service, principal, "TableBeacon")[0]["source_location"] == hit["source_location"]
    text = service.run(principal, "read_document", {"document_id": document["id"]})["text"]
    assert "PrivateSpeakerNotes" not in text


def test_office_package_detects_type_mismatch_and_expanded_limit(monkeypatch):
    body = _bytes(Document())
    with pytest.raises(DomainError) as malformed:
        validate_office_package(".docx", b"not a zip archive")
    assert malformed.value.code == "invalid_office"
    with pytest.raises(DomainError) as mismatch:
        validate_office_package(".pptx", body)
    assert mismatch.value.code == "invalid_office"
    monkeypatch.setattr("rag_center.services.files.office_package.MAX_OFFICE_EXPANDED", 128)
    with pytest.raises(DomainError) as too_large:
        validate_office_package(".docx", body)
    assert too_large.value.code == "office_limit"


def test_broken_office_update_preserves_published_index(system):
    service, worker, principal, _, _ = system
    base = service.run(principal, "create_knowledge_base", {"name": "版本资料"})
    word = Document()
    word.add_paragraph("PublishedBeacon")
    body = _bytes(word)
    created = _publish(service, worker, principal, base["id"], "版本.docx", body)
    metadata = service.run(principal, "get_document", {"document_id": created["id"]})

    damaged = BytesIO()
    with ZipFile(BytesIO(body)) as source, ZipFile(damaged, "w", ZIP_DEFLATED) as target:
        for member in source.namelist():
            target.writestr(member, b"<broken" if member == "word/document.xml" else source.read(member))
    upload = _upload(
        service, principal, base["id"], "版本.docx", damaged.getvalue(), document_id=created["id"]
    )
    updated = service.run(
        principal,
        "update_document",
        {"document_id": created["id"], "expected_revision": metadata["revision"], "upload_id": upload},
    )
    assert worker.tick()
    job = service.run(principal, "get_ingestion_job", {"job_id": updated["job_id"]})
    assert job["status"] == "failed"
    assert "Office" in job["error"]
    assert _search(service, principal, "PublishedBeacon")[0]["version_id"] == created["version_id"]


def test_xlsx_indexes_visible_sheets_and_cites_original_cell_ranges(system):
    service, worker, principal, _, _ = system
    base = service.run(principal, "create_knowledge_base", {"name": "Excel 台账"})
    workbook = Workbook()
    devices = workbook.active
    devices.title = "设备'清单"
    devices.append(["编号", "数量", "已退役", "名称", None, "到期日"])
    for cell in devices[1]:
        if cell.value:
            cell.font = Font(bold=True)
    devices.append(["OtherDevice", 12])
    devices.append([])
    devices.append(["00127", 0, False, "DeviceBeacon", None, date(2027, 5, 10)])
    crew = workbook.create_sheet("维护组")
    crew.append(["TeamBeacon"])
    hidden = workbook.create_sheet("隐藏备份")
    hidden.sheet_state = "hidden"
    hidden.append(["HiddenBeacon"])
    document = _publish(service, worker, principal, base["id"], "台账.XLSX", _bytes(workbook))

    hit = _search(service, principal, "DeviceBeacon")[0]
    assert "A（编号）：00127" in hit["text"]
    assert "B（数量）：0" in hit["text"]
    assert "C（已退役）：FALSE" in hit["text"]
    assert "F（到期日）：2027-05-10" in hit["text"]
    assert hit["source_location"] == {"kind": "excel", "sheet": "设备'清单", "range": "A4:F4"}
    assert hit["citation"] == "台账.XLSX · '设备''清单'!A4:F4"
    excerpt = service.run(
        principal,
        "get_document_excerpt",
        {"document_id": document["id"], "chunk_id": hit["chunk_id"], "context": 0},
    )
    assert excerpt["chunks"][0]["source_location"] == hit["source_location"]
    assert _search(service, principal, "TeamBeacon")[0]["source_location"]["sheet"] == "维护组"
    assert not _search(service, principal, "HiddenBeacon")


def test_xlsx_uses_cached_formula_values_and_column_letters_for_unclear_headings(tmp_path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["名称", "数量", "数量"])
    sheet.append(["FormulaBeacon", "=1-1", "=10+5"])
    sheet.append(["NextBeacon", 2, 3])
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    path = tmp_path / "formula.xlsx"
    with ZipFile(BytesIO(_bytes(workbook))) as source, ZipFile(path, "w", ZIP_DEFLATED) as target:
        for member in source.namelist():
            content = source.read(member)
            if member == "xl/worksheets/sheet1.xml":
                xml = fromstring(content)
                xml.find(f".//{namespace}c[@r='B2']/{namespace}v").text = "0"
                # 部分软件声明的表格范围小于实际数据，解析仍应读取后续行。
                xml.find(f"{namespace}dimension").set("ref", "A1:A1")
                content = tostring(xml)
            target.writestr(member, content)

    parsed = parse_xlsx(str(path), path.name, None)
    assert "A（名称）：FormulaBeacon | B：0" in parsed.text
    assert "=10+5" not in parsed.text and "C：15" not in parsed.text
    assert "A（名称）：NextBeacon | B：2 | C：3" in parsed.text


def test_xlsx_splits_oversized_cells_with_exact_citations_and_bounds_sparse_rows(tmp_path, monkeypatch):
    workbook = Workbook()
    sheet = workbook.active
    sheet["B5"] = "LongBeacon " * 100
    sheet["F5"] = "TailBeacon"
    path = tmp_path / "wide.xlsx"
    workbook.save(path)
    chunks = split_xlsx(parse_xlsx(str(path), path.name, None).blocks)
    assert len(chunks) >= 3
    assert all(chunk.source_location["range"] == "B5" for chunk in chunks[:-1])
    assert chunks[-1].source_location["range"] == "F5"
    assert all(len(chunk.text) <= 800 for chunk in chunks)

    monkeypatch.setattr("rag_center.services.processing.formats.excel.MAX_EXCEL_ROWS_PER_SHEET", 4)
    with pytest.raises(DomainError) as raised:
        parse_xlsx(str(path), path.name, None)
    assert raised.value.code == "excel_limit"
