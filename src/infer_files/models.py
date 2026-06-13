"""Persistence model + API schemas for inference files.

Mirrors the ``infer_files`` table from the design's development view.
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, DateTime, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(dt: datetime | None) -> datetime | None:
    """Treat naive datetimes (e.g. read back from SQLite) as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class FileStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    DELETED = "deleted"


class UploadStatus(str, enum.Enum):
    UPLOADING = "uploading"
    COMPLETED = "completed"
    ABORTED = "aborted"


class Base(DeclarativeBase):
    pass


class InferUploadSession(Base):
    """A resumable, chunked upload in progress (for files larger than the
    gateway's single-request body limit)."""

    __tablename__ = "infer_upload_sessions"

    upload_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    filename: Mapped[str] = mapped_column(String(512))
    mime_type: Mapped[str] = mapped_column(String(128))
    total_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default=UploadStatus.UPLOADING.value)
    file_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )


class InferFile(Base):
    __tablename__ = "infer_files"

    file_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    filename: Mapped[str] = mapped_column(String(512))
    mime_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(128))
    efs_path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default=FileStatus.ACTIVE.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    def to_response(self) -> "FileMetadata":
        return FileMetadata(
            file_id=self.file_id,
            tenant_id=self.tenant_id,
            filename=self.filename,
            mime_type=self.mime_type,
            size_bytes=self.size_bytes,
            sha256=self.sha256,
            status=self.status,
            created_at=self.created_at,
            expires_at=self.expires_at,
        )


# ---- API schemas ----


class FileMetadata(BaseModel):
    """Public file metadata (efs_path intentionally omitted from responses)."""

    file_id: str
    tenant_id: str
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    status: str
    created_at: datetime
    expires_at: datetime | None = None


class CreateUploadRequest(BaseModel):
    filename: str
    mime_type: str
    total_size: int | None = None  # declared total; verified at completion
    sha256: str | None = None      # optional integrity check at completion


class UploadSessionStatus(BaseModel):
    upload_id: str
    tenant_id: str
    filename: str
    mime_type: str
    total_size: int | None = None
    status: str
    file_id: str | None = None
    received_parts: list[int] = Field(default_factory=list)
    received_bytes: int = 0
    max_part_bytes: int = 0
    created_at: datetime
    expires_at: datetime | None = None


class ChatContentText(BaseModel):
    type: str = "text"
    text: str


class ChatContentFile(BaseModel):
    """Reference to a previously uploaded file by id."""

    type: str = "file_id"
    file_id: str


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(system|user|assistant)$")
    # Either a plain string, or a list of content parts (text / file_id).
    content: str | list[ChatContentText | ChatContentFile]


class ChatCompletionRequest(BaseModel):
    model: str | None = None
    messages: list[ChatMessage] = Field(default_factory=list)
    # Convenience shortcut: prompt + file_id at the top level (per the MVP doc).
    prompt: str | None = None
    file_id: str | None = None
    file_ids: list[str] | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    stream: bool = False
