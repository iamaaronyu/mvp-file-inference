"""MVP File Service + EFS + vLLM-Ascend multimodal inference."""

from .client import FileClient, FileClientError

__version__ = "0.1.0"

__all__ = ["FileClient", "FileClientError"]
