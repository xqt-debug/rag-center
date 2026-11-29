"""轮询索引任务、维护领取租约并调用任务处理器。"""

import logging
import threading
import time

from sqlalchemy.exc import SQLAlchemyError

from .config import Settings, get_settings
from .repositories import job_claims
from .repositories.db import Database
from .repositories.job_claims import JobClaim
from .services.processing.document_index import DocumentIndexJobHandler
from .services.processing.maintenance import Maintenance

logger = logging.getLogger(__name__)
CLEANUP_INTERVAL_SECONDS = 60


class Worker:
    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.lease_seconds = settings.job_lease_seconds
        self.handler = DocumentIndexJobHandler(database, settings)

    def claim_next(self) -> JobClaim | None:
        with self.db.sessions.begin() as session:
            return job_claims.claim_next(session, self.lease_seconds)

    def _heartbeat(self, claim: JobClaim, stop: threading.Event) -> None:
        while not stop.wait(max(1, self.lease_seconds / 3)):
            try:
                with self.db.sessions.begin() as session:
                    job_claims.renew(session, claim, self.lease_seconds)
            except SQLAlchemyError:
                # 发布会再次检查领取令牌，防止旧进程覆盖新进程的结果。
                logger.warning("Could not renew ingestion lease: job=%s", claim.job_id)

    def tick(self) -> bool:
        """最多处理一个任务；取消已失效任务也视为处理过任务，返回 True。"""
        claim = self.claim_next()
        if claim is None:
            return False
        if claim.cancelled:
            return True
        stop = threading.Event()
        heartbeat = threading.Thread(target=self._heartbeat, args=(claim, stop), daemon=True)
        heartbeat.start()
        try:
            self.handler.handle(claim)
        finally:
            stop.set()
            heartbeat.join(timeout=2)
        return True


def run_worker(worker: Worker, maintenance: Maintenance, stop: threading.Event) -> None:
    """协调工作进程的任务轮询与例行维护。"""
    last_auth_cleanup = last_cleanup = 0.0
    while not stop.is_set():
        try:
            if time.time() - last_auth_cleanup > CLEANUP_INTERVAL_SECONDS:
                # 认证记录回收与文件清理独立计时和提交，文件失败也不影响已清理的记录。
                last_auth_cleanup = time.time()
                try:
                    maintenance.cleanup_expired_auth()
                except SQLAlchemyError as error:
                    logger.warning(
                        "Authentication cleanup temporarily unavailable: kind=%s", type(error).__name__
                    )
            if time.time() - last_cleanup > CLEANUP_INTERVAL_SECONDS:
                maintenance.cleanup()
                last_cleanup = time.time()
            if not worker.tick():
                stop.wait(1)
        except (SQLAlchemyError, OSError) as error:
            # 临时数据库或文件系统故障不应导致队列永久停止处理。
            logger.warning("Worker temporarily unavailable: kind=%s", type(error).__name__)
            stop.wait(3)


def main() -> None:
    settings = get_settings()
    settings.validate_deployment()
    db = Database(settings.database_url)
    worker = Worker(db, settings)
    stop = threading.Event()
    print("RAG Center worker started; Ctrl+C to stop", flush=True)
    try:
        run_worker(worker, Maintenance(db), stop)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
