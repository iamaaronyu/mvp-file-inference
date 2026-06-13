#!/usr/bin/env python3
"""Minimal real-deployment example: upload a local file through the gateway and
run inference over it — using the SDK so chunking stays invisible.

Usage:
    export INFER_GATEWAY=http://your-gateway:8080      # File Service base url
    export INFER_INFERENCE=http://your-gateway:8081    # Inference API base url
    export INFER_TENANT=tenant-a
    python examples/upload_with_sdk.py /path/to/big.pdf "请总结这份文档"

Notes:
- `upload()` automatically uses single-shot for small files and chunked +
  resumable upload for large ones — you don't choose, and you never handle parts.
- Set `part_size` to stay under your gateway's request-body limit.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from infer_files import FileClient, FileClientError  # noqa: E402

GATEWAY = os.environ.get("INFER_GATEWAY", "http://localhost:8080")
INFERENCE = os.environ.get("INFER_INFERENCE", "http://localhost:8081")
TENANT = os.environ.get("INFER_TENANT", "tenant-a")
# Keep each part under the gateway body limit (e.g. 8MB for a 10MB cap).
PART_SIZE = int(os.environ.get("INFER_PART_SIZE", str(8 * 1024 * 1024)))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    path = argv[1]
    prompt = argv[2] if len(argv) > 2 else "请描述这个文件的内容"

    try:
        # One client per service base url (they may be different hosts/ports).
        with FileClient(
            GATEWAY,
            tenant_id=TENANT,
            part_size=PART_SIZE,
            single_shot_limit=PART_SIZE,
        ) as files:
            print(f"上传 {path} → {GATEWAY} …")
            meta = files.upload(path)
            print(f"  file_id = {meta['file_id']}  ({meta['size_bytes']:,} bytes)")

        with FileClient(INFERENCE, tenant_id=TENANT) as infer:
            print(f"推理 {INFERENCE} …")
            result = infer.infer(prompt, meta["file_id"])
            print("\n=== 模型回复 ===")
            print(result["choices"][0]["message"]["content"])
    except FileClientError as exc:
        print(f"请求失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
