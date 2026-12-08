"""Application configuration for Smart Invoice Verifier."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent

SUPPORTED_GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
]

ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/tiff",
}


def _read_secret_or_env(key: str, default: str = "") -> str:
    """Read configuration from os.environ, then .env file, then Streamlit secrets."""
    env_val = os.getenv(key, "").strip()
    if env_val != "":
        return env_val

    env_file = BASE_DIR / ".env"
    if env_file.is_file():
        file_vals = dotenv_values(env_file)
        raw_file_val = file_vals.get(key)
        if raw_file_val is not None and str(raw_file_val).strip() != "":
            return str(raw_file_val).strip()

    try:
        import streamlit as st

        if key in st.secrets:
            secret_val = str(st.secrets[key]).strip()
            if secret_val != "":
                return secret_val
    except Exception:
        pass

    return default


def get_gemini_api_key() -> str:
    """Canonical configuration loader for GEMINI_API_KEY."""
    return _read_secret_or_env("GEMINI_API_KEY", "").strip()


def _parse_float(value: str, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _parse_int(value: str, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


@dataclass(frozen=True)
class Settings:
    """Runtime settings for paths, AI model, validation, and security limits."""

    base_dir: Path
    data_dir: Path
    uploads_dir: Path
    db_path: Path
    samples_dir: Path
    gemini_api_key: str
    gemini_model: str
    tesseract_cmd: Optional[str]
    max_upload_size_mb: int
    rounding_tolerance: float
    fuzzy_duplicate_threshold: float
    high_value_threshold: float
    ocr_min_confidence_warning: float
    ocr_min_chars_per_page: int

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


def load_settings(data_dir: Optional[Path] = None) -> Settings:
    """Load current application settings."""
    env_data_dir = _read_secret_or_env("DATA_DIR", "").strip()
    resolved_data_dir = data_dir or (Path(env_data_dir) if env_data_dir else BASE_DIR / "data")
    uploads_dir = resolved_data_dir / "uploads"
    db_path = resolved_data_dir / "invoices.db"
    samples_dir = BASE_DIR / "sample_invoices"

    tesseract_cmd = _read_secret_or_env("TESSERACT_CMD", "").strip() or None

    return Settings(
        base_dir=BASE_DIR,
        data_dir=resolved_data_dir,
        uploads_dir=uploads_dir,
        db_path=db_path,
        samples_dir=samples_dir,
        gemini_api_key=get_gemini_api_key(),
        gemini_model=_read_secret_or_env("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        or "gemini-3.5-flash-lite",
        tesseract_cmd=tesseract_cmd,
        max_upload_size_mb=_parse_int(_read_secret_or_env("MAX_UPLOAD_SIZE_MB", "10"), 10),
        rounding_tolerance=_parse_float(
            _read_secret_or_env("ROUNDING_TOLERANCE", "0.02"), 0.02
        ),
        fuzzy_duplicate_threshold=_parse_float(
            _read_secret_or_env("FUZZY_DUPLICATE_THRESHOLD", "0.80"), 0.80
        ),
        high_value_threshold=_parse_float(
            _read_secret_or_env("HIGH_VALUE_THRESHOLD", "10000.0"), 10000.0
        ),
        ocr_min_confidence_warning=_parse_float(
            _read_secret_or_env("OCR_MIN_CONFIDENCE_WARNING", "65.0"), 65.0
        ),
        ocr_min_chars_per_page=_parse_int(
            _read_secret_or_env("OCR_MIN_CHARS_PER_PAGE", "50"), 50
        ),
    )
