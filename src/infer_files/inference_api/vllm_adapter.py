"""vLLM Adapter — MVP item 8.

Thin async client over the vLLM-Ascend OpenAI-compatible endpoint. It takes
OpenAI-format chat messages (already expanded to multimodal content parts) and
forwards them to the configured model (Qwen3.5VL-235B).
"""
from __future__ import annotations

from typing import Any

import httpx

from ..config import Settings
from ..errors import UpstreamError


class VLLMAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self.settings = settings
        self._client = client

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.vllm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.vllm_api_key}"
        return headers

    def build_payload(
        self, messages: list[dict[str, Any]], req: dict[str, Any]
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.get("model") or self.settings.vllm_model,
            "messages": messages,
            "stream": False,
        }
        for key in ("temperature", "max_tokens"):
            if req.get(key) is not None:
                payload[key] = req[key]
        return payload

    async def chat_completion(
        self, messages: list[dict[str, Any]], req: dict[str, Any]
    ) -> dict[str, Any]:
        payload = self.build_payload(messages, req)
        url = f"{self.settings.vllm_base_url.rstrip('/')}/chat/completions"

        client = self._client or httpx.AsyncClient(
            timeout=self.settings.vllm_timeout_seconds
        )
        own_client = self._client is None
        try:
            resp = await client.post(url, json=payload, headers=self._headers())
        except httpx.HTTPError as exc:
            raise UpstreamError(f"vLLM request failed: {exc}") from exc
        finally:
            if own_client:
                await client.aclose()

        if resp.status_code >= 400:
            raise UpstreamError(
                f"vLLM returned {resp.status_code}: {resp.text[:500]}"
            )
        return resp.json()
