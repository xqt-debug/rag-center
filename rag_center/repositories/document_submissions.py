"""在调用方事务中写入文档、版本和索引任务。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, DocumentVersion, Job


def add_document(session: Session, document: Document) -> None:
    session.add(document)
    session.flush()


def enqueue_version(session: Session, document: Document, version: DocumentVersion) -> Job:
    session.add(version)
    session.flush()
    # 当前版本指针由发布事务推进。
    document.latest_version = version.id
    job = Job(document_id=document.id, version_id=version.id)
    session.add(job)
    session.flush()
    return job


def requeue_version(session: Session, version: DocumentVersion, embedding_profile: str) -> Job:
    job = session.scalar(select(Job).where(Job.version_id == version.id))
    version.embedding_profile = embedding_profile
    version.status, version.error = "queued", ""
    job.status, job.error, job.lease_until, job.claim = "queued", "", 0, ""
    return job
