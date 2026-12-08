"""Unit tests for 3-tier duplicate invoice detection and normalized similarity formulas."""

from datetime import date

from src.models.schemas import (
    DuplicateMatchType,
    DuplicateResolution,
    InvoiceRecord,
    InvoiceStatus,
)
from src.services.duplicate_detector import (
    DuplicateDetector,
    compute_amount_closeness,
    compute_date_proximity,
)


def _cand(
    inv_id: int,
    *,
    file_hash: str = "h0",
    supplier: str = "Acme Cloud Services, Inc.",
    tax_id: str = "US-94-3829102",
    inv_num: str = "INV-2026-1001",
    inv_date: str = "2026-11-10",
    total: float = 1620.0,
) -> InvoiceRecord:
    return InvoiceRecord(
        id=inv_id,
        file_name=f"inv_{inv_id}.pdf",
        file_path=f"data/uploads/inv_{inv_id}.pdf",
        file_hash=file_hash,
        mime_type="application/pdf",
        supplier_name=supplier,
        supplier_name_normalized="acme cloud services",
        supplier_tax_id=tax_id,
        invoice_number=inv_num,
        invoice_number_normalized="INV20261001",
        invoice_date=inv_date,
        currency="USD",
        total_amount=total,
        status=InvoiceStatus.APPROVED,
    )


def test_amount_closeness_and_date_proximity_bounded_zero_to_one():
    assert compute_amount_closeness(100.0, 100.01, rounding_tolerance=0.02) == 1.0
    mid_amt = compute_amount_closeness(100.0, 105.0, rounding_tolerance=0.02)
    assert 0.0 < mid_amt < 1.0
    assert compute_amount_closeness(100.0, 120.0, rounding_tolerance=0.02) == 0.0
    assert compute_amount_closeness(None, 100.0) == 0.0

    assert compute_date_proximity(date(2026, 11, 10), date(2026, 11, 10)) == 1.0
    mid_date = compute_date_proximity(
        date(2026, 11, 10), date(2026, 11, 25), max_window_days=30
    )
    assert mid_date == 0.5
    assert (
        compute_date_proximity(date(2026, 11, 10), date(2026, 12, 20), max_window_days=30)
        == 0.0
    )
    assert compute_date_proximity(None, date(2026, 11, 10)) == 0.0


def test_tier1_exact_file_hash_match():
    detector = DuplicateDetector()
    matches = detector.detect(
        file_hash="deadbeef",
        supplier_name="Different Display Name",
        supplier_tax_id=None,
        invoice_number="OTHER-1",
        invoice_date="2026-11-10",
        currency="USD",
        total_amount=100.0,
        candidates=[_cand(1, file_hash="deadbeef")],
    )
    assert len(matches) == 1
    assert matches[0].match_type == DuplicateMatchType.EXACT_FILE_HASH
    assert matches[0].similarity_score == 1.0


def test_tier2_exact_normalized_vendor_and_invoice_number():
    detector = DuplicateDetector()
    matches = detector.detect(
        file_hash="newhash",
        supplier_name="Acme Cloud Services LLC",  # suffix differs, normalized matches
        supplier_tax_id=None,
        invoice_number="inv 2026 / 1001",
        invoice_date="2026-11-10",
        currency="USD",
        total_amount=1620.0,
        candidates=[_cand(1, file_hash="oldhash")],
    )
    assert len(matches) == 1
    assert matches[0].match_type == DuplicateMatchType.EXACT_INVOICE_KEY
    assert matches[0].similarity_score == 1.0


def test_tier2_tax_id_fallback_when_vendor_name_differs():
    detector = DuplicateDetector()
    matches = detector.detect(
        file_hash="newhash",
        supplier_name="Totally Different DBA Name",
        supplier_tax_id="us 94 3829102",  # matches normalized tax ID
        invoice_number="INV-2026-1001",
        invoice_date="2026-11-10",
        currency="USD",
        total_amount=1620.0,
        candidates=[_cand(1, file_hash="oldhash")],
    )
    assert len(matches) == 1
    assert matches[0].match_type == DuplicateMatchType.EXACT_INVOICE_KEY
    assert "tax ID" in matches[0].match_reason


def test_tier3_fuzzy_ocr_typo_flagged_as_open_warning_for_human_review():
    detector = DuplicateDetector(fuzzy_threshold=0.80)
    matches = detector.detect(
        file_hash="newhash",
        supplier_name="Acme Cloud Services LLC",
        supplier_tax_id=None,
        invoice_number="INV-2026-1O01",  # O instead of 0
        invoice_date="2026-11-11",
        currency="USD",
        total_amount=1620.0,
        candidates=[_cand(1, file_hash="oldhash")],
    )
    assert len(matches) == 1
    assert matches[0].match_type == DuplicateMatchType.FUZZY_HEURISTIC
    assert 0.80 <= matches[0].similarity_score <= 1.0
    assert matches[0].resolution_status == DuplicateResolution.OPEN
    assert "Human review required" in matches[0].match_reason


def test_missing_values_and_distinct_invoice_handled_safely():
    detector = DuplicateDetector(fuzzy_threshold=0.80)
    assert (
        detector.detect(
            file_hash="newhash",
            supplier_name=None,
            supplier_tax_id=None,
            invoice_number=None,
            invoice_date=None,
            currency=None,
            total_amount=None,
            candidates=[_cand(1, file_hash="oldhash")],
        )
        == []
    )

    matches = detector.detect(
        file_hash="newhash",
        supplier_name="Acme Cloud Services, Inc.",
        supplier_tax_id="US-94-3829102",
        invoice_number="INV-2026-2999",
        invoice_date="2026-12-20",
        currency="USD",
        total_amount=450.0,
        candidates=[_cand(1, file_hash="oldhash")],
    )
    assert matches == []


def test_self_match_excluded_and_unrelated_suppliers_never_match():
    detector = DuplicateDetector(fuzzy_threshold=0.80)
    self_cand = _cand(5, file_hash="samehash", supplier="Acme Cloud Services, Inc.")
    matches = detector.detect(
        file_hash="samehash",
        supplier_name="Acme Cloud Services, Inc.",
        supplier_tax_id="US-94-3829102",
        invoice_number="INV-2026-1001",
        invoice_date="2026-11-10",
        currency="USD",
        total_amount=1620.0,
        candidates=[self_cand],
        exclude_invoice_id=5,
    )
    assert matches == []

    # Unrelated suppliers (Globex vs Northwind) must never match
    northwind = _cand(
        10,
        file_hash="nw_hash",
        supplier="Northwind Traders Ltd.",
        tax_id="",
        inv_num="",
        inv_date="",
        total=1200.0,
    )
    northwind.supplier_name_normalized = "northwind traders"
    northwind.invoice_number_normalized = ""
    globex_matches = detector.detect(
        file_hash="glx_hash",
        supplier_name="Globex Logistics LLC",
        supplier_tax_id="US-41-9902114",
        invoice_number="GLX-2026-449",
        invoice_date="2026-11-14",
        currency="USD",
        total_amount=950.0,
        candidates=[northwind],
    )
    assert globex_matches == []
