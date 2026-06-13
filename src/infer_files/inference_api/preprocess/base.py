"""Preprocessor contract.

A preprocessor turns a resolved EFS file into a list of OpenAI-style multimodal
*content parts* that the vLLM adapter splices into the chat message::

    {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
    {"type": "text", "text": "..."}
"""
from __future__ import annotations

import base64
from typing import Any, Protocol

from ...config import Settings
from ..resolver import ResolvedFile

ContentPart = dict[str, Any]


def image_part_from_bytes(data: bytes, mime_type: str) -> ContentPart:
    b64 = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}}


def text_part(text: str) -> ContentPart:
    return {"type": "text", "text": text}


class Preprocessor(Protocol):
    def can_handle(self, mime_type: str) -> bool: ...

    def process(
        self, resolved: ResolvedFile, raw: bytes, settings: Settings
    ) -> list[ContentPart]: ...
