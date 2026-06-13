"""Client SDK that hides the chunked-upload protocol from callers.

The whole point of this MVP is that a gateway/proxy rejects request bodies above
a limit (~10MB), so a large file *cannot* be sent to the server in one request —
the split must happen client-side. This SDK encapsulates that: callers just do::

    client = FileClient("http://gateway", tenant_id="tenant-a")
    file_id = client.upload("/path/to/big.pdf")          # transparently chunked
    result  = client.infer("总结这份文档", file_id)

``upload`` automatically picks single-shot vs. chunked, splits the file, uploads
parts with retry, resumes any that are already present, and finalises — the
caller never sees ``upload_id`` or parts.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import time
from pathlib import Path
from typing import Any, BinaryIO

import httpx

# Default ceiling for a single POST. Keep under the gateway body limit; files at
# or below this go in one request, larger ones are chunked.
DEFAULT_SINGLE_SHOT_LIMIT = 8 * 1024 * 1024
DEFAULT_PART_SIZE = 8 * 1024 * 1024


class FileClientError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(f"[{status_code}] {code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message


def _guess_mime(filename: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


class FileClient:
    def __init__(
        self,
        base_url: str,
        *,
        tenant_id: str | None = None,
        api_key: str | None = None,
        part_size: int = DEFAULT_PART_SIZE,
        single_shot_limit: int = DEFAULT_SINGLE_SHOT_LIMIT,
        max_retries: int = 3,
        retry_backoff: float = 0.5,
        timeout: float = 300.0,
        http_client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.tenant_id = tenant_id
        self.api_key = api_key
        self.part_size = part_size
        self.single_shot_limit = single_shot_limit
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self._client = http_client or httpx.Client(timeout=timeout)
        self._owns_client = http_client is None

    # ---- context manager / cleanup ----

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "FileClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- low-level helpers ----

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.tenant_id:
            headers["X-Tenant-Id"] = self.tenant_id
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        url = f"{self.base_url}{path}"
        headers = {**self._headers(), **kw.pop("headers", {})}
        resp = self._client.request(method, url, headers=headers, **kw)
        if resp.status_code >= 400:
            self._raise(resp)
        return resp

    @staticmethod
    def _raise(resp: httpx.Response) -> None:
        code, message = "http_error", resp.text
        try:
            err = resp.json().get("error", {})
            code = err.get("code", code)
            message = err.get("message", message)
        except Exception:
            pass
        raise FileClientError(resp.status_code, code, message)

    # ---- public: upload ----

    def upload(
        self,
        source: str | Path | bytes | BinaryIO,
        *,
        filename: str | None = None,
        mime_type: str | None = None,
    ) -> dict:
        """Upload a file and return its metadata (including ``file_id``).

        ``source`` may be a path, raw ``bytes``, or a binary file object.
        Chunking is decided and performed internally — the caller is oblivious.
        """
        data, size, fname = self._normalize_source(source, filename)
        mime = _guess_mime(fname, mime_type)

        if size <= self.single_shot_limit:
            return self._upload_single(data, fname, mime)
        return self._upload_chunked(data, size, fname, mime)

    def _normalize_source(
        self, source: str | Path | bytes | BinaryIO, filename: str | None
    ) -> tuple[bytes, int, str]:
        if isinstance(source, (str, Path)):
            path = Path(source)
            data = path.read_bytes()
            return data, len(data), filename or path.name
        if isinstance(source, (bytes, bytearray)):
            data = bytes(source)
            return data, len(data), filename or "upload.bin"
        # file-like
        data = source.read()
        if isinstance(data, str):  # text-mode handle
            data = data.encode()
        return data, len(data), filename or getattr(source, "name", "upload.bin")

    def _upload_single(self, data: bytes, filename: str, mime: str) -> dict:
        resp = self._request(
            "POST",
            "/v1/files",
            files={"file": (filename, data, mime)},
        )
        return resp.json()

    def _upload_chunked(
        self, data: bytes, size: int, filename: str, mime: str
    ) -> dict:
        sha = hashlib.sha256(data).hexdigest()

        # 1. initiate
        sess = self._request(
            "POST",
            "/v1/files/uploads",
            json={
                "filename": filename,
                "mime_type": mime,
                "total_size": size,
                "sha256": sha,
            },
        ).json()
        upload_id = sess["upload_id"]
        # Respect the server's per-part cap if it's smaller than ours.
        part_size = min(self.part_size, sess.get("max_part_bytes") or self.part_size)

        try:
            already = set(self._received_parts(upload_id))
            total_parts = (size + part_size - 1) // part_size
            for n in range(1, total_parts + 1):
                if n in already:
                    continue  # resume: part already on the server
                chunk = data[(n - 1) * part_size : n * part_size]
                self._put_part_with_retry(upload_id, n, chunk)

            # 2. complete -> server reassembles + verifies
            return self._request(
                "POST", f"/v1/files/uploads/{upload_id}/complete"
            ).json()
        except Exception:
            # Best-effort abort so we don't leave orphaned parts on EFS.
            try:
                self._request("DELETE", f"/v1/files/uploads/{upload_id}")
            except Exception:
                pass
            raise

    def _received_parts(self, upload_id: str) -> list[int]:
        status = self._request("GET", f"/v1/files/uploads/{upload_id}").json()
        return status.get("received_parts", [])

    def _put_part_with_retry(self, upload_id: str, n: int, chunk: bytes) -> None:
        path = f"/v1/files/uploads/{upload_id}/parts/{n}"
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                self._request(
                    "PUT",
                    path,
                    content=chunk,
                    headers={"Content-Type": "application/octet-stream"},
                )
                return
            except FileClientError as exc:
                # Client errors (413/415/409) won't get better on retry.
                if exc.status_code < 500:
                    raise
                last_exc = exc
            except httpx.HTTPError as exc:
                last_exc = exc
            time.sleep(self.retry_backoff * (2**attempt))
        assert last_exc is not None
        raise last_exc

    # ---- public: read / infer ----

    def get(self, file_id: str) -> dict:
        return self._request("GET", f"/v1/files/{file_id}").json()

    def download(self, file_id: str) -> bytes:
        return self._request("GET", f"/v1/files/{file_id}/content").content

    def delete(self, file_id: str) -> None:
        self._request("DELETE", f"/v1/files/{file_id}")

    def infer(
        self,
        prompt: str,
        file_id: str | list[str],
        *,
        model: str | None = None,
        inference_base_url: str | None = None,
        **params: Any,
    ) -> dict:
        """Convenience: run chat completion over already-uploaded file_id(s)."""
        file_ids = [file_id] if isinstance(file_id, str) else file_id
        body: dict[str, Any] = {"prompt": prompt, "file_ids": file_ids, **params}
        if model:
            body["model"] = model
        url = (inference_base_url or self.base_url).rstrip("/") + "/v1/chat/completions"
        resp = self._client.request("POST", url, headers=self._headers(), json=body)
        if resp.status_code >= 400:
            self._raise(resp)
        return resp.json()
