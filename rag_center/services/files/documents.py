"""文档查询、删除和索引状态查询。"""

from __future__ import annotations

import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...errors import require
from ...repositories.models import ApiKey, Document, DocumentVersion, Job
from .. import schemas
from ..authentication import Principal
from ..resources import Operations
from ..serializers import document_json, index_details
from .media import is_image


class DocumentOperations(Operations):
    """现有文档和索引状态的操作。"""

    def list_documents(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.DocList
    ) -> dict:
        query = select(Document).where(
            Document.kb_id == args.knowledge_base_id, Document.deleted_at.is_(None)
        )
        if args.name:
            query = query.where(Document.name.contains(args.name, autoescape=True))
        if args.status:
            query = query.join(DocumentVersion, Document.latest_version == DocumentVersion.id).where(
                DocumentVersion.status == args.status
            )
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        docs = session.scalars(
            query.order_by(Document.created_at.desc()).offset(args.offset).limit(args.limit)
        )
        return {"items": [document_json(session, doc, self.embedder.profile) for doc in docs], "total": total}

    def get_document(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.DocRef
    ) -> dict:
        return document_json(
            session, self.access.document(session, principal, key, args.document_id), self.embedder.profile
        )

    def read_document(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.DocRead
    ) -> dict:
        doc = self.access.document(session, principal, key, args.document_id)
        require(doc.current_version, "not_ready", "文件尚无可用的文本版本", 409)
        version = session.get(DocumentVersion, doc.current_version)
        end = min(args.offset + args.limit, len(version.text))
        return {
            "document_id": doc.id,
            "version_id": version.id,
            "name": doc.name,
            "text": version.text[args.offset : end],
            "offset": args.offset,
            "next_offset": end if end < len(version.text) else None,
            "total_characters": len(version.text),
            "source": "provided"
            if version.provided_text is not None
            else "ocr"
            if is_image(version.filename)
            else "text",
        }

    def delete_document(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.DocDelete
    ) -> dict:
        doc = self.access.document(session, principal, key, args.document_id)
        require(doc.revision == args.expected_revision, "revision_conflict", "文件已被修改，请重新读取", 409)
        doc.deleted_at = time.time()
        doc.revision += 1
        return {"id": doc.id, "deleted": True, "cleanup": "pending"}

    def get_ingestion_job(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.JobRef
    ) -> dict:
        job = session.get(Job, args.job_id)
        version = session.get(DocumentVersion, job.version_id)
        return {
            "id": job.id,
            "document_id": job.document_id,
            "version_id": job.version_id,
            "status": version.status,
            "attempts": job.attempts,
            "error": job.error,
            **index_details(version, self.embedder.profile),
        }
