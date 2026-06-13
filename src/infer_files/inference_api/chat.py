"""Chat orchestration — MVP item 9 (file_id inference capability).

Expands ``file_id`` references in a chat request into multimodal content parts
(via the resolver + preprocessor) and dispatches to the vLLM adapter.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import BadRequestError
from ..models import ChatCompletionRequest, ChatContentFile, ChatContentText
from ..storage import EFSStorage
from .preprocess import preprocess_file
from .resolver import FileResolver
from .vllm_adapter import VLLMAdapter


class ChatService:
    def __init__(
        self,
        session: Session,
        storage: EFSStorage,
        settings: Settings,
        adapter: VLLMAdapter | None = None,
    ):
        self.resolver = FileResolver(session)
        self.storage = storage
        self.settings = settings
        self.adapter = adapter or VLLMAdapter(settings)

    def _expand_file(self, tenant_id: str, file_id: str) -> list[dict[str, Any]]:
        resolved = self.resolver.resolve(tenant_id=tenant_id, file_id=file_id)
        return preprocess_file(resolved, self.storage, self.settings)

    def build_messages(
        self, *, tenant_id: str, req: ChatCompletionRequest
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []

        for msg in req.messages:
            if isinstance(msg.content, str):
                messages.append({"role": msg.role, "content": msg.content})
                continue
            parts: list[dict[str, Any]] = []
            for part in msg.content:
                if isinstance(part, ChatContentText):
                    parts.append({"type": "text", "text": part.text})
                elif isinstance(part, ChatContentFile):
                    parts.extend(self._expand_file(tenant_id, part.file_id))
            messages.append({"role": msg.role, "content": parts})

        # Top-level prompt + file_id(s) shortcut from the MVP doc.
        file_ids = list(req.file_ids or [])
        if req.file_id:
            file_ids.insert(0, req.file_id)
        if req.prompt or file_ids:
            parts = []
            for fid in file_ids:
                parts.extend(self._expand_file(tenant_id, fid))
            if req.prompt:
                parts.append({"type": "text", "text": req.prompt})
            messages.append({"role": "user", "content": parts})

        if not messages:
            raise BadRequestError("request must include messages or prompt/file_id")
        return messages

    async def complete(
        self, *, tenant_id: str, req: ChatCompletionRequest
    ) -> dict[str, Any]:
        messages = self.build_messages(tenant_id=tenant_id, req=req)
        return await self.adapter.chat_completion(
            messages, req.model_dump(exclude_none=True)
        )
