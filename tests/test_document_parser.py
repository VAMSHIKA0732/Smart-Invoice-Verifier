"""Tests for PyMuPDF text extraction, page rendering, Tesseract OCR pipeline, and corrupt files."""

from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest
from PIL import Image

from src.services.document_parser import (
    DocumentParseError,
    DocumentParser,
    resolve_tesseract_cmd,
)

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "sample_invoices"


def test_parse_native_pdf_extracts_text_and_renders_png(tmp_path: Path):
    pdf_path = tmp_path / "native.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 50),
        "Acme Corp Invoice INV-2026-001 Total USD 500.00 Due 2026-12-31 Billing Address Line 1",
    )
    doc.save(str(pdf_path))
    doc.close()

    parser = DocumentParser(renders_dir=tmp_path / "renders", min_chars_per_page=20)
    parsed = parser.parse(pdf_path, file_hash="hash1", mime_type="application/pdf")

    assert parsed.extraction_method == "pymupdf_text"
    assert parsed.page_count == 1
    assert "INV-2026-001" in parsed.raw_text
    assert parsed.ocr_confidence is None
    assert Path(parsed.pages[0].image_path).exists()


def test_parse_image_uses_ocr_confidence_when_tesseract_available(tmp_path: Path):
    img_path = tmp_path / "scan.png"
    Image.new("RGB", (200, 80), color=(255, 255, 255)).save(img_path)

    parser = DocumentParser(renders_dir=tmp_path / "renders")
    parser.tesseract_cmd = "tesseract"

    with patch(
        "src.services.document_parser.pytesseract.image_to_string",
        return_value="INV-99 TOTAL 100",
    ), patch(
        "src.services.document_parser.pytesseract.image_to_data",
        return_value={
            "text": ["INV-99", "TOTAL", "100", ""],
            "conf": ["90", "80", "70", "-1"],
        },
    ):
        parsed = parser.parse(img_path, file_hash="hash2", mime_type="image/png")

    assert parsed.extraction_method == "tesseract_ocr"
    assert "INV-99" in parsed.raw_text
    assert parsed.ocr_confidence == 80.0
    assert parsed.parser_warnings == []


def test_parse_image_degrades_gracefully_without_tesseract(tmp_path: Path):
    img_path = tmp_path / "scan_no_tess.png"
    Image.new("RGB", (100, 50), color=(255, 255, 255)).save(img_path)

    parser = DocumentParser(renders_dir=tmp_path / "renders")
    parser.tesseract_cmd = None

    parsed = parser.parse(img_path, file_hash="hash3", mime_type="image/png")
    assert parsed.extraction_method == "tesseract_ocr"
    assert parsed.ocr_confidence is None
    assert any("Tesseract OCR executable not found" in w for w in parsed.parser_warnings)
    assert Path(parsed.pages[0].image_path).exists()


def test_multipage_pdf_preserves_text_from_every_page(tmp_path: Path):
    pdf_path = tmp_path / "multipage.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((50, 50), "Page One Header Supplier: MultiPage Logistics LLC Invoice: MP-101")
    p2 = doc.new_page()
    p2.insert_text((50, 50), "Page Two Line Items Total Due USD 450.00 Net 30 Payment Terms")
    doc.save(str(pdf_path))
    doc.close()

    parser = DocumentParser(renders_dir=tmp_path / "renders", min_chars_per_page=20)
    parsed = parser.parse(pdf_path, file_hash="hash_mp", mime_type="application/pdf")

    assert parsed.page_count == 2
    assert len(parsed.pages) == 2
    assert "MultiPage Logistics LLC" in parsed.raw_text
    assert "Total Due USD 450.00" in parsed.raw_text
    assert "[Page 1]" in parsed.raw_text
    assert "[Page 2]" in parsed.raw_text


def test_scanned_globex_pdf_and_png_extract_all_fields_with_real_tesseract(tmp_path: Path):
    tess_cmd = resolve_tesseract_cmd()
    if not tess_cmd:
        pytest.skip("Tesseract OCR binary not installed on host.")

    parser = DocumentParser(
        renders_dir=tmp_path / "renders",
        tesseract_cmd=tess_cmd,
        min_chars_per_page=50,
    )

    for fname, mime in (
        ("02_scanned_globex_logistics.pdf", "application/pdf"),
        ("02_scanned_globex_logistics.png", "image/png"),
    ):
        sample_path = SAMPLES_DIR / fname
        parsed = parser.parse(sample_path, file_hash="scan_hash", mime_type=mime)

        assert parsed.extraction_method == "tesseract_ocr"
        assert parsed.parser_warnings == []
        assert parsed.ocr_confidence is not None
        assert 50.0 <= parsed.ocr_confidence <= 100.0

        text = parsed.raw_text
        # Verify supplier, invoice number, dates, line items, and totals are all extracted
        assert "Globex Logistics LLC" in text
        assert "GLX-2026-449" in text
        assert "2026-11-14" in text
        assert "2026-12-14" in text
        assert "Air Freight Express" in text
        assert "750.00" in text
        assert "Customs Brokerage Fee" in text
        assert "150.00" in text
        assert "900.00" in text
        assert "72.00" in text
        assert "22.00" in text
        assert "950.00" in text


def test_corrupt_pdf_and_image_raise_document_parse_error(tmp_path: Path):
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-corrupt-garbage")
    parser = DocumentParser(renders_dir=tmp_path / "renders")

    with pytest.raises(DocumentParseError):
        parser.parse(bad_pdf, file_hash="bad1", mime_type="application/pdf")

    bad_img = tmp_path / "corrupt.png"
    bad_img.write_bytes(b"not-an-image")
    with pytest.raises(DocumentParseError):
        parser.parse(bad_img, file_hash="bad2", mime_type="image/png")
