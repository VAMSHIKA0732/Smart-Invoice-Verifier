"""Side-by-side human review queue UI with source preview, editable fields, and audit-logged decisions."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st

from src.db.repository import InvoiceRepository
from src.models.schemas import (
    DuplicateResolution,
    InvoiceRecord,
    InvoiceStatus,
    LineItemExtraction,
)
from src.services.review_service import ReviewActionError, ReviewService


def _parse_optional_float(raw: str) -> Optional[float]:
    cleaned = raw.strip()
    if cleaned == "":
        return None
    try:
        return float(cleaned)
    except ValueError:
        raise ReviewActionError(f"Invalid numeric value: '{raw}'")


def _optional_str(raw: str) -> Optional[str]:
    cleaned = raw.strip()
    return cleaned if cleaned else None


def _fmt_float(val: Optional[float]) -> str:
    return "" if val is None else f"{val:.2f}"


def _cell_to_float(val: object) -> Optional[float]:
    if val is None or pd.isna(val):
        return None
    text = str(val).strip()
    if text == "":
        return None
    try:
        return float(text)
    except ValueError as exc:
        raise ReviewActionError(f"Invalid line-item numeric value: '{val}'") from exc


def _render_document_preview(record: InvoiceRecord) -> None:
    st.markdown("#### Source Document Preview")
    meta_col1, meta_col2 = st.columns(2)
    meta_col1.caption(f"**File:** `{record.file_name}`")
    meta_col2.caption(
        f"**Method:** `{record.extraction_method}` | **OCR Conf:** "
        + (
            f"`{record.ocr_confidence:.1f}%`"
            if record.ocr_confidence is not None
            else "`N/A (Native PDF)`"
        )
    )

    existing_pages = [Path(p) for p in record.page_image_paths if Path(p).exists()]
    if existing_pages:
        page_idx = 0
        if len(existing_pages) > 1:
            page_idx = (
                st.number_input(
                    "Page",
                    min_value=1,
                    max_value=len(existing_pages),
                    value=1,
                    step=1,
                    key=f"preview_page_{record.id}",
                )
                - 1
            )
        st.image(
            str(existing_pages[page_idx]),
            caption=f"Page {page_idx + 1} of {len(existing_pages)}",
            use_container_width=True,
        )
    else:
        st.warning("Rendered preview image is not available on disk.")

    raw_len = len(record.raw_text or "")
    with st.expander(f"Raw Extracted Text ({raw_len} chars — PyMuPDF / Tesseract)"):
        st.text_area(
            "Extracted text",
            value=record.raw_text or "[No text extracted]",
            height=260,
            disabled=True,
            label_visibility="collapsed",
            key=f"raw_extracted_text_{record.id}",
        )


def _render_duplicate_panel(
    record: InvoiceRecord, review_service: ReviewService, actor: str
) -> None:
    if not record.duplicate_matches:
        return

    st.markdown("#### Duplicate Detection Alerts")
    for match in record.duplicate_matches:
        box = st.container(border=True)
        with box:
            st.warning(
                f"**{match.match_type.value}** | Match Record `#{match.id}` → "
                f"Matched Invoice `#{match.matched_invoice_id}` | Similarity: `{match.similarity_score:.2f}` | "
                f"Resolution: `{match.resolution_status.value}`\n\n{match.match_reason}"
            )
            c1, c2, c3, c4 = st.columns(4)
            c1.caption(f"Matched ID: **#{match.matched_invoice_id}**")
            c2.caption(f"Supplier: **{match.matched_supplier_name or 'N/A'}**")
            c3.caption(f"Invoice #: **{match.matched_invoice_number or 'N/A'}**")
            c4.caption(
                f"Total: **{match.matched_total_amount:.2f}** ({match.matched_status})"
                if match.matched_total_amount is not None
                else f"Status: {match.matched_status}"
            )

            if match.resolution_status == DuplicateResolution.OPEN and match.id is not None:
                b1, b2 = st.columns(2)
                if b1.button(
                    "Confirm Duplicate (Reject)",
                    key=f"confirm_dup_{record.id}_{match.id}",
                    type="primary",
                ):
                    try:
                        review_service.resolve_duplicate_match(
                            invoice_id=record.id,
                            match_id=match.id,
                            resolution=DuplicateResolution.CONFIRMED_DUPLICATE,
                            actor=actor,
                        )
                        st.rerun()
                    except ReviewActionError as exc:
                        st.error(str(exc))

                if b2.button(
                    "Mark False Positive",
                    key=f"dismiss_dup_{record.id}_{match.id}",
                ):
                    try:
                        review_service.resolve_duplicate_match(
                            invoice_id=record.id,
                            match_id=match.id,
                            resolution=DuplicateResolution.FALSE_POSITIVE,
                            actor=actor,
                        )
                        st.rerun()
                    except ReviewActionError as exc:
                        st.error(str(exc))


def render_review_view(
    repo: InvoiceRepository, review_service: ReviewService, actor: str
) -> None:
    """Render side-by-side human review queue."""
    st.subheader("Human Review Queue")
    invoices = repo.list_invoices()
    if not invoices:
        st.info("No invoices uploaded yet. Use the **Upload Invoice** tab to get started.")
        return

    status_filter = st.multiselect(
        "Filter by status",
        options=[s.value for s in InvoiceStatus],
        default=[
            InvoiceStatus.DUPLICATE_FLAGGED.value,
            InvoiceStatus.VALIDATION_FAILED.value,
            InvoiceStatus.NEEDS_REVIEW.value,
            InvoiceStatus.READY_FOR_REVIEW.value,
            InvoiceStatus.EXTRACTION_FAILED.value,
        ],
        key="review_status_filter",
    )

    filtered = [inv for inv in invoices if not status_filter or inv.status.value in status_filter]
    if not filtered:
        st.info("No invoices match the selected status filter.")
        return

    options = {
        inv.id: f"#{inv.id} | {inv.supplier_name or 'Missing Supplier'} | {inv.invoice_number or 'Missing Inv#'} | {inv.status.value}"
        for inv in filtered
        if inv.id is not None
    }
    option_ids = list(options.keys())
    preselected = st.session_state.get("selected_review_invoice_id")
    default_idx = option_ids.index(preselected) if preselected in option_ids else 0

    selected_id = st.selectbox(
        "Select invoice to review",
        options=option_ids,
        index=default_idx,
        format_func=lambda i: options[i],
        key="review_invoice_selector",
    )
    st.session_state["selected_review_invoice_id"] = selected_id

    record = repo.get_invoice(selected_id)
    if record is None:
        st.error("Invoice record not found.")
        return

    left_col, right_col = st.columns([1.0, 1.3], gap="large")

    with left_col:
        _render_document_preview(record)

    with right_col:
        st.markdown(f"#### Extracted Data & Verification — Status: `{record.status.value}`")

        if record.field_warnings:
            with st.expander(
                f"Field-Level Extraction Warnings ({len(record.field_warnings)})",
                expanded=True,
            ):
                for fw in record.field_warnings:
                    st.warning(f"**{fw.field_name}**: {fw.reason}")

        if record.extraction_notes:
            with st.expander("Extraction & Parser Notes"):
                for note in record.extraction_notes:
                    st.info(note)

        _render_duplicate_panel(record, review_service, actor)

        st.markdown("#### Editable Invoice Fields")
        st.caption("Leave missing values blank (stored as null). Edit any field and click Save & Re-validate.")

        with st.form(key=f"edit_form_{record.id}"):
            c1, c2 = st.columns(2)
            supplier_name = c1.text_input(
                "Supplier Name *", value=record.supplier_name or "", placeholder="Missing"
            )
            supplier_tax_id = c2.text_input(
                "Supplier Tax ID", value=record.supplier_tax_id or "", placeholder="Missing"
            )
            supplier_address = st.text_input(
                "Supplier Address", value=record.supplier_address or "", placeholder="Missing"
            )

            c3, c4, c5 = st.columns(3)
            invoice_number = c3.text_input(
                "Invoice Number *", value=record.invoice_number or "", placeholder="Missing"
            )
            po_number = c4.text_input(
                "PO Number", value=record.po_number or "", placeholder="Missing"
            )
            currency = c5.text_input(
                "Currency (ISO) *", value=record.currency or "", placeholder="e.g. USD"
            )

            c6, c7 = st.columns(2)
            invoice_date = c6.text_input(
                "Invoice Date (YYYY-MM-DD) *",
                value=record.invoice_date or "",
                placeholder="Missing",
            )
            due_date = c7.text_input(
                "Due Date (YYYY-MM-DD)", value=record.due_date or "", placeholder="Missing"
            )

            c8, c9, c10, c11 = st.columns(4)
            subtotal_raw = c8.text_input("Subtotal", value=_fmt_float(record.subtotal))
            tax_raw = c9.text_input("Tax", value=_fmt_float(record.tax_amount))
            discount_raw = c10.text_input("Discount", value=_fmt_float(record.discount_amount))
            total_raw = c11.text_input("Grand Total *", value=_fmt_float(record.total_amount))

            st.markdown("**Line Items** (editable table)")
            if record.line_items:
                line_df = pd.DataFrame([item.model_dump() for item in record.line_items])
            else:
                line_df = pd.DataFrame(
                    {
                        "description": pd.Series(dtype="object"),
                        "quantity": pd.Series(dtype="float64"),
                        "unit_price": pd.Series(dtype="float64"),
                        "tax_rate": pd.Series(dtype="float64"),
                        "line_total": pd.Series(dtype="float64"),
                    }
                )
            for num_col in ("quantity", "unit_price", "tax_rate", "line_total"):
                line_df[num_col] = pd.to_numeric(line_df[num_col], errors="coerce")

            edited_df = st.data_editor(
                line_df,
                num_rows="dynamic",
                use_container_width=True,
                column_config={
                    "description": st.column_config.TextColumn("Description"),
                    "quantity": st.column_config.NumberColumn("Qty", format="%.2f"),
                    "unit_price": st.column_config.NumberColumn("Unit Price", format="%.2f"),
                    "tax_rate": st.column_config.NumberColumn("Tax %", format="%.2f"),
                    "line_total": st.column_config.NumberColumn("Line Total", format="%.2f"),
                },
                key=f"line_editor_{record.id}",
            )

            save_clicked = st.form_submit_button("Save Edits & Re-validate")

        if save_clicked:
            try:
                updated_fields = {
                    "supplier_name": _optional_str(supplier_name),
                    "supplier_tax_id": _optional_str(supplier_tax_id),
                    "supplier_address": _optional_str(supplier_address),
                    "invoice_number": _optional_str(invoice_number),
                    "po_number": _optional_str(po_number),
                    "invoice_date": _optional_str(invoice_date),
                    "due_date": _optional_str(due_date),
                    "currency": _optional_str(currency),
                    "subtotal": _parse_optional_float(subtotal_raw),
                    "tax_amount": _parse_optional_float(tax_raw),
                    "discount_amount": _parse_optional_float(discount_raw),
                    "total_amount": _parse_optional_float(total_raw),
                }
                parsed_lines: list[LineItemExtraction] = []
                for _, row in edited_df.iterrows():
                    desc = row.get("description")
                    desc_val = None if pd.isna(desc) or str(desc).strip() == "" else str(desc).strip()
                    qty = _cell_to_float(row.get("quantity"))
                    up = _cell_to_float(row.get("unit_price"))
                    tr = _cell_to_float(row.get("tax_rate"))
                    lt = _cell_to_float(row.get("line_total"))
                    if any(v is not None for v in (desc_val, qty, up, tr, lt)):
                        parsed_lines.append(
                            LineItemExtraction(
                                description=desc_val,
                                quantity=qty,
                                unit_price=up,
                                tax_rate=tr,
                                line_total=lt,
                            )
                        )

                review_service.save_human_edits(
                    invoice_id=record.id,
                    updated_fields=updated_fields,
                    line_items=parsed_lines,
                    actor=actor,
                )
                st.success("Edits saved and deterministic validation re-run.")
                st.rerun()
            except (ReviewActionError, ValueError) as exc:
                st.error(f"Could not save edits: {exc}")

        # Validation checklist
        st.markdown("#### Deterministic Validation Rules")
        if not record.validation_results:
            st.caption("No validation checks recorded yet.")
        else:
            for issue in record.validation_results:
                if issue.passed:
                    st.success(f"**[{issue.rule_code}]** {issue.message}")
                elif issue.severity.value == "WARNING":
                    st.warning(f"**[{issue.rule_code}]** {issue.message}")
                else:
                    st.error(f"**[{issue.rule_code}]** {issue.message}")

        # Explicit Human Approval / Rejection
        st.markdown("#### Explicit Human Decision")
        reviewer_notes = st.text_area(
            "Reviewer Notes (required if overriding errors or open duplicates)",
            value=record.reviewer_notes or "",
            key=f"reviewer_notes_{record.id}",
        )
        d1, d2 = st.columns(2)
        if d1.button("Approve Invoice", type="primary", key=f"approve_btn_{record.id}"):
            try:
                review_service.submit_decision(
                    invoice_id=record.id,
                    decision=InvoiceStatus.APPROVED,
                    actor=actor,
                    reviewer_notes=reviewer_notes,
                )
                st.success(f"Invoice #{record.id} explicitly APPROVED by {actor}.")
                st.rerun()
            except ReviewActionError as exc:
                st.error(str(exc))

        if d2.button("Reject Invoice", key=f"reject_btn_{record.id}"):
            try:
                review_service.submit_decision(
                    invoice_id=record.id,
                    decision=InvoiceStatus.REJECTED,
                    actor=actor,
                    reviewer_notes=reviewer_notes,
                )
                st.warning(f"Invoice #{record.id} REJECTED by {actor}.")
                st.rerun()
            except ReviewActionError as exc:
                st.error(str(exc))
