from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient


def _client():
    from infer_files.file_service.app import create_app

    return TestClient(create_app())


H = {"X-Tenant-Id": "tenant-a"}


def _initiate(client, total, sha=None, mime="application/pdf"):
    body = {"filename": "big.pdf", "mime_type": mime, "total_size": total}
    if sha:
        body["sha256"] = sha
    r = client.post("/v1/files/uploads", json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def test_chunked_upload_happy_path(env):
    client = _client()
    # 3 parts, each under the 1 MiB test cap (env sets MAX_UPLOAD_BYTES=1MiB,
    # but parts use MAX_PART_BYTES default 8MiB; keep payload small).
    payload = b"%PDF-1.4 " + b"A" * 1000 + b"B" * 1000 + b"C" * 500
    parts = [payload[:1009], payload[1009:2009], payload[2009:]]
    sha = hashlib.sha256(payload).hexdigest()

    sess = _initiate(client, total=len(payload), sha=sha)
    uid = sess["upload_id"]
    assert sess["status"] == "uploading"
    assert sess["max_part_bytes"] > 0

    for i, part in enumerate(parts, start=1):
        r = client.put(f"/v1/files/uploads/{uid}/parts/{i}", content=part, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["size"] == len(part)

    status = client.get(f"/v1/files/uploads/{uid}", headers=H).json()
    assert status["received_parts"] == [1, 2, 3]
    assert status["received_bytes"] == len(payload)

    done = client.post(f"/v1/files/uploads/{uid}/complete", headers=H)
    assert done.status_code == 201, done.text
    meta = done.json()
    assert meta["size_bytes"] == len(payload)
    assert meta["sha256"] == sha
    assert meta["status"] == "active"

    # File is real and downloadable via the normal file API.
    content = client.get(f"/v1/files/{meta['file_id']}/content", headers=H)
    assert content.content == payload


def test_resume_after_missing_part(env):
    client = _client()
    payload = b"%PDF-1.4 " + b"X" * 3000
    parts = [payload[:1500], payload[1500:]]
    sess = _initiate(client, total=len(payload))
    uid = sess["upload_id"]

    # Only part 1 lands (simulate a dropped connection on part 2).
    client.put(f"/v1/files/uploads/{uid}/parts/1", content=parts[0], headers=H)
    status = client.get(f"/v1/files/uploads/{uid}", headers=H).json()
    assert status["received_parts"] == [1]

    # Completing now would mismatch the declared size -> 409.
    bad = client.post(f"/v1/files/uploads/{uid}/complete", headers=H)
    assert bad.status_code == 409

    # Client resumes by sending the missing part, then completes.
    client.put(f"/v1/files/uploads/{uid}/parts/2", content=parts[1], headers=H)
    done = client.post(f"/v1/files/uploads/{uid}/complete", headers=H)
    assert done.status_code == 201
    assert done.json()["size_bytes"] == len(payload)


def test_part_over_cap_rejected(env, monkeypatch):
    # Shrink the per-part cap so we can trip it with a small payload.
    monkeypatch.setenv("INFER_MAX_PART_BYTES", "1024")
    from infer_files import config

    config.get_settings.cache_clear()

    client = _client()
    sess = _initiate(client, total=None)
    uid = sess["upload_id"]
    r = client.put(
        f"/v1/files/uploads/{uid}/parts/1", content=b"Z" * 2048, headers=H
    )
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "file_too_large"


def test_initiate_over_total_max_rejected(env):
    client = _client()
    # env MAX_UPLOAD_BYTES is 1 MiB.
    r = client.post(
        "/v1/files/uploads",
        json={"filename": "huge.pdf", "mime_type": "application/pdf", "total_size": 5_000_000},
        headers=H,
    )
    assert r.status_code == 413


def test_sha256_mismatch_rejected(env):
    client = _client()
    payload = b"%PDF-1.4 hello"
    sess = _initiate(client, total=len(payload), sha="deadbeef" * 8)
    uid = sess["upload_id"]
    client.put(f"/v1/files/uploads/{uid}/parts/1", content=payload, headers=H)
    r = client.post(f"/v1/files/uploads/{uid}/complete", headers=H)
    assert r.status_code == 409


def test_cross_tenant_upload_hidden(env):
    client = _client()
    sess = _initiate(client, total=10)
    uid = sess["upload_id"]
    r = client.get(f"/v1/files/uploads/{uid}", headers={"X-Tenant-Id": "tenant-b"})
    assert r.status_code == 404


def test_complete_is_idempotent(env):
    client = _client()
    payload = b"%PDF-1.4 abc"
    sess = _initiate(client, total=len(payload))
    uid = sess["upload_id"]
    client.put(f"/v1/files/uploads/{uid}/parts/1", content=payload, headers=H)
    first = client.post(f"/v1/files/uploads/{uid}/complete", headers=H).json()
    second = client.post(f"/v1/files/uploads/{uid}/complete", headers=H).json()
    assert first["file_id"] == second["file_id"]
