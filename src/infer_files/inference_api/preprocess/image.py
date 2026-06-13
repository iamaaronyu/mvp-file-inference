"""Image Preprocessor — MVP item 7.

Normalises an uploaded image into a single ``image_url`` content part. Uses
Pillow when available to transcode exotic formats (and drop alpha) into a
model-friendly PNG/JPEG; otherwise passes the original bytes through.
"""
from __future__ import annotations

import io

from ...config import Settings
from ..resolver import ResolvedFile
from .base import ContentPart, image_part_from_bytes

try:  # Pillow is in requirements but keep the import soft for minimal installs.
    from PIL import Image

    _HAS_PIL = True
except Exception:  # pragma: no cover
    _HAS_PIL = False

# Formats most VL models accept as-is; only transcode the rest.
_PASSTHROUGH = {"image/png", "image/jpeg", "image/webp"}
_MAX_EDGE = 2048  # downscale very large images to bound the request payload


class ImagePreprocessor:
    def can_handle(self, mime_type: str) -> bool:
        return mime_type.startswith("image/")

    def process(
        self, resolved: ResolvedFile, raw: bytes, settings: Settings
    ) -> list[ContentPart]:
        mime = resolved.mime_type
        if not _HAS_PIL:
            return [image_part_from_bytes(raw, mime)]

        with Image.open(io.BytesIO(raw)) as img:
            needs_resize = max(img.size) > _MAX_EDGE
            if mime in _PASSTHROUGH and not needs_resize:
                return [image_part_from_bytes(raw, mime)]

            img = img.convert("RGB")
            if needs_resize:
                img.thumbnail((_MAX_EDGE, _MAX_EDGE))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return [image_part_from_bytes(buf.getvalue(), "image/png")]
