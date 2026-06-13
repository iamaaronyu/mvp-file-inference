from __future__ import annotations

import io

from fastapi.testclient import TestClient


def _client(env):
    from infer_files.file_service.app import create_app

    return TestClient(create_app())


def _png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


def test_upload_and_get(env):
    client = _client(env)
    png = _png_bytes()
    resp = client.post(
        "/v1/files",
        files={"file": ("photo.png", png, "image/png")},
        headers={"X-Tenant-Id": "tenant-a"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["file_id"].startswith("file-")
    assert body["size_bytes"] == len(png)
    assert body["status"] == "active"
    file_id = body["file_id"]

    got = client.get(f"/v1/files/{file_id}", headers={"X-Tenant-Id": "tenant-a"})
    assert got.status_code == 200
    assert got.json()["file_id"] == file_id

    # File is physically on EFS.
    raw = client.get(f"/v1/files/{file_id}/content", headers={"X-Tenant-Id": "tenant-a"})
    assert raw.status_code == 200
    assert raw.content == png


def test_cross_tenant_is_hidden(env):
    client = _client(env)
    resp = client.post(
        "/v1/files",
        files={"file": ("photo.png", _png_bytes(), "image/png")},
        headers={"X-Tenant-Id": "tenant-a"},
    )
    file_id = resp.json()["file_id"]

    other = client.get(f"/v1/files/{file_id}", headers={"X-Tenant-Id": "tenant-b"})
    assert other.status_code == 404


def test_unsupported_mime_rejected(env):
    client = _client(env)
    resp = client.post(
        "/v1/files",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        headers={"X-Tenant-Id": "tenant-a"},
    )
    assert resp.status_code == 415
    assert resp.json()["error"]["code"] == "unsupported_media_type"


def test_oversize_rejected(env):
    client = _client(env)
    big = b"x" * (1048576 + 10)  # over the 1 MiB test limit
    resp = client.post(
        "/v1/files",
        files={"file": ("big.png", big, "image/png")},
        headers={"X-Tenant-Id": "tenant-a"},
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "file_too_large"


def test_delete(env):
    client = _client(env)
    file_id = client.post(
        "/v1/files",
        files={"file": ("p.png", _png_bytes(), "image/png")},
        headers={"X-Tenant-Id": "tenant-a"},
    ).json()["file_id"]

    d = client.delete(f"/v1/files/{file_id}", headers={"X-Tenant-Id": "tenant-a"})
    assert d.status_code == 204
    assert client.get(
        f"/v1/files/{file_id}", headers={"X-Tenant-Id": "tenant-a"}
    ).status_code == 404
