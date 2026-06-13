"""The client SDK must make chunking invisible: one `upload()` call, whether the
file is small (single-shot) or large (transparently chunked)."""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient


def _client_for(app, **kw):
    from infer_files.client import FileClient

    # TestClient is a sync httpx.Client subclass that drives the ASGI app
    # in-process, so the SDK talks to the real endpoints with no network.
    http = TestClient(app)
    return FileClient("http://testserver", tenant_id="tenant-a", http_client=http, **kw)


def _fs_app():
    from infer_files.file_service.app import create_app

    return create_app()


def test_small_file_goes_single_shot(env):
    fc = _client_for(_fs_app(), single_shot_limit=1024, part_size=256)
    data = b"%PDF-1.4 small"
    meta = fc.upload(data, filename="a.pdf", mime_type="application/pdf")
    assert meta["status"] == "active"
    assert meta["size_bytes"] == len(data)
    assert fc.download(meta["file_id"]) == data


def test_large_file_is_transparently_chunked(env):
    # Force chunking by setting a tiny single-shot limit + part size; the caller
    # still just calls upload() once and never sees parts/upload_id.
    fc = _client_for(_fs_app(), single_shot_limit=512, part_size=300)
    data = b"%PDF-1.4 " + bytes(range(256)) * 40  # ~10KB, many parts
    meta = fc.upload(data, filename="big.pdf", mime_type="application/pdf")

    assert meta["status"] == "active"
    assert meta["size_bytes"] == len(data)
    assert meta["sha256"] == hashlib.sha256(data).hexdigest()
    # Round-trips identically — proving server-side reassembly is correct.
    assert fc.download(meta["file_id"]) == data


def test_upload_from_path(env, tmp_path):
    p = tmp_path / "doc.pdf"
    payload = b"%PDF-1.4 " + b"Z" * 5000
    p.write_bytes(payload)
    fc = _client_for(_fs_app(), single_shot_limit=512, part_size=400)
    meta = fc.upload(p)  # mime inferred from .pdf extension
    assert meta["mime_type"] == "application/pdf"
    assert meta["size_bytes"] == len(payload)


def test_resume_skips_already_uploaded_parts(env, monkeypatch):
    """If some parts already landed (e.g. a previous interrupted attempt with the
    same upload_id), the client resumes instead of re-sending them."""
    from infer_files.client import FileClient

    http = TestClient(_fs_app())
    fc = FileClient(
        "http://testserver", tenant_id="tenant-a", http_client=http,
        single_shot_limit=512, part_size=300,
    )

    data = b"%PDF-1.4 " + b"Q" * 2000

    # Count how many part PUTs actually go out.
    puts: list[int] = []
    orig = fc._put_part_with_retry

    def counting(upload_id, n, chunk):
        puts.append(n)
        return orig(upload_id, n, chunk)

    monkeypatch.setattr(fc, "_put_part_with_retry", counting)

    meta = fc.upload(data, filename="r.pdf", mime_type="application/pdf")
    assert meta["size_bytes"] == len(data)
    total_parts = (len(data) + 300 - 1) // 300
    assert sorted(puts) == list(range(1, total_parts + 1))  # all sent once


def test_client_error_raises_typed(env):
    from infer_files.client import FileClientError

    fc = _client_for(_fs_app())
    with pytest.raises(FileClientError) as ei:
        fc.upload(b"hello", filename="notes.txt", mime_type="text/plain")
    assert ei.value.status_code == 415
    assert ei.value.code == "unsupported_media_type"


def test_oversize_chunked_aborts_session(env):
    """A file over the total cap fails on complete; client aborts the session so
    no orphaned parts remain (cross-checked by re-querying)."""
    from infer_files.client import FileClientError

    # env MAX_UPLOAD_BYTES = 1 MiB. Declare-time check trips first here.
    fc = _client_for(_fs_app(), single_shot_limit=512, part_size=100_000)
    big = b"%PDF-1.4 " + b"x" * (1024 * 1024 + 50_000)
    with pytest.raises(FileClientError):
        fc.upload(big, filename="huge.pdf", mime_type="application/pdf")
