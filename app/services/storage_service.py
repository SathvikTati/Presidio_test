"""Persistence of uploaded attachments to a local folder.

Files are saved under the configured uploads directory with a collision-proof
name (``<8-hex-of-content>_<sanitised-original-name>``). The hash prefix makes
the write idempotent for identical content and avoids clobbering. A public URL
under ``/uploads`` is returned so the frontend can display the raw file.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.config import Settings
from app.logging_config import get_logger

logger = get_logger(__name__)

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


class StorageService:
    """Saves uploaded files to disk and exposes their public URL."""

    def __init__(self, settings: Settings) -> None:
        self._dir = Path(settings.uploads_dir)
        if not self._dir.is_absolute():
            # Resolve relative to the project root (parent of the app package).
            project_root = Path(__file__).resolve().parents[2]
            self._dir = project_root / self._dir
        self._dir.mkdir(parents=True, exist_ok=True)
        logger.info("Uploads will be stored in %s", self._dir)

    @property
    def directory(self) -> Path:
        return self._dir

    def save(self, filename: str, content: bytes) -> tuple[Path, str]:
        """Persist ``content`` and return ``(path_on_disk, public_url)``.

        Args:
            filename: The original client filename.
            content: Raw file bytes.

        Returns:
            A tuple of the saved path and its ``/uploads/...`` URL.
        """
        safe_name = self._sanitise(filename)
        digest = hashlib.sha256(content).hexdigest()[:8]
        stored_name = f"{digest}_{safe_name}"
        path = self._dir / stored_name

        if not path.exists():
            path.write_bytes(content)
            logger.info("Saved attachment %s (%d bytes).", stored_name, len(content))
        else:
            logger.info("Attachment %s already stored; reusing.", stored_name)

        return path, f"/uploads/{stored_name}"

    @staticmethod
    def _sanitise(filename: str) -> str:
        """Return a filesystem-safe version of ``filename``."""
        base = Path(filename or "attachment").name
        cleaned = _UNSAFE_CHARS.sub("_", base).strip("._") or "attachment"
        return cleaned[:120]
