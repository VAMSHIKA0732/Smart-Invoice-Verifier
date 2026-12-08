"""PHASE 2 tests: End-to-end pipeline, human review edits, re-validation, explicit approval/rejection, and audit diffs."""

from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from config import load_settings
from src.db.database import init_db
from src.db.repository import InvoiceRepository
from src.models.schemas import (
    DuplicateMatchType,
    DuplicateResolution,
    InvoiceExtractionSchema,
    InvoiceStatus,
    LineItemExtraction,
)
from src.services.ai_extractor import GeminiInvoiceExtractor
from src.services.pipeline import InvoicePipeline
from src.services.review_service import ReviewActionError, ReviewService
from src.services.validator import InvoiceValidator


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), text)
    data = doc.tobytes()
    doc.close()
    return data


def _build_test_pipeline(
    tmp_path: Path, payloads: list[InvoiceExtractionSchema], api_key: str = "dummy"
):
    settings = load_settings(data_dir=tmp_path / "data")
    init_db(settings.db_path)
    repo = InvoiceRepository(settings.db_path)

    idx = {"i": 0}

    class FakeModels:
        def generate_content(self, **kwargs):
            payload = payloads[idx["i"]]
            idx["i"] += 1
            return SimpleNamespace(text=payload.model_dump_json(), parsed=None)

    extractor = GeminiInvoiceExtractor(
        api_key=api_key,
        client=SimpleNamespace(models=FakeModels()) if api_key else None,
        max_retries=1,
    )
    pipeline = InvoicePipeline(settings=settings, repository=repo, extractor=extractor)
    review_service = ReviewService(
        repository=repo,
        validator=InvoiceValidator(rounding_tolerance=settings.rounding_tolerance),
    )
    return pipeline, review_service, repo


def test_pipeline_never_auto_approves_or_rejects_and_requires_explicit_human_decision(
    tmp_path: Path,
):
    valid_schema = InvoiceExtractionSchema(
        supplier_name="Acme Cloud Services, Inc.",
        invoice_number="INV-2026-1001",
        invoice_date="2026-11-10",
        due_date="2026-12-10",
        currency="USD",
        subtotal=1500.0,
        tax_amount=120.0,
        discount_amount=0.0,
        total_amount=1620.0,
        line_items=[
            LineItemExtraction(
                description="Cloud Cluster",
                quantity=2.0,
                unit_price=750.0,
                line_total=1500.0,
            )
        ],
    )
    pipeline, review, repo = _build_test_pipeline(tmp_path, [valid_schema, valid_schema])

    pdf_bytes = _make_pdf_bytes(
        "Acme Cloud Services, Inc. Invoice INV-2026-1001 Date 2026-11-10 Total USD 1620.00"
    )
    first = pipeline.process_upload(
        filename="acme_1.pdf", content=pdf_bytes, mime_type="application/pdf"
    )
    assert first.status == InvoiceStatus.READY_FOR_REVIEW
    assert first.status not in (InvoiceStatus.APPROVED, InvoiceStatus.REJECTED)
    assert first.reviewed_by is None
    assert first.reviewed_at is None

    # Non-terminal or empty actor decisions must fail
    with pytest.raises(ReviewActionError, match="APPROVED or REJECTED"):
        review.submit_decision(
            invoice_id=first.id,
            decision=InvoiceStatus.READY_FOR_REVIEW,
            actor="finance.reviewer",
        )
    with pytest.raises(ReviewActionError, match="Reviewer name"):
        review.submit_decision(
            invoice_id=first.id,
            decision=InvoiceStatus.APPROVED,
            actor="   ",
        )

    # Explicit human approval records reviewer identity, notes, timestamp, and audit log
    approved = review.submit_decision(
        invoice_id=first.id,
        decision=InvoiceStatus.APPROVED,
        actor="finance.reviewer",
        reviewer_notes="Verified against PO-8821",
    )
    assert approved.status == InvoiceStatus.APPROVED
    assert approved.reviewed_by == "finance.reviewer"
    assert approved.reviewer_notes == "Verified against PO-8821"
    assert approved.reviewed_at is not None

    # Re-upload identical file -> Tier 1 exact hash duplicate (not auto-rejected)
    dup = pipeline.process_upload(
        filename="acme_copy.pdf", content=pdf_bytes, mime_type="application/pdf"
    )
    assert dup.status == InvoiceStatus.DUPLICATE_FLAGGED
    assert dup.status not in (InvoiceStatus.APPROVED, InvoiceStatus.REJECTED)
    assert dup.duplicate_matches[0].match_type == DuplicateMatchType.EXACT_FILE_HASH

    # Approving an open duplicate without justification note must fail
    with pytest.raises(ReviewActionError, match="justification"):
        review.submit_decision(
            invoice_id=dup.id,
            decision=InvoiceStatus.APPROVED,
            actor="finance.reviewer",
            reviewer_notes="",
        )

    # Confirming duplicate explicitly marks it REJECTED and logs audit trail
    resolved = review.resolve_duplicate_match(
        invoice_id=dup.id,
        match_id=dup.duplicate_matches[0].id,
        resolution=DuplicateResolution.CONFIRMED_DUPLICATE,
        actor="finance.reviewer",
        notes="Same PDF uploaded twice.",
    )
    assert resolved.status == InvoiceStatus.REJECTED
    assert resolved.reviewed_by == "finance.reviewer"
    assert f"invoice #{first.id}" in (resolved.reviewer_notes or "")
    assert f"match record #{dup.duplicate_matches[0].id}" in (resolved.reviewer_notes or "")

    # Mismatched match_id belonging to another invoice must fail
    with pytest.raises(ReviewActionError, match="does not belong"):
        review.resolve_duplicate_match(
            invoice_id=first.id,
            match_id=dup.duplicate_matches[0].id,
            resolution=DuplicateResolution.CONFIRMED_DUPLICATE,
            actor="finance.reviewer",
        )

    logs = repo.get_audit_logs(dup.id)
    dup_conf = [l for l in logs if l.action == "DUPLICATE_CONFIRMED"][0]
    assert dup_conf.details["matched_invoice_id"] == first.id
    actions = {l.action for l in logs}
    assert {
        "UPLOADED",
        "EXTRACTED",
        "VALIDATED",
        "DUPLICATE_DETECTED",
        "DUPLICATE_CONFIRMED",
    } <= actions


