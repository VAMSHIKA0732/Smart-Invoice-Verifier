"""Secure upload validation, magic-byte inspection, and safe file persistence."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from config import ALLOWED_EXTENSIONS


class FileValidationError(ValueError):
    """Raised when an uploaded file fails security, size, or format checks."""


_MAGIC_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
}


def sanitize_filename(filename: str) -> str:
    """Strip directory components and unsafe characters from a user-supplied filename."""
    base_name = Path(filename or "invoice").name
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(base_name).stem).strip("._") or "invoice"
    suffix = Path(base_name).suffix.lower()
    return f"{stem[:80]}{suffix}"


def validate_upload(filename: str, content: bytes, max_bytes: int) -> str:
    """Validate extension, non-empty size, max size limit, and magic bytes."""
    if not filename:
        raise FileValidationError("Missing filename.")
    if not content:
        raise FileValidationError("Uploaded file is empty.")
    if len(content) > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise FileValidationError(
            f"File exceeds maximum allowed size of {max_mb:.1f} MB."
        )

    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise FileValidationError(
            f"Unsupported file extension '{ext or 'none'}'. Allowed: {allowed}."
        )

    expected_prefixes = _MAGIC_SIGNATURES.get(ext, ())
    if expected_prefixes and not any(content.startswith(p) for p in expected_prefixes):
        raise FileValidationError(
            f"File contents do not match expected {ext} signature."
        )

    return safe_name


def save_secure_upload(filename: str, content: bytes, uploads_dir: Path, max_bytes: int) -> Path:
    """Validate and save uploaded bytes into uploads_dir using a unique collision-free name."""
    safe_name = validate_upload(filename, content, max_bytes)
    uploads_dir.mkdir(parents=True, exist_ok=True)

    unique_name = f"{uuid.uuid4().hex[:12]}_{safe_name}"
    dest = (uploads_dir / unique_name).resolve()
    resolved_root = uploads_dir.resolve()
    if resolved_root not in dest.parents:
        raise FileValidationError("Unsafe destination path detected.")

    dest.write_bytes(content)
    return dest
