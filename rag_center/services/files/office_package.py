"""检查 Office Open XML 容器，任何条目都只在内存中读取。"""

import io
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from lxml import etree

from ...errors import DomainError, require

OFFICE_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
}
_CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
_MAIN_RELATIONSHIPS = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
}
MAX_OFFICE_ENTRIES = 2048
MAX_OFFICE_EXPANDED = 80 * 1024**2
MAX_OFFICE_PART = 20 * 1024**2
_MAX_MANIFEST = 1024**2


def _read_manifest(archive: ZipFile, name: str, root_tag: str):
    require(archive.getinfo(name).file_size <= _MAX_MANIFEST, "office_limit", "Office 文件清单过大")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.fromstring(archive.read(name), parser)
    require(
        root.tag == root_tag and not root.getroottree().docinfo.doctype,
        "invalid_office",
        "Office 文件清单无效",
    )
    return root


def validate_office_package(extension: str, body: bytes, *, check_xml: bool = False) -> None:
    require(
        not body.startswith(bytes.fromhex("D0CF11E0A1B11AE1")),
        "unsupported_office",
        "暂不支持加密或旧版 Office 文件",
    )
    try:
        with ZipFile(io.BytesIO(body)) as archive:
            entries = archive.infolist()
            require(
                len(entries) <= MAX_OFFICE_ENTRIES
                and sum(entry.file_size for entry in entries) <= MAX_OFFICE_EXPANDED
                and all(entry.file_size <= MAX_OFFICE_PART for entry in entries),
                "office_limit",
                "Office 文件解压体积或条目数超过处理上限",
            )
            names = set()
            for entry in entries:
                name = entry.filename.casefold()
                require(
                    name not in names
                    and not name.startswith("/")
                    and "\\" not in name
                    and ".." not in PurePosixPath(name).parts
                    and entry.compress_type in (ZIP_STORED, ZIP_DEFLATED),
                    "invalid_office",
                    "Office 文件包含无效的包条目",
                )
                names.add(name)
                require(
                    not (entry.flag_bits & 1) and PurePosixPath(name).name != "vbaproject.bin",
                    "unsupported_office",
                    "暂不支持加密或含宏的 Office 文件",
                )

            manifest = _read_manifest(archive, "[Content_Types].xml", f"{{{_CONTENT_TYPES}}}Types")
            relations = _read_manifest(archive, "_rels/.rels", f"{{{_RELATIONSHIPS}}}Relationships")
            targets = [
                relation.get("Target", "").removeprefix("/")
                for relation in relations
                if relation.get("Type") in _MAIN_RELATIONSHIPS and relation.get("TargetMode") != "External"
            ]
            declared_types = {
                entry.get("PartName", "").removeprefix("/"): entry.get("ContentType", "")
                for entry in manifest.iterchildren(tag=f"{{{_CONTENT_TYPES}}}Override")
            }
            default_types = {
                entry.get("Extension", "").lower(): entry.get("ContentType", "")
                for entry in manifest.iterchildren(tag=f"{{{_CONTENT_TYPES}}}Default")
            }

            def part_type(name: str) -> str:
                suffix = PurePosixPath(name).suffix.removeprefix(".").lower()
                return declared_types.get(name, default_types.get(suffix, ""))

            require(
                len(targets) == 1
                and targets[0] in archive.namelist()
                and part_type(targets[0]) == OFFICE_TYPES[extension],
                "invalid_office",
                "Office 文件内容与扩展名不匹配，或文件已损坏",
            )

            if check_xml:
                # 在交给 Office 解析库前拒绝文档类型声明。移除空字节以检查 UTF-16/32 标记。
                for entry in entries:
                    if entry.filename.lower().endswith((".xml", ".rels")) or part_type(
                        entry.filename
                    ).endswith(("/xml", "+xml")):
                        require(
                            b"<!DOCTYPE" not in archive.read(entry).replace(b"\0", b""),
                            "invalid_office",
                            "Office 文件包含不支持的 XML 声明",
                        )
    except (
        BadZipFile,
        EOFError,
        KeyError,
        OSError,
        RuntimeError,
        ValueError,
        ZlibError,
        etree.XMLSyntaxError,
    ):
        raise DomainError("invalid_office", "Office 文件已损坏或格式无效") from None
