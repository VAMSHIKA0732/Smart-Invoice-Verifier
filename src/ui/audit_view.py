"""Append-only audit log viewer."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from src.db.repository import InvoiceRepository
from src.models.schemas import AuditEventRecord


def build_audit_dataframe(events: list[AuditEventRecord]) -> pd.DataFrame:
    """Convert audit events into a display-ready Pandas DataFrame."""
    rows = [
        {
            "Audit ID": e.id,
            "Timestamp (UTC)": e.created_at,
            "Invoice ID": e.invoice_id,
            "Event Type": e.action,
            "Reviewer": e.actor,
            "Details": json.dumps(e.details, ensure_ascii=False),
        }
        for e in events
    ]
    return pd.DataFrame(
        rows,
        columns=[
            "Audit ID",
            "Timestamp (UTC)",
            "Invoice ID",
            "Event Type",
            "Reviewer",
            "Details",
        ],
    )


def render_audit_view(repo: InvoiceRepository) -> None:
    """Render immutable audit trail entries."""
    st.subheader("Append-Only Audit Log")
    st.caption(
        "Every upload, extraction, validation, duplicate alert, human edit (before/after diff), "
        "and approval/rejection is recorded permanently in SQLite with triggers blocking UPDATE and DELETE operations."
    )

    invoices = repo.list_invoices()
    invoice_labels = {
        inv.id: f"Invoice #{inv.id} — {inv.supplier_name or 'Unknown'} ({inv.status.value})"
        for inv in invoices
        if inv.id is not None
    }
    inv_options = [0] + list(invoice_labels.keys())
    selected_inv = st.selectbox(
        "Filter by Invoice ID",
        options=inv_options,
        format_func=lambda i: "All Invoices" if i == 0 else invoice_labels.get(i, f"Invoice #{i}"),
        key="audit_inv_filter",
    )

    events = repo.get_audit_logs(None if selected_inv == 0 else selected_inv)
    if not events:
        if selected_inv == 0:
            st.info("No audit records found yet.")
        else:
            st.info(f"No audit records found for Invoice #{selected_inv}.")
        return

    df = build_audit_dataframe(events)
    st.caption(f"Showing {len(df)} audit record(s).")

    # Explicit pixel height avoids 0px canvas collapse when mounted inside st.tabs
    table_height = min(560, max(140, 42 + 35 * len(df)))
    st.dataframe(
        df,
        width="stretch",
        height=table_height,
        hide_index=True,
        key=f"audit_log_table_{selected_inv}",
        column_config={
            "Audit ID": st.column_config.NumberColumn("Audit ID", width="small"),
            "Timestamp (UTC)": st.column_config.TextColumn("Timestamp (UTC)", width="medium"),
            "Invoice ID": st.column_config.NumberColumn("Invoice ID", width="small"),
            "Event Type": st.column_config.TextColumn("Event Type", width="medium"),
            "Reviewer": st.column_config.TextColumn("Reviewer", width="medium"),
            "Details": st.column_config.TextColumn("Details", width="large"),
        },
    )

    with st.expander("Detailed Event Payloads", expanded=False):
        for event in events[:50]:
            st.markdown(
                f"**#{event.id} | Invoice #{event.invoice_id} | `{event.action}`** "
                f"by `{event.actor}` at `{event.created_at}`"
            )
            if event.details:
                st.json(event.details)
