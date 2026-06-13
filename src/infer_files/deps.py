"""Shared FastAPI dependencies and error handling wiring."""
from __future__ import annotations

from functools import lru_cache

from fastapi import Header, Request
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .errors import InferFilesError
from .storage import EFSStorage


@lru_cache
def get_storage() -> EFSStorage:
    return EFSStorage(get_settings().efs_root)


def settings_dep() -> Settings:
    return get_settings()


def tenant_id_dep(
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> str:
    """Resolve the calling tenant.

    MVP: trust an ``X-Tenant-Id`` header set by the API gateway after auth.
    Falls back to ``default`` so local curl-ing works out of the box.
    """
    return x_tenant_id or "default"


def install_error_handlers(app) -> None:
    @app.exception_handler(InferFilesError)
    async def _handle(_: Request, exc: InferFilesError):  # noqa: ANN202
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )
