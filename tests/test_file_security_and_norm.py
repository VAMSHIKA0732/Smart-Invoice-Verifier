"""Unit tests for file security, hashing, and normalization utilities."""

from pathlib import Path

import pytest

from src.utils.file_security import (
    FileValidationError,
    sanitize_filename,
    save_secure_upload,
    validate_upload,
)
from src.utils.hashing import compute_sha256
from src.utils.normalization import (
    normalize_currency,
    normalize_invoice_number,
    normalize_supplier_name,
    normalize_tax_id,
)


def test_compute_sha256_deterministic():
    assert compute_sha256(b"invoice-bytes") == compute_sha256(b"invoice-bytes")
    assert len(compute_sha256(b"invoice-bytes")) == 64


def test_normalize_supplier_name_strips_legal_suffixes():
    assert normalize_supplier_name("Acme Cloud Services, Inc.") == "acme cloud services"
    assert normalize_supplier_name("Globex Logistics LLC") == "globex logistics"
    assert normalize_supplier_name("Northwind & Co. Ltd.") == "northwind and"
    assert normalize_supplier_name(None) == ""


def test_normalize_invoice_number_and_tax_id():
    assert normalize_invoice_number(" inv-2026 / 0042 ") == "INV20260042"
    assert normalize_tax_id("29ABCDE1234F1Z5") == "29ABCDE1234F1Z5"
    assert normalize_tax_id(" us-12-3456789 ") == "US123456789"


def test_normalize_currency():
    assert normalize_currency("$") == "USD"
    assert normalize_currency("eur") == "EUR"
    assert normalize_currency("₹") == "INR"
    assert normalize_currency(None) is None


def test_validate_upload_accepts_valid_pdf_and_blocks_bad_inputs(tmp_path: Path):
    valid_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    saved = save_secure_upload("../../evil name!.pdf", valid_pdf, tmp_path, max_bytes=1024 * 1024)
    assert saved.exists()
    assert saved.parent == tmp_path.resolve()
    assert ".." not in saved.name

    with pytest.raises(FileValidationError, match="empty"):
        validate_upload("a.pdf", b"", max_bytes=1024)

    with pytest.raises(FileValidationError, match="maximum allowed size"):
        validate_upload("a.pdf", valid_pdf, max_bytes=10)

    with pytest.raises(FileValidationError, match="Unsupported file extension"):
        validate_upload("a.exe", b"MZ...", max_bytes=1024)

    with pytest.raises(FileValidationError, match="signature"):
        validate_upload("fake.pdf", b"NOT_A_PDF", max_bytes=1024)

    assert sanitize_filename("../../../etc/passwd.png") == "passwd.png"
