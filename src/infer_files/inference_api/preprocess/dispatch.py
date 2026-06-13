"""Pick the right preprocessor for a resolved file and run it."""
from __future__ import annotations

from ...config import Settings
from ...errors import UnsupportedMediaTypeError
from ...storage import EFSStorage
from ..resolver import ResolvedFile
from .base import ContentPart
from .image import ImagePreprocessor
from .pdf import PdfPreprocessor


def preprocess_file(
    resolved: ResolvedFile, storage: EFSStorage, settings: Settings
) -> list[ContentPart]:
    """Read the raw bytes from EFS and convert to model content parts."""
    preprocessors = [PdfPreprocessor(storage), ImagePreprocessor()]
    handler = next(
        (p for p in preprocessors if p.can_handle(resolved.mime_type)), None
    )
    if handler is None:
        raise UnsupportedMediaTypeError(
            f"no preprocessor for mime type '{resolved.mime_type}'"
        )
    raw = storage.read_bytes(resolved.efs_path)
    return handler.process(resolved, raw, settings)
