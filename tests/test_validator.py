"""Unit tests for deterministic invoice validation rules and status routing."""

from datetime import date

from src.models.schemas import (
    DuplicateMatchRecord,
    DuplicateMatchType,
    DuplicateResolution,
    FieldWarning,
    InvoiceStatus,
    LineItemExtraction,
    ValidationSeverity,
)
from src.services.validator import InvoiceValidator, determine_automated_status


def test_valid_invoice_routes_to_ready_for_review_never_auto_approved():
    validator = InvoiceValidator(rounding_tolerance=0.02, high_value_threshold=10000.0)
    issues = validator.validate(
        supplier_name="Acme Cloud Inc",
        invoice_number="INV-1001",
        invoice_date="2026-11-10",
        due_date="2026-12-10",
        currency="USD",
        subtotal=1500.00,
        tax_amount=120.00,
        discount_amount=50.00,
        total_amount=1570.00,
        line_items=[
            LineItemExtraction(description="A", quantity=2, unit_price=600.0, line_total=1200.0),
            LineItemExtraction(description="B", quantity=1, unit_price=300.0, line_total=300.0),
        ],
        today=date(2026, 12, 1),
    )
    assert all(i.passed for i in issues)
    status = determine_automated_status(issues, [])
    assert status == InvoiceStatus.READY_FOR_REVIEW
    assert status != InvoiceStatus.APPROVED


def test_rounding_tolerance_allows_small_cent_difference_and_rejects_larger():
    validator = InvoiceValidator(rounding_tolerance=0.02)
    ok_issues = validator.validate(
        supplier_name="Acme",
        invoice_number="INV-1",
        invoice_date="2026-11-01",
        due_date=None,
        currency="USD",
        subtotal=100.00,
        tax_amount=8.25,
        discount_amount=0.0,
        total_amount=108.27,  # within 0.02
        line_items=[LineItemExtraction(description="X", quantity=3, unit_price=33.33, line_total=100.00)],
        today=date(2026, 12, 1),
    )
    assert all(i.passed for i in ok_issues)

    bad_issues = validator.validate(
        supplier_name="Acme",
        invoice_number="INV-1",
        invoice_date="2026-11-01",
        due_date=None,
        currency="USD",
        subtotal=100.00,
        tax_amount=8.25,
        discount_amount=0.0,
        total_amount=108.35,  # diff 0.10 > 0.02
        line_items=[LineItemExtraction(description="X", quantity=2, unit_price=50.0, line_total=105.00)],
        today=date(2026, 12, 1),
    )
    failed_codes = {i.rule_code for i in bad_issues if not i.passed}
    assert "MATH_LINE_ITEMS" in failed_codes
    assert "MATH_LINE_SUM" in failed_codes
    assert "MATH_GRAND_TOTAL" in failed_codes
    assert determine_automated_status(bad_issues, []) == InvoiceStatus.VALIDATION_FAILED


def test_missing_fields_invalid_dates_and_warnings():
    validator = InvoiceValidator(high_value_threshold=500.0, ocr_min_confidence_warning=70.0)
    issues = validator.validate(
        supplier_name="Northwind",
        invoice_number=None,
        invoice_date="2026-12-20",  # future relative to ref_today
        due_date="2026-11-01",  # due date before invoice date
        currency="US",
        subtotal=None,
        tax_amount=10.0,  # missing subtotal with tax present
        discount_amount=None,
        total_amount=600.0,
        line_items=[],
        ocr_confidence=55.0,
        field_warnings=[FieldWarning(field_name="invoice_number", reason="Missing")],
        today=date(2026, 12, 1),
    )
    failed = {i.rule_code: i for i in issues if not i.passed}
    assert "REQ_FIELDS" in failed
    assert "FMT_CURRENCY" in failed
    assert "DATE_FUTURE" in failed
    assert "DATE_DUE_ORDER" in failed
    assert "MATH_GRAND_TOTAL" in failed
    assert failed["QUAL_OCR_CONFIDENCE"].severity == ValidationSeverity.WARNING
    assert failed["POLICY_HIGH_VALUE"].severity == ValidationSeverity.WARNING


def test_discount_bounds_and_negative_amounts_and_bad_date_format():
    validator = InvoiceValidator(rounding_tolerance=0.02)
    issues = validator.validate(
        supplier_name="Acme",
        invoice_number="INV-9",
        invoice_date="11/10/2026",  # invalid ISO format
        due_date=None,
        currency="USD",
        subtotal=100.0,
        tax_amount=10.0,
        discount_amount=150.0,  # exceeds subtotal + tax
        total_amount=-10.0,  # negative total & mismatches 100 + 10 - 150 = -40
        line_items=[],
        today=date(2026, 12, 1),
    )
    failed_codes = {i.rule_code for i in issues if not i.passed}
    assert "DATE_VALIDITY" in failed_codes
    assert "MATH_DISCOUNT_BOUNDS" in failed_codes
    assert "FMT_NON_NEGATIVE" in failed_codes
    assert "MATH_GRAND_TOTAL" in failed_codes


def test_exact_vs_fuzzy_duplicate_routing_and_warning():
    validator = InvoiceValidator()
    exact_dup = DuplicateMatchRecord(
        matched_invoice_id=1,
        match_type=DuplicateMatchType.EXACT_INVOICE_KEY,
        similarity_score=1.0,
        match_reason="Exact match",
    )
    assert determine_automated_status([], [exact_dup]) == InvoiceStatus.DUPLICATE_FLAGGED

    fuzzy_dup = DuplicateMatchRecord(
        matched_invoice_id=1,
        match_type=DuplicateMatchType.FUZZY_HEURISTIC,
        similarity_score=0.88,
        match_reason="Near duplicate",
        resolution_status=DuplicateResolution.OPEN,
    )
    issues = validator.validate(
        supplier_name="Acme",
        invoice_number="INV-1O0",
        invoice_date="2026-11-10",
        due_date=None,
        currency="USD",
        subtotal=100.0,
        tax_amount=0.0,
        discount_amount=0.0,
        total_amount=100.0,
        line_items=[],
        duplicate_matches=[fuzzy_dup],
        today=date(2026, 12, 1),
    )
    fuzzy_warnings = [i for i in issues if i.rule_code == "DUP_FUZZY_WARNING"]
    assert len(fuzzy_warnings) == 1
    assert fuzzy_warnings[0].severity == ValidationSeverity.WARNING
    assert determine_automated_status(issues, [fuzzy_dup]) == InvoiceStatus.NEEDS_REVIEW
