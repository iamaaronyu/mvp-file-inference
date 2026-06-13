from __future__ import annotations

import io

from fastapi.testclient import TestClient


def _png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 200, 30)).save(buf, format="PNG")
    return buf.getvalue()


class FakeAdapter:
    """Captures the messages the inference layer would send to vLLM."""

    def __init__(self):
        self.last_messages = None
        self.last_req = None

    async def chat_completion(self, messages, req):
        self.last_messages = messages
        self.last_req = req
        return {
            "id": "chatcmpl-test",
            "model": req.get("model") or "Qwen3.5VL-235B",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "ok"}}
            ],
        }


def _upload_png(env, tenant="tenant-a") -> str:
    from infer_files.file_service.app import create_app

    client = TestClient(create_app())
    return client.post(
        "/v1/files",
        files={"file": ("p.png", _png_bytes(), "image/png")},
        headers={"X-Tenant-Id": tenant},
    ).json()["file_id"]


def test_infer_with_top_level_prompt_and_file_id(env):
    from infer_files.inference_api.app import create_app

    file_id = _upload_png(env)
    fake = FakeAdapter()
    client = TestClient(create_app(adapter=fake))

    resp = client.post(
        "/v1/chat/completions",
        json={"prompt": "What is in this image?", "file_id": file_id},
        headers={"X-Tenant-Id": "tenant-a"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["choices"][0]["message"]["content"] == "ok"

    # The file_id was expanded into an image_url content part + the text prompt.
    msgs = fake.last_messages
    assert len(msgs) == 1
    parts = msgs[0]["content"]
    types = [p["type"] for p in parts]
    assert "image_url" in types
    assert {"type": "text", "text": "What is in this image?"} in parts
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_infer_with_messages_file_part(env):
    from infer_files.inference_api.app import create_app

    file_id = _upload_png(env)
    fake = FakeAdapter()
    client = TestClient(create_app(adapter=fake))

    resp = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "describe"},
                        {"type": "file_id", "file_id": file_id},
                    ],
                }
            ]
        },
        headers={"X-Tenant-Id": "tenant-a"},
    )
    assert resp.status_code == 200, resp.text
    parts = fake.last_messages[0]["content"]
    assert parts[0] == {"type": "text", "text": "describe"}
    assert parts[1]["type"] == "image_url"


def test_infer_rejects_cross_tenant_file(env):
    from infer_files.inference_api.app import create_app

    file_id = _upload_png(env, tenant="tenant-a")
    client = TestClient(create_app(adapter=FakeAdapter()))

    resp = client.post(
        "/v1/chat/completions",
        json={"prompt": "hi", "file_id": file_id},
        headers={"X-Tenant-Id": "tenant-b"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "file_access_denied"


def test_infer_empty_request_is_bad_request(env):
    from infer_files.inference_api.app import create_app

    client = TestClient(create_app(adapter=FakeAdapter()))
    resp = client.post(
        "/v1/chat/completions",
        json={"messages": []},
        headers={"X-Tenant-Id": "tenant-a"},
    )
    assert resp.status_code == 400
