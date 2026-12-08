"""Tests for synthetic sample invoice parsing, Excel export, and Streamlit UI module verification."""

import csv
import importlib
import io
import os
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

import app
from config import load_settings
from src.db.database import init_db
from src.db.repository import InvoiceRepository
from src.models.schemas import (
    AuditEventRecord,
    DuplicateMatchRecord,
    DuplicateMatchType,
    DuplicateResolution,
    InvoiceRecord,
    InvoiceStatus,
)
from src.services.document_parser import DocumentParser
from src.services.review_service import ReviewActionError
from src.ui.audit_view import build_audit_dataframe, render_audit_view
from src.ui.dashboard_view import _to_excel_bytes, render_dashboard_view
from src.ui.review_view import _cell_to_float, _fmt_float, _optional_str, _parse_optional_float
from src.ui.upload_view import _guess_mime_type
from src.utils.hashing import compute_sha256

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def test_all_six_plus_synthetic_samples_exist_and_parse(tmp_path: Path):
    settings = load_settings(data_dir=tmp_path / "data")
    samples = sorted(settings.samples_dir.glob("*"))
    invoice_files = [p for p in samples if p.suffix.lower() in {".pdf", ".png"}]
    assert len(invoice_files) >= 6

    parser = DocumentParser(
        renders_dir=tmp_path / "renders",
        tesseract_cmd=settings.tesseract_cmd,
        min_chars_per_page=settings.ocr_min_chars_per_page,
    )
    parsed_by_name = {}
    for sample in invoice_files:
        content = sample.read_bytes()
        mime = "application/pdf" if sample.suffix.lower() == ".pdf" else "image/png"
        parsed = parser.parse(sample, file_hash=compute_sha256(content), mime_type=mime)
        assert parsed.page_count >= 1
        assert len(parsed.pages) >= 1
        assert Path(parsed.pages[0].image_path).exists()
        parsed_by_name[sample.name] = parsed

    # Native PDFs must extract meaningful text via PyMuPDF
    assert "Acme Cloud Services" in parsed_by_name["01_valid_acme_cloud.pdf"].raw_text
    assert "Northwind Traders" in parsed_by_name["03_missing_fields_northwind.pdf"].raw_text
    assert "Initech Software" in parsed_by_name["04_math_error_initech.pdf"].raw_text
    assert parsed_by_name["01_valid_acme_cloud.pdf"].file_hash == parsed_by_name["05_duplicate_exact_hash_acme.pdf"].file_hash
    assert "INV-2026-1O01" in parsed_by_name["06_fuzzy_duplicate_acme.pdf"].raw_text

    # Scanned PDF & PNG must select tesseract_ocr path
    assert parsed_by_name["02_scanned_globex_logistics.pdf"].extraction_method == "tesseract_ocr"
    assert parsed_by_name["02_scanned_globex_logistics.png"].extraction_method == "tesseract_ocr"


def test_excel_export_creates_valid_workbook():
    inv_df = pd.DataFrame([{"id": 1, "supplier_name": "Acme", "total_amount": 100.0}])
    line_df = pd.DataFrame([{"invoice_id": 1, "description": "Item", "line_total": 100.0}])
    xlsx_bytes = _to_excel_bytes(inv_df, line_df)

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Invoices", "LineItems"]
    assert wb["Invoices"]["B2"].value == "Acme"


def test_ui_helpers_and_app_entrypoint_import():
    assert _parse_optional_float("") is None
    assert _parse_optional_float(" 125.50 ") == 125.50
    with pytest.raises(ReviewActionError):
        _parse_optional_float("abc")

    assert _optional_str("   ") is None
    assert _optional_str(" INV-1 ") == "INV-1"
    assert _fmt_float(None) == ""
    assert _fmt_float(12.5) == "12.50"
    assert _cell_to_float(None) is None
    assert _cell_to_float("  ") is None
    assert _cell_to_float(float("nan")) is None
    assert _cell_to_float("42.5") == 42.5
    with pytest.raises(ReviewActionError):
        _cell_to_float("bad")
    assert _guess_mime_type("invoice.pdf") == "application/pdf"

    app_module = importlib.import_module("app")
    assert callable(app_module.main)


