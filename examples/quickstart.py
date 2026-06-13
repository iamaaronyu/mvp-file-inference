#!/usr/bin/env python3
"""Self-contained, runnable demo — no external services needed.

Spins up the File Service + Inference API in-process (vLLM is mocked), then
drives them through the FileClient SDK to show the end-to-end MVP flow:

    big file  --upload()-->  file_id  --infer(prompt, file_id)-->  answer

The SDK transparently chunks the large file; this script never sees parts or
upload_ids. Run it with:

    python examples/quickstart.py
"""
from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

# Make `infer_files` importable when running from the repo without installing.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Point storage + DB at a throwaway temp dir BEFORE importing the app modules,
# and force a tiny per-part size so even a small demo file gets chunked.
_tmp = tempfile.mkdtemp(prefix="infer-demo-")
import os

os.environ["INFER_EFS_ROOT"] = os.path.join(_tmp, "efs")
os.environ["INFER_DB_URL"] = f"sqlite:///{os.path.join(_tmp, 'demo.db')}"
os.environ["INFER_ALLOWED_MIME"] = "application/pdf,image/png,image/jpeg"
# Tiny per-part cap so even a small demo file is split into several parts.
# In production this is 8MB (just under a 10MB gateway limit).
os.environ["INFER_MAX_PART_BYTES"] = "512"

from fastapi.testclient import TestClient  # noqa: E402

from infer_files import FileClient  # noqa: E402
from infer_files.db import init_db  # noqa: E402
from infer_files.file_service.app import create_app as create_file_app  # noqa: E402
from infer_files.inference_api.app import (  # noqa: E402
    create_app as create_infer_app,
)


class MockVLLM:
    """Stands in for vLLM-Ascend; echoes how many multimodal parts it received."""

    async def chat_completion(self, messages, req):
        n_images = sum(
            1
            for m in messages
            for p in (m["content"] if isinstance(m["content"], list) else [])
            if p.get("type") == "image_url"
        )
        return {
            "id": "chatcmpl-demo",
            "model": req.get("model") or "Qwen3.5VL-235B",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": f"[mock] 收到 {n_images} 张图片，已完成分析。",
                    },
                }
            ],
        }


def _make_pdf(n_pages: int = 2) -> bytes:
    """Build a small multi-page PDF (PyMuPDF) so the demo exercises real PDF
    preprocessing. Falls back to a PNG if PyMuPDF isn't installed."""
    try:
        import fitz

        doc = fitz.open()
        for i in range(n_pages):
            page = doc.new_page()
            page.insert_text((72, 72), f"Demo contract — page {i + 1}")
        data = doc.tobytes()
        doc.close()
        return data
    except Exception:
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (30, 144, 255)).save(buf, "PNG")
        return buf.getvalue()


def main() -> None:
    init_db()

    # Two ASGI apps, in-process. In production these are separate services
    # behind the gateway; here TestClient drives them with no network.
    file_http = TestClient(create_file_app())
    infer_http = TestClient(create_infer_app(adapter=MockVLLM()))

    is_pdf = True
    payload = _make_pdf(3)
    mime = "application/pdf"
    if not payload.startswith(b"%PDF"):
        is_pdf = False
        mime = "image/png"
    filename = "contract.pdf" if is_pdf else "image.png"

    part_size = 512
    print(f"准备上传：{filename}  ({len(payload):,} bytes)  mime={mime}")
    print(f"每片上限 {part_size} bytes → 预计分 "
          f"{(len(payload) + part_size - 1) // part_size} 片（SDK 内部处理）\n")

    # --- 上传：一次调用，SDK 内部自动分片/续传/合并 ---
    fc = FileClient(
        "http://file-service",
        tenant_id="tenant-a",
        http_client=file_http,
        single_shot_limit=part_size,  # 超过一片大小就走分片
        part_size=part_size,
    )
    meta = fc.upload(payload, filename=filename, mime_type=mime)
    file_id = meta["file_id"]
    print("① upload() 返回：")
    print(f"     file_id   = {file_id}")
    print(f"     size      = {meta['size_bytes']:,} bytes")
    print(f"     sha256    = {meta['sha256'][:16]}…")
    print(f"     status    = {meta['status']}")

    # --- 校验：下载回来逐字节一致，证明服务端重组正确 ---
    assert fc.download(file_id) == payload
    print("② download() 校验：往返字节完全一致 ✓\n")

    # --- 推理：只传 file_id + prompt（不再塞 base64 大文件）---
    ifc = FileClient(
        "http://inference-api", tenant_id="tenant-a", http_client=infer_http
    )
    result = ifc.infer("请总结这份文档的要点", file_id)
    print("③ infer(prompt, file_id) 返回：")
    print(f"     {result['choices'][0]['message']['content']}")
    print("\n完成。整个过程调用方从未看到 upload_id 或分片。")


if __name__ == "__main__":
    main()
