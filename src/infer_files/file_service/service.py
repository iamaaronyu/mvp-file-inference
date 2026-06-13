"""Upload / metadata business logic, independent of the web framework."""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import (
    FileNotFoundError_,
    FileTooLargeError,
    UnsupportedMediaTypeError,
)
from ..models import FileStatus, InferFile, utcnow
from ..repository import FileRepository
from ..storage import EFSStorage


def new_file_id() -> str:
    return "file-" + uuid.uuid4().hex


class FileService:
    def __init__(self, session: Session, storage: EFSStorage, settings: Settings):
        self.repo = FileRepository(session)
        self.storage = storage
        self.settings = settings

    def upload(
        self,
        *,
        tenant_id: str,
        filename: str,
        mime_type: str,
        chunks: Iterable[bytes],
    ) -> InferFile:
        if mime_type not in self.settings.allowed_mime_set:
            raise UnsupportedMediaTypeError(
                f"mime type '{mime_type}' is not allowed"
            )

        file_id = new_file_id()
        try:
            stored = self.storage.save_stream(
                tenant_id,
                file_id,
                filename,
                mime_type,
                chunks,
                max_bytes=self.settings.max_upload_bytes,
            )
        except ValueError:
            self.storage.delete_file(tenant_id, file_id)
            raise FileTooLargeError(
                f"upload exceeds max of {self.settings.max_upload_bytes} bytes"
            )

        created = utcnow()
        expires = created + timedelta(seconds=self.settings.file_ttl_seconds)
        record = InferFile(
            file_id=file_id,
            tenant_id=tenant_id,
            filename=filename,
            mime_type=mime_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
            efs_path=stored.efs_path,
            status=FileStatus.ACTIVE.value,
            created_at=created,
            expires_at=expires,
        )
        self.repo.create(record)

        self.storage.write_meta(
            tenant_id,
            file_id,
            {
                "file_id": file_id,
                "tenant_id": tenant_id,
                "filename": filename,
                "mime_type": mime_type,
                "size_bytes": stored.size_bytes,
                "sha256": stored.sha256,
                "created_at": created,
                "expires_at": expires,
            },
        )
        return record

    def get(self, *, tenant_id: str, file_id: str) -> InferFile:
        record = self.repo.get(file_id)
        # Treat cross-tenant access as not-found to avoid leaking existence.
        if record is None or record.tenant_id != tenant_id:
            raise FileNotFoundError_(f"file '{file_id}' not found")
        return record

    def list(self, *, tenant_id: str) -> list[InferFile]:
        return self.repo.list_for_tenant(tenant_id)

    def delete(self, *, tenant_id: str, file_id: str) -> None:
        record = self.get(tenant_id=tenant_id, file_id=file_id)
        self.storage.delete_file(tenant_id, file_id)
        self.repo.delete(record)
