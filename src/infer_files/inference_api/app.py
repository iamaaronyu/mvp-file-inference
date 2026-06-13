"""Inference API — ``/v1/chat/completions`` with file_id support.

Delivers MVP items 5-9: resolver, pdf/image preprocessors, vLLM adapter, and
file_id-driven inference.
"""
from __future__ import annotations

from fastapi import Depends, FastAPI
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import get_db, init_db
from ..deps import get_storage, install_error_handlers, settings_dep, tenant_id_dep
from ..models import ChatCompletionRequest
from ..storage import EFSStorage
from .chat import ChatService


def create_app(adapter=None) -> FastAPI:
    app = FastAPI(title="Inference API", version="0.1.0")
    install_error_handlers(app)
    init_db()

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    def _chat_service(
        session: Session = Depends(get_db),
        storage: EFSStorage = Depends(get_storage),
        settings: Settings = Depends(settings_dep),
    ) -> ChatService:
        return ChatService(session, storage, settings, adapter=adapter)

    @app.post("/v1/chat/completions")
    async def chat_completions(
        req: ChatCompletionRequest,
        tenant_id: str = Depends(tenant_id_dep),
        svc: ChatService = Depends(_chat_service),
    ) -> dict:
        return await svc.complete(tenant_id=tenant_id, req=req)

    return app


app = create_app()
