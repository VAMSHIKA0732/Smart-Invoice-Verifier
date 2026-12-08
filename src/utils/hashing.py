"""Cryptographic hashing helpers."""

from __future__ import annotations

import hashlib


def compute_sha256(data: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 digest for raw file bytes."""
    return hashlib.sha256(data).hexdigest()
