"""Deterministic financial, schema, date, and quality validation engine."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional

from src.models.schemas import (
    DuplicateMatchRecord,
    DuplicateResolution,
    FieldWarning,
    InvoiceStatus,
    LineItemExtraction,
    ValidationIssue,
    ValidationSeverity,
)

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _parse_iso_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


class InvoiceValidator:
    """Runs deterministic business and arithmetic rules over extracted invoice data."""

    def __init__(
        self,
        rounding_tolerance: float = 0.02,
        high_value_threshold: float = 10000.0,
        ocr_min_confidence_warning: float = 65.0,
    ) -> None:
        self.rounding_tolerance = max(0.0, rounding_tolerance)
        self.high_value_threshold = high_value_threshold
        self.ocr_min_confidence_warning = ocr_min_confidence_warning

    def validate(
        self,
        *,
        supplier_name: Optional[str],
        invoice_number: Optional[str],
        invoice_date: Optional[str],
        due_date: Optional[str],
        currency: Optional[str],
        subtotal: Optional[float],
        tax_amount: Optional[float],
        discount_amount: Optional[float],
        total_amount: Optional[float],
        line_items: list[LineItemExtraction],
        ocr_confidence: Optional[float] = None,
        field_warnings: Optional[list[FieldWarning]] = None,
        duplicate_matches: Optional[list[DuplicateMatchRecord]] = None,
        today: Optional[date] = None,
    ) -> list[ValidationIssue]:
        """Evaluate all deterministic rules and return itemized results."""
        issues: list[ValidationIssue] = []
        ref_today = today or date.today()
        tol = self.rounding_tolerance

        # 1. Required fields completeness
        required_map = {
            "supplier_name": supplier_name,
            "invoice_number": invoice_number,
            "invoice_date": invoice_date,
            "currency": currency,
            "total_amount": total_amount,
        }
        missing = [
            name
            for name, val in required_map.items()
            if val is None or (isinstance(val, str) and not val.strip())
        ]
        if missing:
            issues.append(
                ValidationIssue(
                    rule_code="REQ_FIELDS",
                    severity=ValidationSeverity.ERROR,
                    passed=False,
                    field_name=missing[0],
                    message=f"Missing required field(s): {', '.join(missing)}.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    rule_code="REQ_FIELDS",
                    severity=ValidationSeverity.ERROR,
                    passed=True,
                    message="All required header fields are present.",
                )
            )

        # 2. Currency format
        if currency:
            if _CURRENCY_RE.fullmatch(currency.strip().upper()):
                issues.append(
                    ValidationIssue(
                        rule_code="FMT_CURRENCY",
                        severity=ValidationSeverity.ERROR,
                        passed=True,
                        field_name="currency",
                        message=f"Currency '{currency.strip().upper()}' is a valid ISO-4217 code.",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        rule_code="FMT_CURRENCY",
                        severity=ValidationSeverity.ERROR,
                        passed=False,
                        field_name="currency",
                        message=f"Currency '{currency}' is not a valid 3-letter ISO-4217 code.",
                    )
                )

        # 3. Non-negative monetary values & quantities
        negatives: list[str] = []
        for fname, fval in (
            ("subtotal", subtotal),
            ("tax_amount", tax_amount),
            ("discount_amount", discount_amount),
            ("total_amount", total_amount),
        ):
            if fval is not None and fval < 0:
                negatives.append(f"{fname}={fval}")
        for idx, item in enumerate(line_items, start=1):
            for lfield, lval in (
                ("quantity", item.quantity),
                ("unit_price", item.unit_price),
                ("line_total", item.line_total),
            ):
                if lval is not None and lval < 0:
                    negatives.append(f"line_{idx}.{lfield}={lval}")
        if negatives:
            issues.append(
                ValidationIssue(
                    rule_code="FMT_NON_NEGATIVE",
                    severity=ValidationSeverity.ERROR,
                    passed=False,
                    field_name="total_amount",
                    message=f"Negative amount(s) detected (possible credit note): {', '.join(negatives)}.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    rule_code="FMT_NON_NEGATIVE",
                    severity=ValidationSeverity.ERROR,
                    passed=True,
                    message="All monetary amounts and quantities are non-negative.",
                )
            )

        # 4. Date parsing & ordering
        parsed_inv_date = _parse_iso_date(invoice_date)
        parsed_due_date = _parse_iso_date(due_date)
        if invoice_date and parsed_inv_date is None:
            issues.append(
                ValidationIssue(
                    rule_code="DATE_VALIDITY",
                    severity=ValidationSeverity.ERROR,
                    passed=False,
                    field_name="invoice_date",
                    message=f"Invalid invoice_date '{invoice_date}'; expected YYYY-MM-DD.",
                )
            )
        elif parsed_inv_date and parsed_inv_date > (ref_today + timedelta(days=1)):
            issues.append(
                ValidationIssue(
                    rule_code="DATE_FUTURE",
                    severity=ValidationSeverity.WARNING,
                    passed=False,
                    field_name="invoice_date",
                    message=f"Invoice date {parsed_inv_date.isoformat()} is in the future.",
                )
            )
        elif parsed_inv_date:
            issues.append(
                ValidationIssue(
                    rule_code="DATE_VALIDITY",
                    severity=ValidationSeverity.ERROR,
                    passed=True,
                    field_name="invoice_date",
                    message=f"Invoice date {parsed_inv_date.isoformat()} is valid.",
                )
            )

        if due_date and parsed_due_date is None:
            issues.append(
                ValidationIssue(
                    rule_code="DATE_DUE_ORDER",
                    severity=ValidationSeverity.ERROR,
                    passed=False,
                    field_name="due_date",
                    message=f"Invalid due_date '{due_date}'; expected YYYY-MM-DD.",
                )
            )
        elif parsed_inv_date and parsed_due_date and parsed_due_date < parsed_inv_date:
            issues.append(
                ValidationIssue(
                    rule_code="DATE_DUE_ORDER",
                    severity=ValidationSeverity.ERROR,
                    passed=False,
                    field_name="due_date",
                    message=f"Due date {parsed_due_date.isoformat()} precedes invoice date {parsed_inv_date.isoformat()}.",
                )
            )

        # 5. Line item arithmetic: abs((qty * unit_price) - line_total) <= tol
        line_math_errors: list[str] = []
        checked_lines = 0
        for idx, item in enumerate(line_items, start=1):
            if (
                item.quantity is not None
                and item.unit_price is not None
                and item.line_total is not None
            ):
                checked_lines += 1
                expected = item.quantity * item.unit_price
                diff = abs(expected - item.line_total)
                if diff > tol:
                    line_math_errors.append(
                        f"Line {idx}: {item.quantity} x {item.unit_price:.2f} = {expected:.2f}, printed {item.line_total:.2f} (diff {diff:.2f} > tol {tol:.2f})"
                    )
        if line_math_errors:
            issues.append(
                ValidationIssue(
                    rule_code="MATH_LINE_ITEMS",
                    severity=ValidationSeverity.ERROR,
                    passed=False,
                    field_name="line_items",
                    message="; ".join(line_math_errors),
                )
            )
        elif checked_lines > 0:
            issues.append(
                ValidationIssue(
                    rule_code="MATH_LINE_ITEMS",
                    severity=ValidationSeverity.ERROR,
                    passed=True,
                    field_name="line_items",
                    message=f"All {checked_lines} priced line item(s) match quantity * unit_price within ±{tol:.2f}.",
                )
            )

        # 6. Line sum vs subtotal (or total if tax=0 and discount=0)
        line_totals = [li.line_total for li in line_items if li.line_total is not None]
        if line_totals:
            line_sum = sum(line_totals)
            line_sum_tol = max(tol, len(line_totals) * tol)
            if subtotal is not None:
                diff = abs(line_sum - subtotal)
                issues.append(
                    ValidationIssue(
                        rule_code="MATH_LINE_SUM",
                        severity=ValidationSeverity.ERROR,
                        passed=diff <= line_sum_tol,
                        field_name="subtotal",
                        message=(
                            f"Sum of line items ({line_sum:.2f}) matches subtotal ({subtotal:.2f}) within ±{line_sum_tol:.2f}."
                            if diff <= line_sum_tol
                            else f"Sum of line items ({line_sum:.2f}) does not match subtotal ({subtotal:.2f}); diff {diff:.2f} > tol {line_sum_tol:.2f}."
                        ),
                    )
                )
            elif (
                total_amount is not None
                and (tax_amount or 0.0) == 0.0
                and (discount_amount or 0.0) == 0.0
            ):
                diff = abs(line_sum - total_amount)
                issues.append(
                    ValidationIssue(
                        rule_code="MATH_LINE_SUM",
                        severity=ValidationSeverity.ERROR,
                        passed=diff <= line_sum_tol,
                        field_name="total_amount",
                        message=(
                            f"Sum of line items ({line_sum:.2f}) matches total ({total_amount:.2f}) within ±{line_sum_tol:.2f}."
                            if diff <= line_sum_tol
                            else f"Sum of line items ({line_sum:.2f}) does not match total ({total_amount:.2f}); diff {diff:.2f} > tol {line_sum_tol:.2f}."
                        ),
                    )
                )

        # 7. Discount bounds check
        if discount_amount is not None and subtotal is not None:
            max_discount = subtotal + (tax_amount or 0.0) + tol
            if discount_amount > max_discount:
                issues.append(
                    ValidationIssue(
                        rule_code="MATH_DISCOUNT_BOUNDS",
                        severity=ValidationSeverity.ERROR,
                        passed=False,
                        field_name="discount_amount",
                        message=f"Discount ({discount_amount:.2f}) exceeds subtotal + tax ({subtotal + (tax_amount or 0.0):.2f}).",
                    )
                )

        # 8. Header grand total formula: abs((subtotal + tax - discount) - total_amount) <= tol
        if total_amount is not None:
            if subtotal is not None:
                tax_val = tax_amount or 0.0
                disc_val = discount_amount or 0.0
                expected_grand = subtotal + tax_val - disc_val
                diff = abs(expected_grand - total_amount)
                issues.append(
                    ValidationIssue(
                        rule_code="MATH_GRAND_TOTAL",
                        severity=ValidationSeverity.ERROR,
                        passed=diff <= tol,
                        field_name="total_amount",
                        message=(
                            f"Grand total check passed: {subtotal:.2f} + {tax_val:.2f} - {disc_val:.2f} = {expected_grand:.2f} ≈ {total_amount:.2f} (tol ±{tol:.2f})."
                            if diff <= tol
                            else f"Grand total mismatch: {subtotal:.2f} + {tax_val:.2f} - {disc_val:.2f} = {expected_grand:.2f}, printed {total_amount:.2f} (diff {diff:.2f} > tol {tol:.2f})."
                        ),
                    )
                )
            elif (tax_amount is not None and tax_amount > 0) or (
                discount_amount is not None and discount_amount > 0
            ):
                issues.append(
                    ValidationIssue(
                        rule_code="MATH_GRAND_TOTAL",
                        severity=ValidationSeverity.ERROR,
                        passed=False,
                        field_name="subtotal",
                        message="Tax or discount is present, but subtotal is missing so grand total cannot be reconciled.",
                    )
                )

        # 9. Quality & uncertainty warnings (never fabricated AI scores)
        if ocr_confidence is not None and ocr_confidence < self.ocr_min_confidence_warning:
            issues.append(
                ValidationIssue(
                    rule_code="QUAL_OCR_CONFIDENCE",
                    severity=ValidationSeverity.WARNING,
                    passed=False,
                    message=f"Tesseract OCR mean word confidence ({ocr_confidence:.1f}%) is below threshold ({self.ocr_min_confidence_warning:.1f}%).",
                )
            )

        if field_warnings:
            warn_fields = ", ".join(sorted({w.field_name for w in field_warnings}))
            issues.append(
                ValidationIssue(
                    rule_code="QUAL_EXTRACTION_WARNINGS",
                    severity=ValidationSeverity.WARNING,
                    passed=False,
                    message=f"Extractor flagged uncertainty on field(s): {warn_fields}.",
                )
            )

        # 10. High-value policy review gate
        if total_amount is not None and total_amount > self.high_value_threshold:
            issues.append(
                ValidationIssue(
                    rule_code="POLICY_HIGH_VALUE",
                    severity=ValidationSeverity.WARNING,
                    passed=False,
                    field_name="total_amount",
                    message=f"Invoice total ({total_amount:.2f}) exceeds review threshold ({self.high_value_threshold:.2f}).",
                )
            )

        # 11. Fuzzy duplicate matches surfaced as warnings requiring human review
        if duplicate_matches:
            for match in duplicate_matches:
                if (
                    match.resolution_status == DuplicateResolution.OPEN
                    and match.match_type.value == "FUZZY_HEURISTIC"
                ):
                    issues.append(
                        ValidationIssue(
                            rule_code="DUP_FUZZY_WARNING",
                            severity=ValidationSeverity.WARNING,
                            passed=False,
                            field_name="invoice_number",
                            message=match.match_reason,
                        )
                    )

        return issues


def determine_automated_status(
    issues: list[ValidationIssue],
    duplicate_matches: list[DuplicateMatchRecord],
) -> InvoiceStatus:
    """Route invoice to an automated pre-review status. Never auto-approves payment."""
    has_exact_open_duplicate = any(
        m.resolution_status == DuplicateResolution.OPEN
        and m.match_type.value in ("EXACT_FILE_HASH", "EXACT_INVOICE_KEY")
        for m in duplicate_matches
    )
    if has_exact_open_duplicate:
        return InvoiceStatus.DUPLICATE_FLAGGED

    if any(i.severity == ValidationSeverity.ERROR and not i.passed for i in issues):
        return InvoiceStatus.VALIDATION_FAILED

    has_fuzzy_open_duplicate = any(
        m.resolution_status == DuplicateResolution.OPEN
        and m.match_type.value == "FUZZY_HEURISTIC"
        for m in duplicate_matches
    )
    if has_fuzzy_open_duplicate or any(
        i.severity == ValidationSeverity.WARNING and not i.passed for i in issues
    ):
        return InvoiceStatus.NEEDS_REVIEW

    return InvoiceStatus.READY_FOR_REVIEW
