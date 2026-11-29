import pytest

from rag_center.errors import DomainError
from rag_center.services.processing.formats.excel import parse_xlsx
from rag_center.services.processing.formats.image import parse_image
from rag_center.services.processing.formats.markdown import parse_markdown
from rag_center.services.processing.formats.pdf import parse_pdf
from rag_center.services.processing.formats.powerpoint import parse_pptx
from rag_center.services.processing.formats.registry import resolve_format_handler
from rag_center.services.processing.formats.txt import parse_txt
from rag_center.services.processing.formats.word import parse_docx


@pytest.mark.parametrize(
    ("extension", "parser"),
    [
        ("txt", parse_txt),
        ("md", parse_markdown),
        ("pdf", parse_pdf),
        ("docx", parse_docx),
        ("pptx", parse_pptx),
        ("xlsx", parse_xlsx),
        ("png", parse_image),
        ("jpg", parse_image),
        ("jpeg", parse_image),
        ("gif", parse_image),
        ("webp", parse_image),
        ("bmp", parse_image),
    ],
)
def test_resolves_handler_for_each_supported_extension(extension, parser):
    assert resolve_format_handler(f"资料.{extension}").parse is parser
    assert resolve_format_handler(f"资料.{extension.upper()}").parse is parser


def test_unregistered_extension_is_rejected():
    with pytest.raises(DomainError) as error:
        resolve_format_handler("资料.xls")

    assert error.value.code == "unsupported_type"
