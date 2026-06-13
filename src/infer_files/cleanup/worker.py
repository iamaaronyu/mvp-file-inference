"""File cleanup task — MVP item 10.

Finds files past their ``expires_at``, deletes the EFS directory, and marks the
metadata row ``deleted``. Idempotent and safe to run on a schedule (cron) or as
a one-shot script.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from ..config import get_settings
from ..db import session_scope
from ..models import FileStatus, UploadStatus
from ..repository import FileRepository, UploadSessionRepository
from ..storage import EFSStorage

logger = logging.getLogger("infer_files.cleanup")


@dataclass
class CleanupResult:
    scanned: int
    deleted: int
    errors: int
    uploads_aborted: int = 0


def run_cleanup(
    *, now: datetime | None = None, batch_limit: int = 500
) -> CleanupResult:
    settings = get_settings()
    storage = EFSStorage(settings.efs_root)
    deleted = errors = uploads_aborted = 0

    with session_scope() as session:
        repo = FileRepository(session)
        expired = repo.find_expired(now=now, limit=batch_limit)
        for record in expired:
            try:
                storage.delete_file(record.tenant_id, record.file_id)
                repo.mark_status(record, FileStatus.DELETED)
                deleted += 1
            except Exception:  # pragma: no cover - defensive
                logger.exception("failed to clean up file %s", record.file_id)
                errors += 1
        scanned = len(expired)

        # Reap abandoned chunked-upload sessions and their orphaned parts.
        upload_repo = UploadSessionRepository(session)
        for sess in upload_repo.find_expired(now=now, limit=batch_limit):
            try:
                storage.delete_upload(sess.tenant_id, sess.upload_id)
                upload_repo.mark_status(sess, UploadStatus.ABORTED)
                uploads_aborted += 1
            except Exception:  # pragma: no cover - defensive
                logger.exception("failed to clean up upload %s", sess.upload_id)
                errors += 1

    logger.info(
        "cleanup: scanned=%d deleted=%d uploads_aborted=%d errors=%d",
        scanned,
        deleted,
        uploads_aborted,
        errors,
    )
    return CleanupResult(
        scanned=scanned,
        deleted=deleted,
        errors=errors,
        uploads_aborted=uploads_aborted,
    )


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    result = run_cleanup()
    print(result)
