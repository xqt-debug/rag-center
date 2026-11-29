"""向量复用查询与索引发布写入，使用调用方事务。"""

import time

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from ..models import Chunk, Document, DocumentVersion, Job, KnowledgeBase, User
from .job_claims import JobClaim


def reusable_vectors(
    session: Session, claim: JobClaim, texts: list[str], embedding_profile: str
) -> list[list[float]] | None:
    previous = session.scalar(
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            Document.user_id == claim.user_id,
            Document.deleted_at.is_(None),
            DocumentVersion.content_hash == claim.content_hash,
            DocumentVersion.status == "ready",
            DocumentVersion.embedding_profile == embedding_profile,
            DocumentVersion.id != claim.version_id,
        )
        .limit(1)
    )
    if previous is None:
        return None
    saved = list(
        session.scalars(select(Chunk).where(Chunk.version_id == previous.id).order_by(Chunk.ordinal))
    )
    # 解析或分块规则变化后，仅源文件字节相同不足以复用向量。
    # 必须同时检查处理配置和实际文本块，且不能跨用户共享缓存。
    if [chunk.text for chunk in saved] == texts:
        return [list(chunk.embedding) for chunk in saved]
    return None


def publish(
    session: Session,
    claim: JobClaim,
    document_text: str,
    page_count: int,
    chunks: list[Chunk],
    embedding_profile: str,
) -> None:
    # 保持与 Service.run 一致的“用户 → 文件 → 任务”加锁顺序。
    # 改变顺序可能造成接口写入死锁，或让过期修订覆盖发布结果。
    session.scalar(select(User).where(User.id == claim.user_id).with_for_update())
    document = session.scalar(select(Document).where(Document.id == claim.document_id).with_for_update())
    job = session.scalar(select(Job).where(Job.id == claim.job_id).with_for_update())
    version = session.get(DocumentVersion, claim.version_id)
    knowledge_base = session.get(KnowledgeBase, document.kb_id)
    if (
        document.deleted_at
        or knowledge_base.deleted
        or document.latest_version != version.id
        or job.claim != claim.token
    ):
        if job.claim == claim.token:
            job.status = version.status = "cancelled"
        return

    session.execute(delete(Chunk).where(Chunk.version_id == version.id))
    session.add_all(chunks)
    session.flush()
    if session.bind.dialect.name == "postgresql":
        session.execute(
            text(
                "UPDATE chunks SET search_vector = to_tsvector('simple', tokens) WHERE version_id = :version"
            ),
            {"version": version.id},
        )
    version.text, version.page_count, version.chunk_count = (
        document_text,
        page_count,
        len(chunks),
    )
    # 没有识别出文字的图片只保存原文件，不伪造向量或索引完成时间。
    version.status, version.error = ("ready" if chunks else "stored"), ""
    # 记录实际生成向量的配置，不能沿用任务排队时的旧模型信息。
    version.embedding_profile = embedding_profile
    version.indexed_at = time.time() if chunks else None
    document.current_version = version.id
    document.revision += 1  # 新版本发布后，编辑方必须重新读取最新修订号。
    job.status, job.error, job.lease_until = version.status, "", 0
    # 两类索引、提取文本和当前版本指针在同一事务中一起生效。


def record_failure(session: Session, job: Job, status: str, message: str, retry_at: float) -> None:
    version = session.get(DocumentVersion, job.version_id)
    job.status = version.status = status
    job.error = version.error = message
    job.lease_until = retry_at
