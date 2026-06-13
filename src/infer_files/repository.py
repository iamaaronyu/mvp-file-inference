"""File metadata repository — CRUD over the ``infer_files`` table."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import FileStatus, InferFile, InferUploadSession, UploadStatus, utcnow


class FileRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, file: InferFile) -> InferFile:
        self.session.add(file)
        self.session.flush()
        return file

    def get(self, file_id: str) -> InferFile | None:
        return self.session.get(InferFile, file_id)

    def list_for_tenant(self, tenant_id: str, limit: int = 100) -> list[InferFile]:
        stmt = (
            select(InferFile)
            .where(InferFile.tenant_id == tenant_id)
            .order_by(InferFile.created_at.desc())
            .limit(limit)
        )
        return list(self.session.scalars(stmt))

    def find_expired(self, now: datetime | None = None, limit: int = 500) -> list[InferFile]:
        now = now or utcnow()
        stmt = (
            select(InferFile)
            .where(
                InferFile.status == FileStatus.ACTIVE.value,
                InferFile.expires_at.is_not(None),
                InferFile.expires_at <= now,
            )
            .limit(limit)
        )
        return list(self.session.scalars(stmt))

    def mark_status(self, file: InferFile, status: FileStatus) -> None:
        file.status = status.value
        self.session.add(file)

    def delete(self, file: InferFile) -> None:
        self.session.delete(file)


class UploadSessionRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, sess: InferUploadSession) -> InferUploadSession:
        self.session.add(sess)
        self.session.flush()
        return sess

    def get(self, upload_id: str) -> InferUploadSession | None:
        return self.session.get(InferUploadSession, upload_id)

    def mark_status(self, sess: InferUploadSession, status: UploadStatus) -> None:
        sess.status = status.value
        self.session.add(sess)

    def find_expired(
        self, now: datetime | None = None, limit: int = 500
    ) -> list[InferUploadSession]:
        now = now or utcnow()
        stmt = (
            select(InferUploadSession)
            .where(
                InferUploadSession.status == UploadStatus.UPLOADING.value,
                InferUploadSession.expires_at.is_not(None),
                InferUploadSession.expires_at <= now,
            )
            .limit(limit)
        )
        return list(self.session.scalars(stmt))
