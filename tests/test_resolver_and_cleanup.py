from __future__ import annotations

import io
from datetime import timedelta

import pytest


def _png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (0, 128, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _upload(env, tenant="tenant-a"):
    from infer_files.config import get_settings
    from infer_files.db import session_scope
    from infer_files.file_service.service import FileService
    from infer_files.storage import EFSStorage

    settings = get_settings()
    storage = EFSStorage(settings.efs_root)
    with session_scope() as session:
        svc = FileService(session, storage, settings)
        rec = svc.upload(
            tenant_id=tenant,
            filename="p.png",
            mime_type="image/png",
            chunks=iter([_png_bytes()]),
        )
        return rec.file_id


def test_resolver_ok(env):
    from infer_files.db import session_scope
    from infer_files.inference_api.resolver import FileResolver

    file_id = _upload(env)
    with session_scope() as session:
        resolved = FileResolver(session).resolve(tenant_id="tenant-a", file_id=file_id)
        assert resolved.mime_type == "image/png"


def test_resolver_cross_tenant_denied(env):
    from infer_files.db import session_scope
    from infer_files.errors import FileAccessDeniedError
    from infer_files.inference_api.resolver import FileResolver

    file_id = _upload(env)
    with session_scope() as session:
        with pytest.raises(FileAccessDeniedError):
            FileResolver(session).resolve(tenant_id="tenant-b", file_id=file_id)


def test_resolver_expired(env):
    from infer_files.db import session_scope
    from infer_files.errors import FileExpiredError
    from infer_files.inference_api.resolver import FileResolver
    from infer_files.models import InferFile, utcnow
    from infer_files.repository import FileRepository

    file_id = _upload(env)
    with session_scope() as session:
        rec = FileRepository(session).get(file_id)
        rec.expires_at = utcnow() - timedelta(seconds=1)
    with session_scope() as session:
        with pytest.raises(FileExpiredError):
            FileResolver(session).resolve(tenant_id="tenant-a", file_id=file_id)


def test_cleanup_removes_expired(env):
    from infer_files.cleanup import run_cleanup
    from infer_files.config import get_settings
    from infer_files.db import session_scope
    from infer_files.models import utcnow
    from infer_files.repository import FileRepository
    from infer_files.storage import EFSStorage

    file_id = _upload(env)
    with session_scope() as session:
        rec = FileRepository(session).get(file_id)
        rec.expires_at = utcnow() - timedelta(seconds=1)

    result = run_cleanup()
    assert result.deleted == 1

    settings = get_settings()
    storage = EFSStorage(settings.efs_root)
    assert not storage.file_dir("tenant-a", file_id).exists()
    with session_scope() as session:
        assert FileRepository(session).get(file_id).status == "deleted"
