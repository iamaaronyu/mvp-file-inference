"""Chunked / resumable upload — supports files larger than the gateway's
single-request body limit (the >10MB Proxy cap this MVP works around).

Flow::

    initiate()                  -> upload_id (+ recommended part size)
    upload_part(n, chunk)       -> store part n on EFS (idempotent, any order)
    status()                    -> which parts landed (for resume)
    complete()                  -> reassemble on EFS, verify, -> file_id

This is the server side of the protocol. ``infer_files.client.FileClient`` wraps
it so application code never sees parts or upload_ids — it just calls ``upload``.

Parts are stored as individual files on EFS, so "which parts arrived" is
derived by listing the directory — no extra parts table, and resume works even
across process restarts.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import (
    BadRequestError,
    FileNotFoundError_,
    FileTooLargeError,
    UnsupportedMediaTypeError,
    UploadStateError,
)
from ..models import (
    FileStatus,
    InferFile,
    InferUploadSession,
    UploadSessionStatus,
    UploadStatus,
    ensure_aware,
    utcnow,
)
from ..repository import FileRepository, UploadSessionRepository
from ..storage import EFSStorage


def new_upload_id() -> str:
    return "upload-" + uuid.uuid4().hex


def new_file_id() -> str:
    return "file-" + uuid.uuid4().hex


class UploadSessionService:
    def __init__(self, session: Session, storage: EFSStorage, settings: Settings):
        self.repo = UploadSessionRepository(session)
        self.files = FileRepository(session)
        self.storage = storage
        self.settings = settings

    # ---- helpers ----

    def _owned_session(self, tenant_id: str, upload_id: str) -> InferUploadSession:
        sess = self.repo.get(upload_id)
        if sess is None or sess.tenant_id != tenant_id:
            raise FileNotFoundError_(f"upload '{upload_id}' not found")
        return sess

    def to_status(self, sess: InferUploadSession) -> UploadSessionStatus:
        parts = self.storage.list_parts(sess.tenant_id, sess.upload_id)
        received_bytes = sum(p.stat().st_size for _, p in parts)
        return UploadSessionStatus(
            upload_id=sess.upload_id,
            tenant_id=sess.tenant_id,
            filename=sess.filename,
            mime_type=sess.mime_type,
            total_size=sess.total_size,
            status=sess.status,
            file_id=sess.file_id,
            received_parts=[n for n, _ in parts],
            received_bytes=received_bytes,
            max_part_bytes=self.settings.max_part_bytes,
            created_at=sess.created_at,
            expires_at=sess.expires_at,
        )

    # ---- operations ----

    def initiate(
        self,
        *,
        tenant_id: str,
        filename: str,
        mime_type: str,
        total_size: int | None,
        sha256: str | None,
    ) -> InferUploadSession:
        if mime_type not in self.settings.allowed_mime_set:
            raise UnsupportedMediaTypeError(f"mime type '{mime_type}' is not allowed")
        if total_size is not None:
            if total_size <= 0:
                raise BadRequestError("total_size must be positive")
            if total_size > self.settings.max_upload_bytes:
                raise FileTooLargeError(
                    f"declared size exceeds max of {self.settings.max_upload_bytes} bytes"
                )

        upload_id = new_upload_id()
        created = utcnow()
        sess = InferUploadSession(
            upload_id=upload_id,
            tenant_id=tenant_id,
            filename=filename,
            mime_type=mime_type,
            total_size=total_size,
            sha256=sha256,
            status=UploadStatus.UPLOADING.value,
            created_at=created,
            expires_at=created + timedelta(seconds=self.settings.file_ttl_seconds),
        )
        return self.repo.create(sess)

    def upload_part(
        self,
        *,
        tenant_id: str,
        upload_id: str,
        part_number: int,
        chunks: Iterable[bytes],
    ) -> int:
        if part_number < 1:
            raise BadRequestError("part_number must be >= 1")
        sess = self._owned_session(tenant_id, upload_id)
        if sess.status != UploadStatus.UPLOADING.value:
            raise UploadStateError(f"upload is {sess.status}, cannot accept parts")
        expires = ensure_aware(sess.expires_at)
        if expires is not None and expires <= utcnow():
            raise UploadStateError("upload session has expired")

        try:
            return self.storage.save_part(
                tenant_id,
                upload_id,
                part_number,
                chunks,
                max_bytes=self.settings.max_part_bytes,
            )
        except ValueError:
            raise FileTooLargeError(
                f"part exceeds max of {self.settings.max_part_bytes} bytes"
            )

    def status(self, *, tenant_id: str, upload_id: str) -> UploadSessionStatus:
        return self.to_status(self._owned_session(tenant_id, upload_id))

    def complete(self, *, tenant_id: str, upload_id: str) -> InferFile:
        sess = self._owned_session(tenant_id, upload_id)

        # Idempotent: completing an already-completed session returns its file.
        if sess.status == UploadStatus.COMPLETED.value and sess.file_id:
            existing = self.files.get(sess.file_id)
            if existing is not None:
                return existing
        if sess.status == UploadStatus.ABORTED.value:
            raise UploadStateError("upload session was aborted")

        parts = self.storage.list_parts(tenant_id, upload_id)
        if not parts:
            raise UploadStateError("no parts uploaded")

        file_id = new_file_id()
        stored = self.storage.assemble_upload(
            tenant_id, upload_id, file_id, sess.filename, sess.mime_type
        )

        # Verify against the declared size / checksum before publishing.
        if stored.size_bytes > self.settings.max_upload_bytes:
            self.storage.delete_file(tenant_id, file_id)
            raise FileTooLargeError(
                f"assembled file exceeds max of {self.settings.max_upload_bytes} bytes"
            )
        if sess.total_size is not None and stored.size_bytes != sess.total_size:
            self.storage.delete_file(tenant_id, file_id)
            raise UploadStateError(
                f"size mismatch: assembled {stored.size_bytes} != declared {sess.total_size}"
            )
        if sess.sha256 and sess.sha256.lower() != stored.sha256.lower():
            self.storage.delete_file(tenant_id, file_id)
            raise UploadStateError("sha256 mismatch on assembled file")

        created = utcnow()
        expires = created + timedelta(seconds=self.settings.file_ttl_seconds)
        record = InferFile(
            file_id=file_id,
            tenant_id=tenant_id,
            filename=sess.filename,
            mime_type=sess.mime_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
            efs_path=stored.efs_path,
            status=FileStatus.ACTIVE.value,
            created_at=created,
            expires_at=expires,
        )
        self.files.create(record)
        self.storage.write_meta(
            tenant_id,
            file_id,
            {
                "file_id": file_id,
                "tenant_id": tenant_id,
                "filename": sess.filename,
                "mime_type": sess.mime_type,
                "size_bytes": stored.size_bytes,
                "sha256": stored.sha256,
                "created_at": created,
                "expires_at": expires,
                "upload_id": upload_id,
            },
        )

        sess.file_id = file_id
        self.repo.mark_status(sess, UploadStatus.COMPLETED)
        # Parts are no longer needed once assembled.
        self.storage.delete_upload(tenant_id, upload_id)
        return record

    def abort(self, *, tenant_id: str, upload_id: str) -> None:
        sess = self._owned_session(tenant_id, upload_id)
        self.storage.delete_upload(tenant_id, upload_id)
        self.repo.mark_status(sess, UploadStatus.ABORTED)
