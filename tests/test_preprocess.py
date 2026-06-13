from __future__ import annotations

import io

import pytest


def _png_bytes(size=(8, 8)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (200, 50, 50)).save(buf, format="PNG")
    return buf.getvalue()


def _make_pdf() -> bytes:
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello Inference PDF")
    data = doc.tobytes()
    doc.close()
    return data


def _resolved(mime: str, path: str):
    from infer_files.inference_api.resolver import ResolvedFile

    return ResolvedFile(
        file_id="file-x",
        tenant_id="tenant-a",
        filename="x",
        mime_type=mime,
        efs_path=path,
        size_bytes=0,
    )


def test_image_preprocess_passthrough_png(env, tmp_path):
    from infer_files.config import get_settings
    from infer_files.inference_api.preprocess.image import ImagePreprocessor

    raw = _png_bytes()
    parts = ImagePreprocessor().process(
        _resolved("image/png", "ignored"), raw, get_settings()
    )
    assert len(parts) == 1
    assert parts[0]["type"] == "image_url"
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_image_preprocess_downscales_large(env):
    from infer_files.config import get_settings
    from infer_files.inference_api.preprocess.image import ImagePreprocessor

    raw = _png_bytes(size=(4000, 100))
    parts = ImagePreprocessor().process(
        _resolved("image/png", "ignored"), raw, get_settings()
    )
    assert parts[0]["type"] == "image_url"  # re-encoded after resize


def test_pdf_preprocess_renders_pages(env):
    from infer_files.config import get_settings
    from infer_files.inference_api.preprocess.pdf import PdfPreprocessor
    from infer_files.storage import EFSStorage

    pdf = _make_pdf()
    settings = get_settings()
    storage = EFSStorage(settings.efs_root)
    parts = PdfPreprocessor(storage).process(
        _resolved("application/pdf", "ignored"), pdf, settings
    )
    assert len(parts) == 1
    assert parts[0]["type"] == "image_url"
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_dispatch_unsupported_mime(env):
    from infer_files.config import get_settings
    from infer_files.errors import UnsupportedMediaTypeError
    from infer_files.inference_api.preprocess import preprocess_file
    from infer_files.storage import EFSStorage

    settings = get_settings()
    storage = EFSStorage(settings.efs_root)
    with pytest.raises(UnsupportedMediaTypeError):
        preprocess_file(_resolved("text/plain", "ignored"), storage, settings)
