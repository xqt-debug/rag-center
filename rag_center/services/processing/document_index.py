"""消费已领取的任务，解析文件并在索引就绪后发布版本。"""

import logging
import time

from ...config import Settings
from ...errors import DomainError, require
from ...repositories import document_indexes, job_claims
from ...repositories.db import Database
from ...repositories.job_claims import JobClaim
from ...repositories.models import Chunk
from ..retrieval import Embedder, tokenize
from .formats.registry import resolve_format_handler
from .formats.types import ParsedDocument, TextBlock

logger = logging.getLogger(__name__)
MAX_EMBEDDING_ATTEMPTS = 3


class DocumentIndexJobHandler:
    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.lease_seconds = settings.job_lease_seconds
        self.embedder = Embedder(settings)

    def _stage(self, claim: JobClaim, stage: str) -> None:
        with self.db.sessions.begin() as session:
            job_claims.set_stage(session, claim, stage, self.lease_seconds)

    def handle(self, claim: JobClaim) -> None:
        try:
            # 解析和向量请求在发布事务之外执行。
            self._stage(claim, "parsing")
            handler = resolve_format_handler(claim.filename)
            parsed = handler.parse(claim.path, claim.filename, claim.provided_text)
            self._stage(claim, "chunking")
            pieces = handler.split(parsed.blocks)
            self._stage(claim, "indexing")
            texts = [piece.text for piece in pieces]
            with self.db.sessions() as session:
                vectors = document_indexes.reusable_vectors(session, claim, texts, self.embedder.profile)
            if not pieces:
                vectors = []
            elif vectors is None:
                vectors = self.embedder.embed(texts)
            self.publish(claim, parsed, pieces, vectors)
        except Exception as error:
            self.record_failure(claim, error)

    def publish(
        self, claim: JobClaim, parsed: ParsedDocument, pieces: list[TextBlock], vectors: list[list[float]]
    ) -> None:
        require(len(pieces) == len(vectors), "embedding_response", "向量服务返回数量异常", 503)
        chunks = [
            Chunk(
                document_id=claim.document_id,
                version_id=claim.version_id,
                ordinal=ordinal,
                page=piece.page,
                source_location=piece.source_location,
                text=piece.text,
                tokens=" ".join(tokenize(piece.text)),
                embedding=vector,
            )
            for ordinal, (piece, vector) in enumerate(zip(pieces, vectors, strict=True))
        ]
        with self.db.sessions.begin() as session:
            document_indexes.publish(
                session, claim, parsed.text, parsed.page_count, chunks, self.embedder.profile
            )

    def record_failure(self, claim: JobClaim, error: Exception) -> None:
        message = error.message if isinstance(error, DomainError) else "文件解析或处理失败，请检查格式后重试"
        # 日志只记录任务 ID 和异常类型，避免泄露正文或凭证。
        logger.warning("Ingestion failed: job=%s kind=%s", claim.job_id, type(error).__name__)
        with self.db.sessions.begin() as session:
            job = job_claims.lock_claimed_job(session, claim)
            if job is None:
                return
            transient = isinstance(error, DomainError) and error.code == "embedding_unavailable"
            retry = transient and job.attempts < MAX_EMBEDDING_ATTEMPTS
            status = "queued" if retry else "failed"
            retry_at = time.time() + 10 * job.attempts if retry else 0
            document_indexes.record_failure(session, job, status, message, retry_at)
