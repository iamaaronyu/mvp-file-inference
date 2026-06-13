"""File Resolver — MVP item 5.

Resolves a ``file_id`` to a concrete EFS object, enforcing tenant ownership and
expiry/status. Returns a lightweight handle the preprocessors consume.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..errors import FileAccessDeniedError, FileExpiredError, FileNotFoundError_
from ..models import FileStatus, InferFile, ensure_aware, utcnow
from ..repository import FileRepository


@dataclass
class ResolvedFile:
    file_id: str
    tenant_id: str
    filename: str
    mime_type: str
    efs_path: str
    size_bytes: int


class FileResolver:
    def __init__(self, session: Session):
        self.repo = FileRepository(session)

    def resolve(self, *, tenant_id: str, file_id: str) -> ResolvedFile:
        record: InferFile | None = self.repo.get(file_id)
        if record is None:
            raise FileNotFoundError_(f"file '{file_id}' not found")
        if record.tenant_id != tenant_id:
            raise FileAccessDeniedError(
                f"file '{file_id}' does not belong to tenant"
            )
        if record.status != FileStatus.ACTIVE.value:
            raise FileExpiredError(f"file '{file_id}' is {record.status}")
        expires_at = ensure_aware(record.expires_at)
        if expires_at is not None and expires_at <= utcnow():
            raise FileExpiredError(f"file '{file_id}' has expired")

        return ResolvedFile(
            file_id=record.file_id,
            tenant_id=record.tenant_id,
            filename=record.filename,
            mime_type=record.mime_type,
            efs_path=record.efs_path,
            size_bytes=record.size_bytes,
        )
