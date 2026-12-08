"""PHASE 1 tests: SQLite schema, foreign keys, invoice/line-item/validation CRUD, and append-only audit triggers."""

import sqlite3
from pathlib import Path

import pytest

from src.db.database import get_connection, init_db
from src.db.repository import InvoiceRepository
from src.models.schemas import (
    DuplicateMatchRecord,
    DuplicateMatchType,
    DuplicateResolution,
    FieldWarning,
    InvoiceRecord,
    InvoiceStatus,
    LineItemExtraction,
    ValidationIssue,
    ValidationSeverity,
)


def _sample_record(invoice_number: str = "INV-100") -> InvoiceRecord:
    return InvoiceRecord(
        file_name="sample.pdf",
        file_path="data/uploads/sample.pdf",
        file_hash="abc123",
        mime_type="application/pdf",
        page_count=1,
        supplier_name="Acme Corp",
        supplier_name_normalized="acme",
        invoice_number=invoice_number,
        invoice_number_normalized="INV100",
        invoice_date="2026-11-01",
        currency="USD",
        subtotal=100.0,
        tax_amount=10.0,
        discount_amount=0.0,
        total_amount=110.0,
        extraction_method="pymupdf_text",
        field_warnings=[FieldWarning(field_name="po_number", reason="Missing on document")],
        status=InvoiceStatus.READY_FOR_REVIEW,
        line_items=[
            LineItemExtraction(
                description="Widget", quantity=2.0, unit_price=50.0, line_total=100.0
            )
        ],
        validation_results=[
            ValidationIssue(
                rule_code="MATH_GRAND_TOTAL",
                severity=ValidationSeverity.ERROR,
                passed=True,
                message="Header total matches.",
            )
        ],
    )


def test_schema_foreign_keys_and_invoice_crud(tmp_path: Path):
    db_path = tmp_path / "phase1.db"
    init_db(db_path)

    conn = get_connection(db_path)
    try:
        fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert fk_enabled == 1

        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {
            "invoices",
            "invoice_line_items",
            "validation_results",
            "duplicate_matches",
            "audit_logs",
        } <= tables

        # Foreign key constraint rejects orphan line item
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO invoice_line_items (invoice_id, line_index, description) VALUES (9999, 1, 'Orphan')"
            )
    finally:
        conn.close()

    repo = InvoiceRepository(db_path)
    inv_id = repo.create_invoice(_sample_record())
    loaded = repo.get_invoice(inv_id)

    assert loaded is not None
    assert loaded.supplier_name == "Acme Corp"
    assert len(loaded.line_items) == 1
    assert loaded.line_items[0].line_total == 100.0
    assert len(loaded.validation_results) == 1
    assert loaded.validation_results[0].rule_code == "MATH_GRAND_TOTAL"
    assert loaded.field_warnings[0].field_name == "po_number"

    # Update line items & validation results via repository
    repo.update_invoice_after_edit(
        invoice_id=inv_id,
        updated_fields={"total_amount": 120.0, "tax_amount": 20.0},
        line_items=[
            LineItemExtraction(
                description="Updated Widget", quantity=2.0, unit_price=50.0, line_total=100.0
            ),
            LineItemExtraction(
                description="Setup Fee", quantity=1.0, unit_price=0.0, line_total=0.0
            ),
        ],
        validation_results=[
            ValidationIssue(
                rule_code="MATH_GRAND_TOTAL",
                severity=ValidationSeverity.ERROR,
                passed=True,
                message="Updated total matches.",
            )
        ],
        new_status=InvoiceStatus.READY_FOR_REVIEW,
    )
    reloaded = repo.get_invoice(inv_id)
    assert reloaded is not None
    assert reloaded.total_amount == 120.0
    assert len(reloaded.line_items) == 2
    assert reloaded.line_items[0].description == "Updated Widget"

    # List & Pandas DataFrame exports
    assert len(repo.list_invoices(InvoiceStatus.READY_FOR_REVIEW)) == 1
    assert len(repo.list_invoices(InvoiceStatus.APPROVED)) == 0
    inv_df = repo.get_invoices_dataframe()
    lines_df = repo.get_line_items_dataframe()
    assert len(inv_df) == 1
    assert len(lines_df) == 2


