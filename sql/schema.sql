-- File metadata table (development view of the design doc).
-- The app auto-creates this via SQLAlchemy; this file documents the canonical
-- schema for DBAs and for provisioning a managed Postgres instance.

CREATE TABLE IF NOT EXISTS infer_files (
    file_id     VARCHAR(64) PRIMARY KEY,
    tenant_id   VARCHAR(64),
    filename    VARCHAR(512),
    mime_type   VARCHAR(128),
    size_bytes  BIGINT,
    sha256      VARCHAR(128),
    efs_path    TEXT,
    status      VARCHAR(32),
    created_at  TIMESTAMP,
    expires_at  TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_infer_files_tenant ON infer_files (tenant_id);
CREATE INDEX IF NOT EXISTS idx_infer_files_expiry ON infer_files (expires_at);

-- Chunked / resumable upload sessions (for files above the gateway body limit).
-- Parts themselves live on EFS under {tenant}/_uploads/{upload_id}/parts/.
CREATE TABLE IF NOT EXISTS infer_upload_sessions (
    upload_id   VARCHAR(64) PRIMARY KEY,
    tenant_id   VARCHAR(64),
    filename    VARCHAR(512),
    mime_type   VARCHAR(128),
    total_size  BIGINT,
    sha256      VARCHAR(128),
    status      VARCHAR(32),       -- uploading | completed | aborted
    file_id     VARCHAR(64),       -- set once completed
    created_at  TIMESTAMP,
    expires_at  TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_upload_sessions_tenant ON infer_upload_sessions (tenant_id);
CREATE INDEX IF NOT EXISTS idx_upload_sessions_expiry ON infer_upload_sessions (expires_at);