def test_app_health_check_and_pipeline_extractor_share_configured_api_key(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("GEMINI_API_KEY", "shared-runtime-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    settings = load_settings(data_dir=tmp_path / "app_data")
    _, extractor, pipeline, _ = app.build_app_services(
        settings, selected_model=settings.gemini_model
    )

    assert settings.gemini_api_key == "shared-runtime-key"
    assert extractor.api_key == settings.gemini_api_key
    assert pipeline.extractor.api_key == settings.gemini_api_key
    assert pipeline.extractor is extractor


def test_audit_view_renders_empty_and_filtered_records(tmp_path: Path, monkeypatch):
    from contextlib import nullcontext

    import src.ui.audit_view as audit_mod

    db_path = tmp_path / "audit_ui.db"
    init_db(db_path)
    repo = InvoiceRepository(db_path)

    captured = {"infos": [], "dfs": []}

    class FakeSt:
        class column_config:
            @staticmethod
            def NumberColumn(*args, **kwargs):
                return {}

            @staticmethod
            def TextColumn(*args, **kwargs):
                return {}

        def __init__(self, selected_val: int):
            self.selected_val = selected_val

        def subheader(self, *args, **kwargs):
            pass

        def caption(self, *args, **kwargs):
            pass

        def selectbox(self, *args, **kwargs):
            return self.selected_val

        def info(self, msg, *args, **kwargs):
            captured["infos"].append(msg)

        def dataframe(self, df, **kwargs):
            captured["dfs"].append((df, kwargs))

        def expander(self, *args, **kwargs):
            return nullcontext()

        def markdown(self, *args, **kwargs):
            pass

        def json(self, *args, **kwargs):
            pass

    # 1. Empty state message
    monkeypatch.setattr(audit_mod, "st", FakeSt(selected_val=0))
    render_audit_view(repo)
    assert any("No audit records found" in m for m in captured["infos"])
    assert captured["dfs"] == []

    # 2. Populated records: All Invoices vs Invoice ID filter
    inv1 = repo.create_invoice(
        InvoiceRecord(
            file_name="a.pdf",
            file_path="a.pdf",
            file_hash="h1",
            mime_type="application/pdf",
            supplier_name="Acme",
            status=InvoiceStatus.APPROVED,
        )
    )
    inv2 = repo.create_invoice(
        InvoiceRecord(
            file_name="b.pdf",
            file_path="b.pdf",
            file_hash="h2",
            mime_type="application/pdf",
            supplier_name="Globex",
            status=InvoiceStatus.REJECTED,
        )
    )
    repo.append_audit_log(inv1, "UPLOADED", "alice", {"file": "a.pdf"})
    repo.append_audit_log(inv1, "APPROVED", "alice", {"notes": "ok"})
    repo.append_audit_log(inv2, "REJECTED", "bob", {"notes": "dup"})

    # All invoices -> 3 rows, explicit height & stretch width
    monkeypatch.setattr(audit_mod, "st", FakeSt(selected_val=0))
    render_audit_view(repo)
    df_all, kwargs_all = captured["dfs"][-1]
    assert list(df_all.columns) == [
        "Audit ID",
        "Timestamp (UTC)",
        "Invoice ID",
        "Event Type",
        "Reviewer",
        "Details",
    ]
    assert len(df_all) == 3
    assert kwargs_all["width"] == "stretch"
    assert isinstance(kwargs_all["height"], int) and kwargs_all["height"] >= 140

    # Filtered by inv2 -> 1 row
    monkeypatch.setattr(audit_mod, "st", FakeSt(selected_val=inv2))
    render_audit_view(repo)
    df_filtered, kwargs_filtered = captured["dfs"][-1]
    assert len(df_filtered) == 1
    assert df_filtered.iloc[0]["Invoice ID"] == inv2
    assert df_filtered.iloc[0]["Event Type"] == "REJECTED"
    assert df_filtered.iloc[0]["Reviewer"] == "bob"
    assert kwargs_filtered["key"] == f"audit_log_table_{inv2}"

    # Helper check
    sample_df = build_audit_dataframe(
        [
            AuditEventRecord(
                id=1,
                invoice_id=inv1,
                action="UPLOADED",
                actor="alice",
                details={"file": "a.pdf"},
                created_at="2026-12-07T00:00:00+00:00",
            )
        ]
    )
    assert len(sample_df) == 1


def test_csv_and_excel_export_alignment_with_missing_fields(tmp_path: Path):
    db_path = tmp_path / "export_align.db"
    init_db(db_path)
    repo = InvoiceRepository(db_path)

    inv_id = repo.create_invoice(
        InvoiceRecord(
            file_name="03_missing_fields_northwind.pdf",
            file_path="data/uploads/03_missing_fields_northwind.pdf",
            file_hash="nw_hash",
            mime_type="application/pdf",
            supplier_name="Northwind Traders Ltd.",
            supplier_tax_id=None,
            invoice_number=None,
            po_number=None,
            invoice_date=None,
            due_date=None,
            currency="USD",
            subtotal=1200.0,
            tax_amount=0.0,
            discount_amount=0.0,
            total_amount=1200.0,
            extraction_method="pymupdf_text",
            status=InvoiceStatus.REJECTED,
        )
    )

    df = repo.get_invoices_dataframe()
    csv_text = df.to_csv(index=False)
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 1
    r = rows[0]
    assert int(r["id"]) == inv_id
    assert r["supplier_name"] == "Northwind Traders Ltd."
    assert r["invoice_date"] == ""
    assert r["due_date"] == ""
    assert r["currency"] == "USD"
    assert float(r["subtotal"]) == 1200.0
    assert float(r["tax_amount"]) == 0.0
    assert float(r["discount_amount"]) == 0.0
    assert float(r["total_amount"]) == 1200.0

    xlsx_bytes = _to_excel_bytes(df, repo.get_line_items_dataframe())
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb["Invoices"]
    headers = [cell.value for cell in ws[1]]
    values = [cell.value for cell in ws[2]]
    mapped = dict(zip(headers, values))
    assert mapped["invoice_date"] is None
    assert mapped["due_date"] is None
    assert mapped["currency"] == "USD"
    assert mapped["subtotal"] == 1200.0
    assert mapped["tax_amount"] == 0.0
    assert mapped["discount_amount"] == 0.0
    assert mapped["total_amount"] == 1200.0


def test_dashboard_shows_confirmed_duplicates_after_rejection(tmp_path: Path, monkeypatch):
    import src.ui.dashboard_view as dash_mod

    db_path = tmp_path / "dash.db"
    init_db(db_path)
    repo = InvoiceRepository(db_path)

    inv1 = repo.create_invoice(
        InvoiceRecord(
            file_name="orig.pdf",
            file_path="orig.pdf",
            file_hash="h1",
            mime_type="application/pdf",
            supplier_name="Acme",
            invoice_number="INV-1",
            total_amount=100.0,
            status=InvoiceStatus.READY_FOR_REVIEW,
        )
    )
    repo.create_invoice(
        InvoiceRecord(
            file_name="dup.pdf",
            file_path="dup.pdf",
            file_hash="h1",
            mime_type="application/pdf",
            supplier_name="Acme",
            invoice_number="INV-1",
            total_amount=100.0,
            status=InvoiceStatus.REJECTED,
            duplicate_matches=[
                DuplicateMatchRecord(
                    matched_invoice_id=inv1,
                    match_type=DuplicateMatchType.EXACT_FILE_HASH,
                    similarity_score=1.0,
                    match_reason=f"Matches #{inv1}",
                    resolution_status=DuplicateResolution.CONFIRMED_DUPLICATE,
                )
            ],
        )
    )

    metrics = {}

    class FakeCol:
        def metric(self, label, value, **kwargs):
            metrics[label] = value

        def multiselect(self, label, options, default=None, **kwargs):
            return default or options

        def text_input(self, label, value="", **kwargs):
            return value

        def download_button(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class FakeSt:
        def subheader(self, *args, **kwargs):
            pass

        def info(self, *args, **kwargs):
            pass

        def columns(self, n):
            return [FakeCol() for _ in range(n)]

        def dataframe(self, *args, **kwargs):
            pass

        def markdown(self, *args, **kwargs):
            pass

        def bar_chart(self, *args, **kwargs):
            pass

    monkeypatch.setattr(dash_mod, "st", FakeSt())
    render_dashboard_view(repo)
    assert metrics["Open Duplicate Alerts"] == 0
    assert metrics["Confirmed Duplicates"] == 1


@pytest.mark.skipif(
    os.getenv("RUN_STREAMLIT_APPTEST") != "1",
    reason="Set RUN_STREAMLIT_APPTEST=1 outside sandboxed loopback restrictions to run full AppTest.",
)
def test_streamlit_apptest_renders(tmp_path: Path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "ui_data"))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    at = AppTest.from_file(str(APP_PATH), default_timeout=20)
    at.run()
    assert not at.exception
    assert len(at.tabs) == 4
