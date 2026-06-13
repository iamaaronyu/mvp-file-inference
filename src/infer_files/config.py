"""Central configuration, loaded from environment / .env (prefix ``INFER_``)."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="INFER_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Storage (EFS mount root)
    efs_root: str = "/mnt/infer-files"

    # Metadata DB
    db_url: str = "sqlite:///./infer_files.db"

    # Upload limits
    max_upload_bytes: int = 500 * 1024 * 1024
    file_ttl_seconds: int = 24 * 60 * 60
    allowed_mime: str = (
        "application/pdf,image/png,image/jpeg,image/webp,image/gif"
    )

    # Chunked upload: per-part cap must stay under the gateway/proxy body limit
    # (the >10MB limit this MVP exists to work around). Total file is still
    # bounded by max_upload_bytes.
    max_part_bytes: int = 8 * 1024 * 1024  # 8 MiB

    # vLLM-Ascend backend
    vllm_base_url: str = "http://vllm-ascend:8000/v1"
    vllm_model: str = "Qwen3.5VL-235B"
    vllm_api_key: str = ""
    vllm_timeout_seconds: float = 300.0

    # PDF preprocessing
    pdf_render_dpi: int = 144
    pdf_max_pages: int = 20

    @property
    def allowed_mime_set(self) -> set[str]:
        return {m.strip() for m in self.allowed_mime.split(",") if m.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
