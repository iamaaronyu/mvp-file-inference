#!/usr/bin/env python3
"""One-shot entrypoint for the file cleanup task (suitable for cron/k8s Job)."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from infer_files.cleanup import run_cleanup  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = run_cleanup()
    print(f"scanned={result.scanned} deleted={result.deleted} errors={result.errors}")
    sys.exit(1 if result.errors else 0)
