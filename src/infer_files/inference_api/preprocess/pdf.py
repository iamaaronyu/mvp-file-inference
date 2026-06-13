"""PDF Preprocessor — MVP item 6.

A VL model consumes images, so each PDF page is rendered to a PNG (preferred,
via PyMuPDF) and emitted as an ``image_url`` part. When PyMuPDF is unavailable
we degrade to extracting text with pypdf so inference still works for text PDFs.

Rendered pages are cached under ``{file_dir}/preprocess/`` on EFS so repeated
inferences over the same file_id skip re-rendering.
"""
from __future__ import annotations

from ...config import Settings
from ...errors import PreprocessError
from ...storage import EFSStorage
from ..resolver import ResolvedFile
from .base import ContentPart, image_part_from_bytes, text_part

try:
    import fitz  # PyMuPDF

    _HAS_FITZ = True
except Exception:  # pragma: no cover - optional dependency
    _HAS_FITZ = False

try:
    from pypdf import PdfReader

    _HAS_PYPDF = True
except Exception:  # pragma: no cover
    _HAS_PYPDF = False


class PdfPreprocessor:
    def __init__(self, storage: EFSStorage | None = None):
        self.storage = storage

    def can_handle(self, mime_type: str) -> bool:
        return mime_type == "application/pdf"

    def process(
        self, resolved: ResolvedFile, raw: bytes, settings: Settings
    ) -> list[ContentPart]:
        if _HAS_FITZ:
            return self._render_pages(resolved, raw, settings)
        if _HAS_PYPDF:
            return self._extract_text(raw, settings)
        raise PreprocessError(
            "no PDF backend available (install PyMuPDF or pypdf)"
        )

    # ---- image rendering (preferred) ----

    def _render_pages(
        self, resolved: ResolvedFile, raw: bytes, settings: Settings
    ) -> list[ContentPart]:
        parts: list[ContentPart] = []
        cache_dir = None
        if self.storage is not None:
            cache_dir = self.storage.preprocess_dir(
                resolved.tenant_id, resolved.file_id
            )
            cache_dir.mkdir(parents=True, exist_ok=True)

        zoom = settings.pdf_render_dpi / 72.0
        matrix = fitz.Matrix(zoom, zoom)
        with fitz.open(stream=raw, filetype="pdf") as doc:
            n_pages = min(len(doc), settings.pdf_max_pages)
            for i in range(n_pages):
                cache_path = cache_dir / f"page-{i + 1}.png" if cache_dir else None
                if cache_path is not None and cache_path.exists():
                    png = cache_path.read_bytes()
                else:
                    png = doc.load_page(i).get_pixmap(matrix=matrix).tobytes("png")
                    if cache_path is not None:
                        cache_path.write_bytes(png)
                parts.append(image_part_from_bytes(png, "image/png"))
        if not parts:
            raise PreprocessError("PDF has no renderable pages")
        return parts

    # ---- text fallback ----

    def _extract_text(self, raw: bytes, settings: Settings) -> list[ContentPart]:
        import io

        reader = PdfReader(io.BytesIO(raw))
        pages = reader.pages[: settings.pdf_max_pages]
        chunks: list[str] = []
        for idx, page in enumerate(pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                chunks.append(f"[Page {idx}]\n{text}")
        if not chunks:
            raise PreprocessError(
                "could not extract text from PDF and no image renderer is installed"
            )
        return [text_part("\n\n".join(chunks))]
