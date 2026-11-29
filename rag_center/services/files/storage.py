"""本地文件校验；存储路径由服务端生成，不能直接使用客户端文件名。"""

from pathlib import Path

from ...config import Settings
from ...errors import DomainError, require
from .media import IMAGE_TYPES, is_image, validate_image
from .office_package import OFFICE_TYPES, validate_office_package


class FileStorage:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.storage_dir.mkdir(parents=True, exist_ok=True)

    def validate_filename(self, name: str) -> str:
        require(
            name.strip() and not any(character in name for character in "\\/\x00\r\n"),
            "invalid_filename",
            "文件名称无效",
        )
        ext = Path(name).suffix.lower()
        require(
            ext in {".txt", ".md", ".pdf", *IMAGE_TYPES, *OFFICE_TYPES},
            "unsupported_type",
            "支持 TXT、Markdown、文本 PDF、DOCX、PPTX、XLSX、PNG、JPEG、GIF、WebP 和 BMP",
        )
        return ext

    def validate_content(self, name: str, body: bytes) -> None:
        ext = self.validate_filename(name)
        require(
            0 < len(body) <= self.settings.max_file_mb * 1024**2, "file_too_large", "文件为空或超过限制", 413
        )
        if is_image(name):
            validate_image(name, body)
        elif ext == ".pdf":
            require(body.lstrip().startswith(b"%PDF-"), "invalid_file", "文件不是有效 PDF")
        elif ext in OFFICE_TYPES:
            validate_office_package(ext, body)
        else:
            try:
                body.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise DomainError("invalid_encoding", "文本文件请使用 UTF-8 编码") from None
            require(b"\x00" not in body, "invalid_file", "文本文件含有二进制内容")
