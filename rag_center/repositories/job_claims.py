"""领取、续租以及更新索引任务的处理阶段。"""

import time
from dataclasses import dataclass

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..errors import require
from ..models import Document, DocumentVersion, Job, KnowledgeBase, uid


@dataclass(frozen=True)
class JobClaim:
    job_id: str
    version_id: str
    document_id: str
    user_id: str
    token: str
    path: str
    filename: str
    content_hash: str
    cancelled: bool
    provided_text: str | None = None


def claim_next(session: Session, lease_seconds: int) -> JobClaim | None:
    now, token = time.time(), uid()
    job = session.scalar(
        select(Job)
        .where(
            or_(
                (Job.status == "queued") & (Job.lease_until <= now),
                (Job.status == "processing") & (Job.lease_until < now),
            )
        )
        .order_by(Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    # PostgreSQL 会跳过其他工作进程已锁定的行；这里再通过条件更新
    # 防止 SQLite 下的竞争，因为 SQLite 不执行 FOR UPDATE 行锁。
    changed = session.execute(
        update(Job)
        .where(
            Job.id == job.id,
            Job.claim == job.claim,
            Job.lease_until <= now,
        )
        .values(
            status="processing",
            claim=token,
            lease_until=now + lease_seconds,
            attempts=Job.attempts + 1,
        )
    )
    if not changed.rowcount:
        return None
    version = session.get(DocumentVersion, job.version_id)
    document = session.get(Document, job.document_id)
    knowledge_base = session.get(KnowledgeBase, document.kb_id)
    cancelled = bool(document.deleted_at or knowledge_base.deleted or document.latest_version != version.id)
    if cancelled:
        job.status = version.status = "cancelled"
    claim = JobClaim(
        job.id,
        version.id,
        document.id,
        document.user_id,
        token,
        version.path,
        version.filename,
        version.content_hash,
        cancelled,
        version.provided_text,
    )
    return claim


def lock_claimed_job(session: Session, claim: JobClaim) -> Job | None:
    job = session.scalar(select(Job).where(Job.id == claim.job_id).with_for_update())
    return job if job is not None and job.claim == claim.token else None


def set_stage(session: Session, claim: JobClaim, stage: str, lease_seconds: int) -> None:
    job = lock_claimed_job(session, claim)
    require(job is not None, "lease_lost", "任务已由其他进程接管", 409)
    session.get(DocumentVersion, claim.version_id).status = stage
    job.lease_until = time.time() + lease_seconds


def renew(session: Session, claim: JobClaim, lease_seconds: int) -> None:
    session.execute(
        update(Job)
        .where(Job.id == claim.job_id, Job.claim == claim.token, Job.status == "processing")
        .values(lease_until=time.time() + lease_seconds)
    )
