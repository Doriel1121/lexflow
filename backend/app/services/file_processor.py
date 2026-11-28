"""Resolve a stored document to a local file for OCR/parsing, for any storage backend."""
import logging
from pathlib import Path

from app.services.storage import cleanup_temp_path, storage_service

logger = logging.getLogger(__name__)


class FileProcessor:
    @staticmethod
    async def get_processing_file_path_async(file_path: str) -> str:
        """Return a local path for ``file_path`` (a storage key, a ``storage://`` ref,
        or a legacy local path/URL). Cloud objects are downloaded to a temp file that
        the caller must release with ``cleanup_temp_file``. Raises FileNotFoundError."""
        if not file_path:
            raise FileNotFoundError("No file reference for document")
        if storage_service.is_local:
            local = storage_service.local_path(storage_service.key_from_reference(file_path) or file_path)
            if local is None and Path(file_path).is_file():
                local = Path(file_path)
            if local is None:
                raise FileNotFoundError("Stored file not found")
            return str(local)

        key = storage_service.key_from_reference(file_path) if "://" in file_path else file_path
        return await storage_service.download_to_temp(key)

    @staticmethod
    def cleanup_temp_file(file_path: str) -> None:
        cleanup_temp_path(file_path)
