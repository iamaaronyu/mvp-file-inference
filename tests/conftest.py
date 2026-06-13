"""Shared test fixtures: isolated EFS dir + SQLite DB per test."""
from __future__ import annotations

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Point the app at a temp EFS root + temp SQLite, with fresh singletons."""
    efs_root = tmp_path / "efs"
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("INFER_EFS_ROOT", str(efs_root))
    monkeypatch.setenv("INFER_DB_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("INFER_VLLM_BASE_URL", "http://vllm-test/v1")
    monkeypatch.setenv("INFER_MAX_UPLOAD_BYTES", "1048576")  # 1 MiB for tests
    monkeypatch.setenv("INFER_ALLOWED_MIME", "application/pdf,image/png,image/jpeg")

    # Reset cached settings + db engine so each test is hermetic.
    from infer_files import config, db, deps

    config.get_settings.cache_clear()
    deps.get_storage.cache_clear()
    db._engine = None
    db._SessionLocal = None

    db.init_db()
    yield {"efs_root": efs_root, "db_path": db_path}

    db._engine = None
    db._SessionLocal = None
