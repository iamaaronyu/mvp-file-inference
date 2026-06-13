"""File Service — ``/v1/files`` upload + metadata API.

Delivers MVP items 1-4: upload api, metadata manager, EFS storage, repository.
Also exposes a chunked/resumable upload (``/v1/files/uploads``) for files that
exceed the gateway's single-request body limit.
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, File, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import get_db, init_db
from ..deps import get_storage, install_error_handlers, settings_dep, tenant_id_dep
from ..errors import FileTooLargeError
from ..models import CreateUploadRequest, FileMetadata, UploadSessionStatus
from ..storage import EFSStorage
from .service import FileService
from .upload_session import UploadSessionService


def create_app() -> FastAPI:
    app = FastAPI(title="File Service", version="0.1.0")
    install_error_handlers(app)
    init_db()

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    def _service(
        session: Session = Depends(get_db),
        storage: EFSStorage = Depends(get_storage),
        settings: Settings = Depends(settings_dep),
    ) -> FileService:
        return FileService(session, storage, settings)

    def _uploads(
        session: Session = Depends(get_db),
        storage: EFSStorage = Depends(get_storage),
        settings: Settings = Depends(settings_dep),
    ) -> UploadSessionService:
        return UploadSessionService(session, storage, settings)

    # ---- single-shot upload (small files) ----

    @app.post("/v1/files", response_model=FileMetadata, status_code=201)
    async def upload_file(
        file: UploadFile = File(...),
        tenant_id: str = Depends(tenant_id_dep),
        svc: FileService = Depends(_service),
    ) -> FileMetadata:
        # Stream the multipart body straight to EFS — never buffer the whole
        # file in memory. For files above the gateway body limit, use the
        # chunked /v1/files/uploads flow instead.
        def chunks():
            while True:
                data = file.file.read(1024 * 1024)
                if not data:
                    break
                yield data

        record = svc.upload(
            tenant_id=tenant_id,
            filename=file.filename or "upload.bin",
            mime_type=file.content_type or "application/octet-stream",
            chunks=chunks(),
        )
        return record.to_response()

    @app.get("/v1/files", response_model=list[FileMetadata])
    def list_files(
        tenant_id: str = Depends(tenant_id_dep),
        svc: FileService = Depends(_service),
    ) -> list[FileMetadata]:
        return [r.to_response() for r in svc.list(tenant_id=tenant_id)]

    # ---- chunked / resumable upload (large files) ----
    # Declared before /v1/files/{file_id} so "uploads" is never read as a file id.

    @app.post("/v1/files/uploads", response_model=UploadSessionStatus, status_code=201)
    def initiate_upload(
        body: CreateUploadRequest,
        tenant_id: str = Depends(tenant_id_dep),
        svc: UploadSessionService = Depends(_uploads),
    ) -> UploadSessionStatus:
        sess = svc.initiate(
            tenant_id=tenant_id,
            filename=body.filename,
            mime_type=body.mime_type,
            total_size=body.total_size,
            sha256=body.sha256,
        )
        return svc.to_status(sess)

    @app.put("/v1/files/uploads/{upload_id}/parts/{part_number}")
    async def upload_part(
        upload_id: str,
        part_number: int,
        request: Request,
        tenant_id: str = Depends(tenant_id_dep),
        svc: UploadSessionService = Depends(_uploads),
        settings: Settings = Depends(settings_dep),
    ) -> dict:
        # Read the raw request body as the chunk, enforcing the per-part cap
        # incrementally so an oversized part can't exhaust memory.
        max_bytes = settings.max_part_bytes
        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise FileTooLargeError(
                    f"part exceeds max of {max_bytes} bytes"
                )
        written = svc.upload_part(
            tenant_id=tenant_id,
            upload_id=upload_id,
            part_number=part_number,
            chunks=[bytes(buf)],
        )
        return {"upload_id": upload_id, "part_number": part_number, "size": written}

    @app.get("/v1/files/uploads/{upload_id}", response_model=UploadSessionStatus)
    def get_upload(
        upload_id: str,
        tenant_id: str = Depends(tenant_id_dep),
        svc: UploadSessionService = Depends(_uploads),
    ) -> UploadSessionStatus:
        return svc.status(tenant_id=tenant_id, upload_id=upload_id)

    @app.post(
        "/v1/files/uploads/{upload_id}/complete",
        response_model=FileMetadata,
        status_code=201,
    )
    def complete_upload(
        upload_id: str,
        tenant_id: str = Depends(tenant_id_dep),
        svc: UploadSessionService = Depends(_uploads),
    ) -> FileMetadata:
        return svc.complete(tenant_id=tenant_id, upload_id=upload_id).to_response()

    @app.delete("/v1/files/uploads/{upload_id}", status_code=204)
    def abort_upload(
        upload_id: str,
        tenant_id: str = Depends(tenant_id_dep),
        svc: UploadSessionService = Depends(_uploads),
    ) -> None:
        svc.abort(tenant_id=tenant_id, upload_id=upload_id)

    # ---- metadata / content ----

    @app.get("/v1/files/{file_id}", response_model=FileMetadata)
    def get_file(
        file_id: str,
        tenant_id: str = Depends(tenant_id_dep),
        svc: FileService = Depends(_service),
    ) -> FileMetadata:
        return svc.get(tenant_id=tenant_id, file_id=file_id).to_response()

    @app.get("/v1/files/{file_id}/content")
    def download_file(
        file_id: str,
        tenant_id: str = Depends(tenant_id_dep),
        svc: FileService = Depends(_service),
        storage: EFSStorage = Depends(get_storage),
    ) -> StreamingResponse:
        record = svc.get(tenant_id=tenant_id, file_id=file_id)
        return StreamingResponse(
            storage.iter_raw(record.efs_path),
            media_type=record.mime_type,
            headers={
                "Content-Disposition": f'attachment; filename="{record.filename}"'
            },
        )

    @app.delete("/v1/files/{file_id}", status_code=204)
    def delete_file(
        file_id: str,
        tenant_id: str = Depends(tenant_id_dep),
        svc: FileService = Depends(_service),
    ) -> None:
        svc.delete(tenant_id=tenant_id, file_id=file_id)

    return app


app = create_app()
