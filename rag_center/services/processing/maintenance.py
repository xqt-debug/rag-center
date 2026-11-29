"""回收过期认证记录和已删除文件占用的资源。"""

import logging
import time
from pathlib import Path

from sqlalchemy import delete, select, update

from ...repositories.db import Database
from ...repositories.models import (
    Chunk,
    Document,
    DocumentVersion,
    Job,
    LoginSession,
    RateBucket,
    Upload,
    uid,
)

logger = logging.getLogger(__name__)
AUTH_CLEANUP_BATCH_SIZE = 1000


class Maintenance:
    def __init__(self, database: Database):
        self.db = database

    def cleanup_expired_auth(self) -> None:
        cutoff = time.time()
        deleted = {}
        with self.db.sessions() as session:
            for model, primary_key in ((LoginSession, LoginSession.digest), (RateBucket, RateBucket.key)):
                # 每轮只处理最早到期的一批。PostgreSQL 会跳过其他 Worker 已锁定的行。
                expired_ids = (
                    select(primary_key)
                    .where(model.expires_at <= cutoff)
                    .order_by(model.expires_at)
                    .limit(AUTH_CLEANUP_BATCH_SIZE)
                    .with_for_update(skip_locked=True)
                )
                result = session.execute(
                    delete(model)
                    .where(model.expires_at <= cutoff, primary_key.in_(expired_ids))
                    .execution_options(synchronize_session=False)
                )
                deleted[model.__tablename__] = result.rowcount
            session.commit()
        if any(deleted.values()):
            logger.info("Expired authentication records removed: %s", deleted)

    def cleanup(self) -> None:
        with self.db.sessions() as session:
            for upload in session.scalars(
                select(Upload).where(Upload.expires_at < time.time(), Upload.consumed.is_(False))
            ):
                Path(upload.path).unlink(missing_ok=True)
                session.delete(upload)
            deleted_ids = select(Document.id).where(Document.deleted_at.is_not(None))
            for version in session.scalars(
                select(DocumentVersion).where(DocumentVersion.document_id.in_(deleted_ids))
            ):
                if version.path:
                    Path(version.path).unlink(missing_ok=True)
                    version.path, version.text, version.size = "", "", 0
                    version.provided_text = None
            session.execute(delete(Chunk).where(Chunk.document_id.in_(deleted_ids)))
            session.execute(
                update(Job)
                .where(Job.document_id.in_(deleted_ids), Job.status.in_(["queued", "processing"]))
                .values(status="cancelled", claim=uid(), lease_until=0)
            )
            session.commit()
