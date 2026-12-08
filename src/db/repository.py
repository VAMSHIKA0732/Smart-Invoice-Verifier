"""SQLite repository for invoices, line items, validations, duplicates, and append-only audit logs."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from src.db.database import db_session
from src.models.schemas import (
    AuditEventRecord,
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


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class InvoiceRepository:
    """Data access layer backed by SQLite."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def create_invoice(self, record: InvoiceRecord) -> int:
        """Persist a new invoice along with line items, validation results, and duplicate matches."""
        now = utc_now_iso()
        with db_session(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO invoices (
                    file_name, file_path, file_hash, mime_type, page_count,
                    supplier_name, supplier_name_normalized, supplier_tax_id, supplier_address,
                    invoice_number, invoice_number_normalized, po_number,
                    invoice_date, due_date, currency,
                    subtotal, tax_amount, discount_amount, total_amount,
                    extraction_method, raw_text, ai_raw_json, ocr_confidence,
                    field_warnings_json, extraction_notes_json, page_image_paths_json,
                    status, reviewer_notes, reviewed_by, reviewed_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.file_name,
                    record.file_path,
                    record.file_hash,
                    record.mime_type,
                    record.page_count,
                    record.supplier_name,
                    record.supplier_name_normalized,
                    record.supplier_tax_id,
                    record.supplier_address,
                    record.invoice_number,
                    record.invoice_number_normalized,
                    record.po_number,
                    record.invoice_date,
                    record.due_date,
                    record.currency,
                    record.subtotal,
                    record.tax_amount,
                    record.discount_amount,
                    record.total_amount,
                    record.extraction_method,
                    record.raw_text,
                    record.ai_raw_json,
                    record.ocr_confidence,
                    json.dumps([w.model_dump() for w in record.field_warnings]),
                    json.dumps(record.extraction_notes),
                    json.dumps(record.page_image_paths),
                    record.status.value,
                    record.reviewer_notes,
                    record.reviewed_by,
                    record.reviewed_at,
                    now,
                    now,
                ),
            )
            invoice_id = int(cur.lastrowid)

            self._insert_line_items(conn, invoice_id, record.line_items)
            self._insert_validation_results(conn, invoice_id, record.validation_results, now)
            self._insert_duplicate_matches(conn, invoice_id, record.duplicate_matches, now)
            return invoice_id

    @staticmethod
    def _insert_line_items(
        conn: Any, invoice_id: int, items: list[LineItemExtraction]
    ) -> None:
        for idx, item in enumerate(items, start=1):
            conn.execute(
                """
                INSERT INTO invoice_line_items (
                    invoice_id, line_index, description, quantity, unit_price, tax_rate, line_total
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    idx,
                    item.description,
                    item.quantity,
                    item.unit_price,
                    item.tax_rate,
                    item.line_total,
                ),
            )

    @staticmethod
    def _insert_validation_results(
        conn: Any, invoice_id: int, issues: list[ValidationIssue], created_at: str
    ) -> None:
        for issue in issues:
            conn.execute(
                """
                INSERT INTO validation_results (
                    invoice_id, rule_code, severity, passed, field_name, message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    issue.rule_code,
                    issue.severity.value,
                    1 if issue.passed else 0,
                    issue.field_name,
                    issue.message,
                    created_at,
                ),
            )

    @staticmethod
    def _insert_duplicate_matches(
        conn: Any, invoice_id: int, matches: list[DuplicateMatchRecord], created_at: str
    ) -> None:
        for match in matches:
            if match.matched_invoice_id == invoice_id:
                raise ValueError(
                    f"Invalid self-referential duplicate match for invoice #{invoice_id}."
                )
            conn.execute(
                """
                INSERT INTO duplicate_matches (
                    invoice_id, matched_invoice_id, match_type, similarity_score,
                    match_reason, resolution_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    match.matched_invoice_id,
                    match.match_type.value,
                    match.similarity_score,
                    match.match_reason,
                    match.resolution_status.value,
                    created_at,
                ),
            )

    def get_invoice(self, invoice_id: int) -> Optional[InvoiceRecord]:
        """Fetch full invoice aggregate by ID."""
        with db_session(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM invoices WHERE id = ?", (invoice_id,)
            ).fetchone()
            if row is None:
                return None

            line_rows = conn.execute(
                "SELECT * FROM invoice_line_items WHERE invoice_id = ? ORDER BY line_index ASC",
                (invoice_id,),
            ).fetchall()
            val_rows = conn.execute(
                "SELECT * FROM validation_results WHERE invoice_id = ? ORDER BY id ASC",
                (invoice_id,),
            ).fetchall()
            dup_rows = conn.execute(
                """
                SELECT dm.*, inv.invoice_number AS matched_invoice_number,
                       inv.supplier_name AS matched_supplier_name,
                       inv.invoice_date AS matched_invoice_date,
                       inv.total_amount AS matched_total_amount,
                       inv.status AS matched_status
                FROM duplicate_matches dm
                JOIN invoices inv ON dm.matched_invoice_id = inv.id
                WHERE dm.invoice_id = ?
                ORDER BY dm.similarity_score DESC, dm.id ASC
                """,
                (invoice_id,),
            ).fetchall()

            return self._row_to_invoice(row, line_rows, val_rows, dup_rows)

    def list_invoices(self, status: Optional[InvoiceStatus] = None) -> list[InvoiceRecord]:
        """List invoices ordered newest first."""
        with db_session(self.db_path) as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM invoices WHERE status = ? ORDER BY id DESC",
                    (status.value,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM invoices ORDER BY id DESC").fetchall()

            return [self._row_to_invoice(r, [], [], []) for r in rows]

    def find_candidate_invoices_for_duplicate_check(
        self, exclude_invoice_id: Optional[int] = None
    ) -> list[InvoiceRecord]:
        """Return existing invoices eligible for duplicate comparison."""
        with db_session(self.db_path) as conn:
            if exclude_invoice_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM invoices
                    WHERE id != ? AND status != ?
                    ORDER BY id ASC
                    """,
                    (exclude_invoice_id, InvoiceStatus.REJECTED.value),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM invoices WHERE status != ? ORDER BY id ASC",
                    (InvoiceStatus.REJECTED.value,),
                ).fetchall()

            return [self._row_to_invoice(r, [], [], []) for r in rows]

    def update_invoice_after_edit(
        self,
        invoice_id: int,
        updated_fields: dict[str, Any],
        line_items: list[LineItemExtraction],
        validation_results: list[ValidationIssue],
        new_status: InvoiceStatus,
    ) -> None:
        """Update editable invoice fields, replace line items and validation results."""
        allowed_cols = {
            "supplier_name",
            "supplier_name_normalized",
            "supplier_tax_id",
            "supplier_address",
            "invoice_number",
            "invoice_number_normalized",
            "po_number",
            "invoice_date",
            "due_date",
            "currency",
            "subtotal",
            "tax_amount",
            "discount_amount",
            "total_amount",
        }
        filtered = {k: v for k, v in updated_fields.items() if k in allowed_cols}
        now = utc_now_iso()
        filtered["status"] = new_status.value
        filtered["updated_at"] = now

        assignments = ", ".join(f"{col} = ?" for col in filtered)
        values = list(filtered.values()) + [invoice_id]

        with db_session(self.db_path) as conn:
            conn.execute(f"UPDATE invoices SET {assignments} WHERE id = ?", values)
            conn.execute("DELETE FROM invoice_line_items WHERE invoice_id = ?", (invoice_id,))
            conn.execute("DELETE FROM validation_results WHERE invoice_id = ?", (invoice_id,))
            self._insert_line_items(conn, invoice_id, line_items)
            self._insert_validation_results(conn, invoice_id, validation_results, now)

    def update_review_decision(
        self,
        invoice_id: int,
        new_status: InvoiceStatus,
        reviewed_by: str,
        reviewer_notes: Optional[str],
    ) -> None:
        """Persist explicit human reviewer decision."""
        now = utc_now_iso()
        with db_session(self.db_path) as conn:
            conn.execute(
                """
                UPDATE invoices
                SET status = ?, reviewed_by = ?, reviewer_notes = ?, reviewed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status.value, reviewed_by, reviewer_notes, now, now, invoice_id),
            )

    def update_duplicate_resolution(
        self, match_id: int, resolution: DuplicateResolution
    ) -> None:
        """Update human resolution status on a duplicate match row."""
        with db_session(self.db_path) as conn:
            conn.execute(
                "UPDATE duplicate_matches SET resolution_status = ? WHERE id = ?",
                (resolution.value, match_id),
            )

    def append_audit_log(
        self,
        invoice_id: int,
        action: str,
        actor: str,
        details: Optional[dict[str, Any]] = None,
    ) -> int:
        """Append an immutable entry to audit_logs (never updated or deleted)."""
        now = utc_now_iso()
        with db_session(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_logs (invoice_id, action, actor, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (invoice_id, action, actor, json.dumps(details or {}), now),
            )
            return int(cur.lastrowid)

    def get_audit_logs(self, invoice_id: Optional[int] = None) -> list[AuditEventRecord]:
        """Retrieve append-only audit log entries, newest first."""
        with db_session(self.db_path) as conn:
            if invoice_id is not None:
                rows = conn.execute(
                    "SELECT * FROM audit_logs WHERE invoice_id = ? ORDER BY id DESC",
                    (invoice_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC").fetchall()

            return [
                AuditEventRecord(
                    id=int(r["id"]),
                    invoice_id=int(r["invoice_id"]),
                    action=r["action"],
                    actor=r["actor"],
                    details=json.loads(r["details_json"] or "{}"),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def get_duplicate_summary_counts(self) -> dict[str, int]:
        """Return open vs confirmed duplicate invoice counts for dashboard KPIs."""
        with db_session(self.db_path) as conn:
            open_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM invoices WHERE status = ?",
                    (InvoiceStatus.DUPLICATE_FLAGGED.value,),
                ).fetchone()[0]
            )
            confirmed_count = int(
                conn.execute(
                    """
                    SELECT COUNT(DISTINCT invoice_id)
                    FROM duplicate_matches
                    WHERE resolution_status = ?
                    """,
                    (DuplicateResolution.CONFIRMED_DUPLICATE.value,),
                ).fetchone()[0]
            )
            total_flagged = int(
                conn.execute(
                    "SELECT COUNT(DISTINCT invoice_id) FROM duplicate_matches"
                ).fetchone()[0]
            )
        return {
            "open_duplicate_invoices": open_count,
            "confirmed_duplicate_invoices": confirmed_count,
            "total_flagged_invoices": total_flagged,
        }

    def get_invoices_dataframe(self) -> pd.DataFrame:
        """Return invoice summary table as a Pandas DataFrame for dashboard & export."""
        with db_session(self.db_path) as conn:
            return pd.read_sql_query(
                """
                SELECT
                    id, file_name, supplier_name, supplier_tax_id,
                    invoice_number, po_number, invoice_date, due_date,
                    currency, subtotal, tax_amount, discount_amount, total_amount,
                    extraction_method, ocr_confidence, status,
                    reviewed_by, reviewer_notes, reviewed_at, created_at, updated_at
                FROM invoices
                ORDER BY id DESC
                """,
                conn,
            )

    def get_line_items_dataframe(self) -> pd.DataFrame:
        """Return invoice line items joined with invoice header fields as a Pandas DataFrame."""
        with db_session(self.db_path) as conn:
            return pd.read_sql_query(
                """
                SELECT
                    i.id AS invoice_id,
                    i.invoice_number,
                    i.supplier_name,
                    i.invoice_date,
                    i.currency,
                    i.status,
                    li.line_index,
                    li.description,
                    li.quantity,
                    li.unit_price,
                    li.tax_rate,
                    li.line_total
                FROM invoice_line_items li
                JOIN invoices i ON li.invoice_id = i.id
                ORDER BY i.id DESC, li.line_index ASC
                """,
                conn,
            )

    @staticmethod
    def _row_to_invoice(
        row: Any, line_rows: list[Any], val_rows: list[Any], dup_rows: list[Any]
    ) -> InvoiceRecord:
        raw_warnings = json.loads(row["field_warnings_json"] or "[]")
        field_warnings = [FieldWarning(**w) for w in raw_warnings]
        extraction_notes = json.loads(row["extraction_notes_json"] or "[]")
        page_images = json.loads(row["page_image_paths_json"] or "[]")

        line_items = [
            LineItemExtraction(
                description=lr["description"],
                quantity=lr["quantity"],
                unit_price=lr["unit_price"],
                tax_rate=lr["tax_rate"],
                line_total=lr["line_total"],
            )
            for lr in line_rows
        ]
        validation_results = [
            ValidationIssue(
                rule_code=vr["rule_code"],
                severity=ValidationSeverity(vr["severity"]),
                passed=bool(vr["passed"]),
                field_name=vr["field_name"],
                message=vr["message"],
            )
            for vr in val_rows
        ]
        duplicate_matches = [
            DuplicateMatchRecord(
                id=int(dr["id"]),
                invoice_id=int(dr["invoice_id"]),
                matched_invoice_id=int(dr["matched_invoice_id"]),
                matched_invoice_number=dr["matched_invoice_number"],
                matched_supplier_name=dr["matched_supplier_name"],
                matched_invoice_date=dr["matched_invoice_date"],
                matched_total_amount=dr["matched_total_amount"],
                matched_status=dr["matched_status"],
                match_type=DuplicateMatchType(dr["match_type"]),
                similarity_score=float(dr["similarity_score"]),
                match_reason=dr["match_reason"],
                resolution_status=DuplicateResolution(dr["resolution_status"]),
                created_at=dr["created_at"],
            )
            for dr in dup_rows
        ]

        return InvoiceRecord(
            id=int(row["id"]),
            file_name=row["file_name"],
            file_path=row["file_path"],
            file_hash=row["file_hash"],
            mime_type=row["mime_type"],
            page_count=int(row["page_count"]),
            supplier_name=row["supplier_name"],
            supplier_name_normalized=row["supplier_name_normalized"],
            supplier_tax_id=row["supplier_tax_id"],
            supplier_address=row["supplier_address"],
            invoice_number=row["invoice_number"],
            invoice_number_normalized=row["invoice_number_normalized"],
            po_number=row["po_number"],
            invoice_date=row["invoice_date"],
            due_date=row["due_date"],
            currency=row["currency"],
            subtotal=row["subtotal"],
            tax_amount=row["tax_amount"],
            discount_amount=row["discount_amount"],
            total_amount=row["total_amount"],
            extraction_method=row["extraction_method"],
            raw_text=row["raw_text"],
            ai_raw_json=row["ai_raw_json"],
            ocr_confidence=row["ocr_confidence"],
            field_warnings=field_warnings,
            extraction_notes=extraction_notes,
            page_image_paths=page_images,
            status=InvoiceStatus(row["status"]),
            reviewer_notes=row["reviewer_notes"],
            reviewed_by=row["reviewed_by"],
            reviewed_at=row["reviewed_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            line_items=line_items,
            validation_results=validation_results,
            duplicate_matches=duplicate_matches,
        )
