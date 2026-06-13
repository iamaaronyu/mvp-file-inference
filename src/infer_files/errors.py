"""Domain errors mapped to HTTP responses by the API layer."""
from __future__ import annotations


class InferFilesError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class FileTooLargeError(InferFilesError):
    status_code = 413
    code = "file_too_large"


class UnsupportedMediaTypeError(InferFilesError):
    status_code = 415
    code = "unsupported_media_type"


class FileNotFoundError_(InferFilesError):
    status_code = 404
    code = "file_not_found"


class FileAccessDeniedError(InferFilesError):
    status_code = 403
    code = "file_access_denied"


class FileExpiredError(InferFilesError):
    status_code = 410
    code = "file_expired"


class PreprocessError(InferFilesError):
    status_code = 422
    code = "preprocess_failed"


class UpstreamError(InferFilesError):
    status_code = 502
    code = "vllm_upstream_error"


class BadRequestError(InferFilesError):
    status_code = 400
    code = "bad_request"


class UploadStateError(InferFilesError):
    """Upload session is in a state that doesn't allow the requested action
    (e.g. completing an already-completed/aborted session, or a sha256/size
    mismatch on completion)."""

    status_code = 409
    code = "upload_conflict"
