"""Human review service: edits, re-validation, duplicate resolution, and explicit approval."""

from __future__ import annotations

from typing import Any

from src.db.repository import InvoiceRepository
from src.models.schemas import (
    DuplicateResolution,
    InvoiceRecord,
    InvoiceStatus,
    LineItemExtraction,
)
from src.services.validator import InvoiceValidator, determine_automated_status
from src.utils.normalization import (
    normalize_currency,
    normalize_invoice_number,
    normalize_supplier_name,
)


class ReviewActionError(ValueError):
    """Raised when a human review action violates workflow or justification rules."""


_EDITABLE_HEADER_FIELDS = (
    "supplier_name",
    "supplier_tax_id",
    "supplier_address",
    "invoice_number",
    "po_number",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax_amount",
    "discount_amount",
    "total_amount",
)


class ReviewService:
    """Manages human-in-the-loop edits, duplicate resolutions, and explicit approvals."""

    def __init__(self, repository: InvoiceRepository, validator: InvoiceValidator) -> None:
        self.repo = repository
        self.validator = validator

    def save_human_edits(
        self,
        *,
        invoice_id: int,
        updated_fields: dict[str, Any],
        line_items: list[LineItemExtraction],
        actor: str,
    ) -> InvoiceRecord:
        """Persist reviewer field edits, re-run deterministic validation, and append audit diff."""
        reviewer = actor.strip()
        if not reviewer:
            raise ReviewActionError("Reviewer name/identifier is required to save edits.")

        existing = self.repo.get_invoice(invoice_id)
        if existing is None:
            raise ReviewActionError(f"Invoice #{invoice_id} not found.")

        payload: dict[str, Any] = {}
        diff: dict[str, dict[str, Any]] = {}
        for field in _EDITABLE_HEADER_FIELDS:
            if field in updated_fields:
                new_val = updated_fields[field]
                if field == "currency":
                    new_val = normalize_currency(new_val)
                old_val = getattr(existing, field)
                payload[field] = new_val
                if old_val != new_val:
                    diff[field] = {"before": old_val, "after": new_val}

        if line_items != existing.line_items:
            diff["line_items"] = {
                "before": [li.model_dump() for li in existing.line_items],
                "after": [li.model_dump() for li in line_items],
            }

        eff_supplier = payload.get("supplier_name", existing.supplier_name)
        eff_inv_num = payload.get("invoice_number", existing.invoice_number)
        payload["supplier_name_normalized"] = normalize_supplier_name(eff_supplier)
        payload["invoice_number_normalized"] = normalize_invoice_number(eff_inv_num)

        issues = self.validator.validate(
            supplier_name=eff_supplier,
            invoice_number=eff_inv_num,
            invoice_date=payload.get("invoice_date", existing.invoice_date),
            due_date=payload.get("due_date", existing.due_date),
            currency=payload.get("currency", existing.currency),
            subtotal=payload.get("subtotal", existing.subtotal),
            tax_amount=payload.get("tax_amount", existing.tax_amount),
            discount_amount=payload.get("discount_amount", existing.discount_amount),
            total_amount=payload.get("total_amount", existing.total_amount),
            line_items=line_items,
            ocr_confidence=existing.ocr_confidence,
            field_warnings=existing.field_warnings,
            duplicate_matches=existing.duplicate_matches,
        )

        new_status = determine_automated_status(issues, existing.duplicate_matches)
        self.repo.update_invoice_after_edit(
            invoice_id=invoice_id,
            updated_fields=payload,
            line_items=line_items,
            validation_results=issues,
            new_status=new_status,
        )
        self.repo.append_audit_log(
            invoice_id,
            "EDITED",
            reviewer,
            {"changes": diff, "revalidated_status": new_status.value},
        )

        updated = self.repo.get_invoice(invoice_id)
        assert updated is not None
        return updated

    def resolve_duplicate_match(
        self,
        *,
        invoice_id: int,
        match_id: int,
        resolution: DuplicateResolution,
        actor: str,
        notes: str = "",
    ) -> InvoiceRecord:
        """Mark a suspected duplicate match as FALSE_POSITIVE or CONFIRMED_DUPLICATE."""
        reviewer = actor.strip()
        if not reviewer:
            raise ReviewActionError("Reviewer name/identifier is required.")

        existing = self.repo.get_invoice(invoice_id)
        if existing is None:
            raise ReviewActionError(f"Invoice #{invoice_id} not found.")

        target_match = next(
            (m for m in existing.duplicate_matches if m.id == match_id), None
        )
        if target_match is None:
            raise ReviewActionError(
                f"Duplicate match #{match_id} does not belong to invoice #{invoice_id}."
            )
        if target_match.matched_invoice_id == invoice_id:
            raise ReviewActionError(
                f"Invalid self-referential duplicate match #{match_id} on invoice #{invoice_id}."
            )

        self.repo.update_duplicate_resolution(match_id, resolution)
        refreshed = self.repo.get_invoice(invoice_id)
        assert refreshed is not None

        if resolution == DuplicateResolution.CONFIRMED_DUPLICATE:
            final_note = (
                notes.strip()
                or f"Confirmed duplicate of invoice #{target_match.matched_invoice_id} (match record #{match_id})."
            )
            self.repo.update_review_decision(
                invoice_id, InvoiceStatus.REJECTED, reviewer, final_note
            )
            self.repo.append_audit_log(
                invoice_id,
                "DUPLICATE_CONFIRMED",
                reviewer,
                {
                    "match_id": match_id,
                    "matched_invoice_id": target_match.matched_invoice_id,
                    "notes": final_note,
                },
            )
        else:
            new_status = determine_automated_status(
                refreshed.validation_results, refreshed.duplicate_matches
            )
            self.repo.update_invoice_after_edit(
                invoice_id=invoice_id,
                updated_fields={},
                line_items=refreshed.line_items,
                validation_results=refreshed.validation_results,
                new_status=new_status,
            )
            self.repo.append_audit_log(
                invoice_id,
                "DUPLICATE_DISMISSED",
                reviewer,
                {
                    "match_id": match_id,
                    "matched_invoice_id": target_match.matched_invoice_id,
                    "notes": notes.strip(),
                    "new_status": new_status.value,
                },
            )

        out = self.repo.get_invoice(invoice_id)
        assert out is not None
        return out

    def submit_decision(
        self,
        *,
        invoice_id: int,
        decision: InvoiceStatus,
        actor: str,
        reviewer_notes: str = "",
    ) -> InvoiceRecord:
        """Explicit human approval or rejection. Never invoked automatically."""
        if decision not in (InvoiceStatus.APPROVED, InvoiceStatus.REJECTED):
            raise ReviewActionError(
                "Human review decision must be APPROVED or REJECTED."
            )
        reviewer = actor.strip()
        if not reviewer:
            raise ReviewActionError("Reviewer name/identifier is required.")

        existing = self.repo.get_invoice(invoice_id)
        if existing is None:
            raise ReviewActionError(f"Invoice #{invoice_id} not found.")

        notes_clean = reviewer_notes.strip()
        has_open_dup = any(
            m.resolution_status == DuplicateResolution.OPEN
            for m in existing.duplicate_matches
        )
        has_errors = any(
            not issue.passed and issue.severity.value == "ERROR"
            for issue in existing.validation_results
        )

        if decision == InvoiceStatus.APPROVED and (has_open_dup or has_errors) and not notes_clean:
            raise ReviewActionError(
                "Approving an invoice with validation errors or open duplicate alerts requires an explicit justification note."
            )

        self.repo.update_review_decision(
            invoice_id=invoice_id,
            new_status=decision,
            reviewed_by=reviewer,
            reviewer_notes=notes_clean or None,
        )
        self.repo.append_audit_log(
            invoice_id,
            decision.value,
            reviewer,
            {
                "previous_status": existing.status.value,
                "reviewer_notes": notes_clean,
                "override": has_open_dup or has_errors,
            },
        )

        out = self.repo.get_invoice(invoice_id)
        assert out is not None
        return out
