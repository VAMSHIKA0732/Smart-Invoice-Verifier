"""Pandas-powered invoice explorer, summary KPIs, and CSV/Excel export."""

from __future__ import annotations

import io

import pandas as pd
import streamlit as st

from src.db.repository import InvoiceRepository
from src.models.schemas import InvoiceStatus


def _to_excel_bytes(invoices_df: pd.DataFrame, lines_df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        invoices_df.to_excel(writer, sheet_name="Invoices", index=False)
        lines_df.to_excel(writer, sheet_name="LineItems", index=False)
    return buf.getvalue()


def render_dashboard_view(repo: InvoiceRepository) -> None:
    """Render Pandas KPIs, filterable table, and exports."""
    st.subheader("Invoice Explorer & Analytics")
    df = repo.get_invoices_dataframe()
    lines_df = repo.get_line_items_dataframe()

    if df.empty:
        st.info("No invoices in the database yet.")
        return

    dup_counts = repo.get_duplicate_summary_counts()

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Total Invoices", len(df))
    k2.metric(
        "Awaiting Decision",
        int(
            df["status"]
            .isin(
                [
                    InvoiceStatus.READY_FOR_REVIEW.value,
                    InvoiceStatus.NEEDS_REVIEW.value,
                    InvoiceStatus.VALIDATION_FAILED.value,
                    InvoiceStatus.DUPLICATE_FLAGGED.value,
                    InvoiceStatus.EXTRACTION_FAILED.value,
                ]
            )
            .sum()
        ),
    )
    k3.metric(
        "Open Duplicate Alerts",
        dup_counts["open_duplicate_invoices"],
        help="Invoices currently in DUPLICATE_FLAGGED status awaiting duplicate review.",
    )
    k4.metric(
        "Confirmed Duplicates",
        dup_counts["confirmed_duplicate_invoices"],
        help="Invoices with a confirmed duplicate match (typically transitioned to REJECTED).",
    )
    k5.metric("Approved", int((df["status"] == InvoiceStatus.APPROVED.value).sum()))
    approved_total = float(
        df.loc[df["status"] == InvoiceStatus.APPROVED.value, "total_amount"]
        .fillna(0)
        .sum()
    )
    k6.metric("Approved Spend", f"{approved_total:,.2f}")

    f1, f2 = st.columns(2)
    selected_statuses = f1.multiselect(
        "Status",
        options=sorted(df["status"].dropna().unique().tolist()),
        default=sorted(df["status"].dropna().unique().tolist()),
        key="dash_status_filter",
    )
    supplier_query = f2.text_input(
        "Search supplier or invoice #", value="", key="dash_search"
    ).strip()

    filtered = df[df["status"].isin(selected_statuses)] if selected_statuses else df.iloc[0:0]
    if supplier_query:
        mask = filtered["supplier_name"].fillna("").str.contains(
            supplier_query, case=False, regex=False
        ) | filtered["invoice_number"].fillna("").str.contains(
            supplier_query, case=False, regex=False
        )
        filtered = filtered[mask]

    st.dataframe(filtered, use_container_width=True, hide_index=True)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### Status Breakdown")
        status_counts = df["status"].value_counts()
        st.bar_chart(status_counts)
    with c2:
        st.markdown("##### Spend by Supplier")
        spend_df = (
            df.assign(supplier_label=df["supplier_name"].fillna("Unknown"))
            .groupby("supplier_label", as_index=False)["total_amount"]
            .sum()
            .sort_values("total_amount", ascending=False)
        )
        if not spend_df.empty:
            st.bar_chart(spend_df.set_index("supplier_label")["total_amount"])

    e1, e2 = st.columns(2)
    e1.download_button(
        label="Download Filtered Invoices (CSV)",
        data=filtered.to_csv(index=False).encode("utf-8"),
        file_name="smart_invoice_verifier_export.csv",
        mime="text/csv",
    )
    filtered_ids = set(filtered["id"].tolist())
    filtered_lines = lines_df[lines_df["invoice_id"].isin(filtered_ids)]
    e2.download_button(
        label="Download Invoices + Line Items (Excel .xlsx)",
        data=_to_excel_bytes(filtered, filtered_lines),
        file_name="smart_invoice_verifier_export.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