def test_append_only_audit_log_triggers_and_lifecycle_events(tmp_path: Path):
    db_path = tmp_path / "phase1_audit.db"
    init_db(db_path)
    repo = InvoiceRepository(db_path)

    inv_id = repo.create_invoice(_sample_record())
    inv2_id = repo.create_invoice(_sample_record("INV-200"))
    events = [
        ("UPLOADED", "system", {"file": "sample.pdf"}),
        ("EXTRACTED", "system", {"model": "gemini-3.5-flash-lite"}),
        ("VALIDATED", "system", {"status": "READY_FOR_REVIEW"}),
        ("DUPLICATE_DETECTED", "system", {"matched_invoice_id": inv2_id}),
        ("EDITED", "alice", {"changes": {"total_amount": {"before": 110.0, "after": 120.0}}}),
        ("APPROVED", "alice", {"notes": "Matched PO"}),
        ("REJECTED", "bob", {"notes": "Superseded"}),
    ]
    log_ids = [
        repo.append_audit_log(inv_id, action, actor, details)
        for action, actor, details in events
    ]
    repo.append_audit_log(inv2_id, "UPLOADED", "system", {"file": "other.pdf"})

    stored_logs = repo.get_audit_logs(inv_id)
    assert len(stored_logs) == 7
    assert {l.action for l in stored_logs} == {
        "UPLOADED",
        "EXTRACTED",
        "VALIDATED",
        "DUPLICATE_DETECTED",
        "EDITED",
        "APPROVED",
        "REJECTED",
    }

    all_logs = repo.get_audit_logs(None)
    assert len(all_logs) == 8
    assert len(repo.get_audit_logs(inv2_id)) == 1

    conn = get_connection(db_path)
    try:
        for lid in log_ids:
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute(
                    "UPDATE audit_logs SET action = 'TAMPERED' WHERE id = ?", (lid,)
                )
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute("DELETE FROM audit_logs WHERE id = ?", (lid,))
    finally:
        conn.close()


def test_self_referential_duplicate_match_blocked_and_summary_counts(tmp_path: Path):
    db_path = tmp_path / "dup_checks.db"
    init_db(db_path)
    repo = InvoiceRepository(db_path)

    inv1 = repo.create_invoice(_sample_record("INV-1"))
    inv2 = repo.create_invoice(_sample_record("INV-2"))

    # DB CHECK constraint blocks self-match
    conn = get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO duplicate_matches (
                    invoice_id, matched_invoice_id, match_type, similarity_score,
                    match_reason, resolution_status, created_at
                ) VALUES (?, ?, 'EXACT_FILE_HASH', 1.0, 'self', 'OPEN', '2026-12-07T00:00:00')
                """,
                (inv1, inv1),
            )
    finally:
        conn.close()

    # Repository guard rejects self-match
    bad_rec = _sample_record("INV-3")
    bad_rec.duplicate_matches = [
        DuplicateMatchRecord(
            matched_invoice_id=3,
            match_type=DuplicateMatchType.EXACT_FILE_HASH,
            similarity_score=1.0,
            match_reason="self",
        )
    ]
    with pytest.raises(ValueError, match="cannot match itself"):
        repo.create_invoice(bad_rec)

    # Valid confirmed duplicate rejected invoice counts toward confirmed_duplicate_invoices
    dup_rec = _sample_record("INV-1-DUP")
    dup_rec.status = InvoiceStatus.REJECTED
    dup_rec.duplicate_matches = [
        DuplicateMatchRecord(
            matched_invoice_id=inv1,
            match_type=DuplicateMatchType.EXACT_FILE_HASH,
            similarity_score=1.0,
            match_reason=f"Matches #{inv1}",
            resolution_status=DuplicateResolution.CONFIRMED_DUPLICATE,
        )
    ]
    repo.create_invoice(dup_rec)

    open_rec = _sample_record("INV-2-DUP")
    open_rec.status = InvoiceStatus.DUPLICATE_FLAGGED
    open_rec.duplicate_matches = [
        DuplicateMatchRecord(
            matched_invoice_id=inv2,
            match_type=DuplicateMatchType.EXACT_INVOICE_KEY,
            similarity_score=1.0,
            match_reason=f"Matches #{inv2}",
            resolution_status=DuplicateResolution.OPEN,
        )
    ]
    repo.create_invoice(open_rec)

    counts = repo.get_duplicate_summary_counts()
    assert counts["open_duplicate_invoices"] == 1
    assert counts["confirmed_duplicate_invoices"] == 1
    assert counts["total_flagged_invoices"] == 2
