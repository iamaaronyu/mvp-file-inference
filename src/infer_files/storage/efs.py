"""EFS-backed object storage.

EFS is a POSIX network filesystem, so it is addressed as a local mount. Layout
(per the physical view in the design doc)::

    {efs_root}/{tenant_id}/{file_id}/
        raw.{ext}
        meta.json
        preprocess/

All writes are atomic (write temp + ``os.replace``) so a crashed upload never
leaves a half-written ``raw`` file that the resolver could later read.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

_CHUNK = 1024 * 1024  # 1 MiB streaming chunk


@dataclass
class StoredObject:
    efs_path: str  # absolute path to the raw file
    size_bytes: int
    sha256: str


def _ext_for(filename: str, mime_type: str) -> str:
    ext = Path(filename).suffix
    if ext:
        return ext
    guessed = mimetypes.guess_extension(mime_type or "")
    return guessed or ".bin"


class EFSStorage:
    def __init__(self, root: str):
        self.root = Path(root)

    # ---- path helpers ----

    def file_dir(self, tenant_id: str, file_id: str) -> Path:
        return self.root / tenant_id / file_id

    def preprocess_dir(self, tenant_id: str, file_id: str) -> Path:
        return self.file_dir(tenant_id, file_id) / "preprocess"

    def upload_dir(self, tenant_id: str, upload_id: str) -> Path:
        return self.root / tenant_id / "_uploads" / upload_id

    def parts_dir(self, tenant_id: str, upload_id: str) -> Path:
        return self.upload_dir(tenant_id, upload_id) / "parts"

    # ---- write ----

    def save_stream(
        self,
        tenant_id: str,
        file_id: str,
        filename: str,
        mime_type: str,
        chunks: Iterable[bytes],
        *,
        max_bytes: int | None = None,
    ) -> StoredObject:
        """Stream ``chunks`` to disk, computing size + sha256 on the way.

        Raises ``ValueError`` if ``max_bytes`` is exceeded (caller maps it to 413).
        """
        target_dir = self.file_dir(tenant_id, file_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        raw_path = target_dir / f"raw{_ext_for(filename, mime_type)}"
        tmp_path = target_dir / f".raw.{os.getpid()}.tmp"

        hasher = hashlib.sha256()
        total = 0
        try:
            with open(tmp_path, "wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise ValueError("max_bytes exceeded")
                    hasher.update(chunk)
                    fh.write(chunk)
            os.replace(tmp_path, raw_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        return StoredObject(
            efs_path=str(raw_path), size_bytes=total, sha256=hasher.hexdigest()
        )

    def write_meta(self, tenant_id: str, file_id: str, meta: dict) -> str:
        target_dir = self.file_dir(tenant_id, file_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        meta_path = target_dir / "meta.json"
        tmp = target_dir / ".meta.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False, default=str, indent=2))
        os.replace(tmp, meta_path)
        return str(meta_path)

    # ---- read ----

    def open_raw(self, efs_path: str):
        return open(efs_path, "rb")

    def read_bytes(self, efs_path: str) -> bytes:
        with open(efs_path, "rb") as fh:
            return fh.read()

    def iter_raw(self, efs_path: str, chunk: int = _CHUNK) -> Iterator[bytes]:
        with open(efs_path, "rb") as fh:
            while data := fh.read(chunk):
                yield data

    # ---- chunked upload ----

    def save_part(
        self,
        tenant_id: str,
        upload_id: str,
        part_number: int,
        chunks: Iterable[bytes],
        *,
        max_bytes: int | None = None,
    ) -> int:
        """Atomically store one part. Overwriting a part (retry) is idempotent.

        Returns the number of bytes written. Raises ``ValueError`` if the part
        exceeds ``max_bytes``.
        """
        parts = self.parts_dir(tenant_id, upload_id)
        parts.mkdir(parents=True, exist_ok=True)
        final = parts / f"{part_number:06d}.part"
        tmp = parts / f".{part_number:06d}.{os.getpid()}.tmp"

        total = 0
        try:
            with open(tmp, "wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise ValueError("part exceeds max_part_bytes")
                    fh.write(chunk)
            os.replace(tmp, final)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return total

    def list_parts(self, tenant_id: str, upload_id: str) -> list[tuple[int, Path]]:
        """Received parts as ``(part_number, path)`` sorted by part number."""
        parts = self.parts_dir(tenant_id, upload_id)
        if not parts.exists():
            return []
        found: list[tuple[int, Path]] = []
        for p in parts.glob("*.part"):
            try:
                found.append((int(p.stem), p))
            except ValueError:
                continue
        found.sort(key=lambda t: t[0])
        return found

    def assemble_upload(
        self,
        tenant_id: str,
        upload_id: str,
        file_id: str,
        filename: str,
        mime_type: str,
    ) -> StoredObject:
        """Concatenate received parts (in order) into the final raw file,
        computing size + sha256 on the way."""
        target_dir = self.file_dir(tenant_id, file_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        raw_path = target_dir / f"raw{_ext_for(filename, mime_type)}"
        tmp_path = target_dir / f".raw.{os.getpid()}.tmp"

        hasher = hashlib.sha256()
        total = 0
        try:
            with open(tmp_path, "wb") as out:
                for _, part_path in self.list_parts(tenant_id, upload_id):
                    with open(part_path, "rb") as pf:
                        while data := pf.read(_CHUNK):
                            total += len(data)
                            hasher.update(data)
                            out.write(data)
            os.replace(tmp_path, raw_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        return StoredObject(
            efs_path=str(raw_path), size_bytes=total, sha256=hasher.hexdigest()
        )

    def delete_upload(self, tenant_id: str, upload_id: str) -> None:
        shutil.rmtree(self.upload_dir(tenant_id, upload_id), ignore_errors=True)

    # ---- delete ----

    def delete_file(self, tenant_id: str, file_id: str) -> None:
        shutil.rmtree(self.file_dir(tenant_id, file_id), ignore_errors=True)
