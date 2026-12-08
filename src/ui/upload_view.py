"""Single-invoice upload and synthetic sample runner UI."""

from __future__ import annotations

import mimetypes
from pathlib import Path

import streamlit as st

from config import Settings
from src.models.schemas import InvoiceRecord, InvoiceStatus
from src.services.document_parser import DocumentParseError
from src.services.pipeline import InvoicePipeline
from src.utils.file_security import FileValidationError

_STATUS_BADGES = {
    InvoiceStatus.READY_FOR_REVIEW: ("success", "Ready for Human Approval"),
    InvoiceStatus.NEEDS_REVIEW: ("warning", "Needs Human Review (Warnings)"),
    InvoiceStatus.VALIDATION_FAILED: ("error", "Validation Failed"),
    InvoiceStatus.DUPLICATE_FLAGGED: ("error", "Duplicate Flagged"),
    InvoiceStatus.EXTRACTION_FAILED: ("error", "AI Extraction Failed"),
    InvoiceStatus.APPROVED: ("success", "Human Approved"),
    InvoiceStatus.REJECTED: ("error", "Rejected"),
}


def _guess_mime_type(filename: str) -> str:
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def _render_result_summary(record: InvoiceRecord) -> None:
    level, label = _STATUS_BADGES.get(record.status, ("info", record.status.value))
    getattr(st, level)(
        f"Invoice **#{record.id}** (`{record.file_name}`) processed — Status: **{label}**"
    )

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Supplier", record.supplier_name or "Missing")
    col2.metric("Invoice #", record.invoice_number or "Missing")
    col3.metric(
        "Total",
        f"{record.currency or ''} {record.total_amount:,.2f}".strip()
        if record.total_amount is not None
        else "Missing",
    )
    col4.metric(
        "OCR Confidence",
        f"{record.ocr_confidence:.1f}%"
        if record.ocr_confidence is not None
        else "N/A (Native PDF)",
    )

    if record.extraction_notes and record.status == InvoiceStatus.EXTRACTION_FAILED:
        for note in record.extraction_notes:
            st.error(note)

    if record.field_warnings:
        with st.expander(
            f"Field-Level Extraction Warnings ({len(record.field_warnings)})", expanded=True
        ):
            for fw in record.field_warnings:
                st.warning(f"**{fw.field_name}**: {fw.reason}")

    if record.duplicate_matches:
        with st.expander(
            f"Duplicate Alerts ({len(record.duplicate_matches)})", expanded=True
        ):
            for dup in record.duplicate_matches:
                st.error(
                    f"**{dup.match_type.value}** (score `{dup.similarity_score:.2f}`): {dup.match_reason}"
                )

    failed_rules = [v for v in record.validation_results if not v.passed]
    if failed_rules:
        with st.expander(f"Validation Issues ({len(failed_rules)})", expanded=True):
            for issue in failed_rules:
                fn = st.error if issue.severity.value == "ERROR" else st.warning
                fn(f"**[{issue.rule_code}]** {issue.message}")

    st.info(
        "Open the **Review Queue** tab to inspect the source document side-by-side, edit fields, resolve warnings/duplicates, and record an explicit human approval or rejection."
    )


def render_upload_view(
    pipeline: InvoicePipeline, settings: Settings, actor: str
) -> None:
    """Render single-invoice upload and synthetic sample runner."""
    st.subheader("Upload Supplier Invoice")
    st.caption(
        f"Supported formats: PDF, PNG, JPG, JPEG, TIFF (max {settings.max_upload_size_mb} MB). "
        "Automated checks never auto-approve payment—explicit human review is always required."
    )

    uploaded = st.file_uploader(
        "Choose a supplier invoice file",
        type=["pdf", "png", "jpg", "jpeg", "tiff", "tif"],
        accept_multiple_files=False,
        key="single_invoice_uploader",
    )

    if uploaded is not None:
        if st.button("Extract & Verify Uploaded Invoice", type="primary"):
            _process_bytes(
                pipeline=pipeline,
                filename=uploaded.name,
                content=uploaded.getvalue(),
                mime_type=uploaded.type or _guess_mime_type(uploaded.name),
                actor=actor,
            )

    # Built-in synthetic sample selector for quick evaluation
    sample_files = (
        sorted(
            p
            for p in settings.samples_dir.iterdir()
            if p.is_file() and p.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".tiff"}
        )
        if settings.samples_dir.exists()
        else []
    )
    if sample_files:
        st.divider()
        st.markdown("#### Quick Test with Synthetic Sample Invoices")
        selected_name = st.selectbox(
            "Select a synthetic invoice from sample_invoices/",
            options=[p.name for p in sample_files],
            key="sample_invoice_select",
        )
        if st.button("Process Selected Sample Invoice"):
            sample_path = settings.samples_dir / selected_name
            _process_bytes(
                pipeline=pipeline,
                filename=sample_path.name,
                content=sample_path.read_bytes(),
                mime_type=_guess_mime_type(sample_path.name),
                actor=actor,
            )


def _process_bytes(
    *,
    pipeline: InvoicePipeline,
    filename: str,
    content: bytes,
    mime_type: str,
    actor: str,
) -> None:
    try:
        with st.spinner(f"Parsing, extracting, and verifying '{filename}'..."):
            record = pipeline.process_upload(
                filename=filename,
                content=content,
                mime_type=mime_type,
                actor=actor or "reviewer",
            )
        st.session_state["selected_review_invoice_id"] = record.id
        _render_result_summary(record)
    except FileValidationError as exc:
        st.error(f"Upload rejected: {exc}")
    except DocumentParseError as exc:
        st.error(f"Unreadable document: {exc}")
    except Exception as exc:
        st.error(f"Unexpected processing error: {exc}")