def test_human_edits_to_fields_and_line_items_revalidate_and_log_before_after_diff(
    tmp_path: Path,
):
    bad_schema = InvoiceExtractionSchema(
        supplier_name="Initech Corp",
        invoice_number="INI-778",
        invoice_date="2026-11-18",
        currency="USD",
        subtotal=850.0,
        tax_amount=85.0,
        discount_amount=0.0,
        total_amount=999.0,  # mismatch
        line_items=[
            LineItemExtraction(
                description="License", quantity=1.0, unit_price=800.0, line_total=850.0
            )
        ],
    )
    pipeline, review, repo = _build_test_pipeline(tmp_path, [bad_schema])
    pdf_bytes = _make_pdf_bytes(
        "Initech Corp Invoice INI-778 Date 2026-11-18 Subtotal 850 Tax 85 Total 999 USD"
    )

    rec = pipeline.process_upload(
        filename="initech.pdf", content=pdf_bytes, mime_type="application/pdf"
    )
    assert rec.status == InvoiceStatus.VALIDATION_FAILED

    corrected_lines = [
        LineItemExtraction(
            description="License", quantity=1.0, unit_price=850.0, line_total=850.0
        )
    ]
    edited = review.save_human_edits(
        invoice_id=rec.id,
        updated_fields={"total_amount": 935.0},
        line_items=corrected_lines,
        actor="alice",
    )
    assert edited.status == InvoiceStatus.READY_FOR_REVIEW
    assert edited.total_amount == 935.0
    assert edited.line_items[0].unit_price == 850.0

    edit_logs = [l for l in repo.get_audit_logs(rec.id) if l.action == "EDITED"]
    assert len(edit_logs) == 1
    assert edit_logs[0].actor == "alice"
    assert edit_logs[0].details["changes"]["total_amount"] == {
        "before": 999.0,
        "after": 935.0,
    }
    assert edit_logs[0].details["changes"]["line_items"]["before"][0]["unit_price"] == 800.0
    assert edit_logs[0].details["changes"]["line_items"]["after"][0]["unit_price"] == 850.0

    # Explicit human rejection is also logged with reviewer identity and notes
    rejected = review.submit_decision(
        invoice_id=rec.id,
        decision=InvoiceStatus.REJECTED,
        actor="alice",
        reviewer_notes="Vendor cancelled invoice.",
    )
    assert rejected.status == InvoiceStatus.REJECTED
    assert any(l.action == "REJECTED" and l.actor == "alice" for l in repo.get_audit_logs(rec.id))


def test_missing_api_key_persists_extraction_failed_safely(tmp_path: Path):
    pipeline, _, repo = _build_test_pipeline(tmp_path, [], api_key="")
    pdf_bytes = _make_pdf_bytes(
        "Northwind Invoice NW-10 Date 2026-11-01 Total 100.00 USD Address Line"
    )
    rec = pipeline.process_upload(
        filename="nw.pdf", content=pdf_bytes, mime_type="application/pdf"
    )
    assert rec.status == InvoiceStatus.EXTRACTION_FAILED
    assert any("GEMINI_API_KEY" in note for note in rec.extraction_notes)
    assert any(l.action == "EXTRACTION_FAILED" for l in repo.get_audit_logs(rec.id))
