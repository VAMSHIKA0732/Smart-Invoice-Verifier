"""Offline unit tests for GeminiInvoiceExtractor using mocked google-genai responses."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from config import get_gemini_api_key, load_settings
from src.models.schemas import (
    FieldWarning,
    InvoiceExtractionSchema,
    LineItemExtraction,
    ParsedDocument,
    ParsedPage,
)
from src.services.ai_extractor import (
    AIExtractionError,
    GeminiInvoiceExtractor,
    MissingApiKeyError,
)


def _dummy_parsed_doc(tmp_path: Path) -> ParsedDocument:
    img_path = tmp_path / "page_1.png"
    Image.new("RGB", (100, 100), color=(255, 255, 255)).save(img_path)
    return ParsedDocument(
        file_name="inv.pdf",
        file_path=str(tmp_path / "inv.pdf"),
        file_hash="hash",
        mime_type="application/pdf",
        page_count=1,
        extraction_method="pymupdf_text",
        raw_text="Supplier: Acme Inc\nInvoice: INV-1\nTotal: $100.00",
        ocr_confidence=None,
        pages=[
            ParsedPage(
                page_number=1,
                text="Supplier: Acme Inc",
                ocr_used=False,
                image_path=str(img_path),
            )
        ],
    )


def test_configurable_gemini_model_and_api_key_from_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-env-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    settings = load_settings(data_dir=tmp_path / "data")
    assert settings.gemini_api_key == "test-env-key"
    assert settings.gemini_model == "gemini-3.6-flash"
    assert get_gemini_api_key() == "test-env-key"

    # Extractor initialized with api_key=None uses the same config loader
    extractor = GeminiInvoiceExtractor(model_name=settings.gemini_model)
    assert extractor.api_key == settings.gemini_api_key


def test_dotenv_reload_and_streamlit_secrets_fallback(tmp_path: Path, monkeypatch):
    import config as cfg

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    fake_base = tmp_path / "proj"
    fake_base.mkdir()
    monkeypatch.setattr(cfg, "BASE_DIR", fake_base)

    # 1. Reads from .env dynamically on load_settings() without restart
    env_file = fake_base / ".env"
    env_file.write_text("GEMINI_API_KEY=dotenv-secret-1\n", encoding="utf-8")
    assert cfg.get_gemini_api_key() == "dotenv-secret-1"
    assert cfg.load_settings(data_dir=tmp_path / "d1").gemini_api_key == "dotenv-secret-1"

    # 2. Falls back to Streamlit secrets when .env value is blank
    env_file.write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {"GEMINI_API_KEY": "st-secret-2"})
    assert cfg.get_gemini_api_key() == "st-secret-2"
    assert cfg.load_settings(data_dir=tmp_path / "d2").gemini_api_key == "st-secret-2"


def test_missing_api_key_raises_clear_error(tmp_path: Path):
    extractor = GeminiInvoiceExtractor(api_key="")
    with pytest.raises(MissingApiKeyError, match="GEMINI_API_KEY"):
        extractor.extract(_dummy_parsed_doc(tmp_path))

    ok, msg = extractor.verify_model_availability()
    assert ok is False
    assert "GEMINI_API_KEY" in msg


def test_extract_all_invoice_fields_and_preserve_missing_as_null(tmp_path: Path):
    payload = InvoiceExtractionSchema(
        supplier_name="Acme Cloud Inc",
        supplier_tax_id="US-94-3829102",
        supplier_address="500 Howard St, San Francisco, CA",
        invoice_number=None,  # missing field must remain null
        po_number="PO-8821",
        invoice_date="2026-11-10",
        due_date="2026-12-10",
        currency="$",
        subtotal=1500.0,
        tax_amount=120.0,
        discount_amount=50.0,
        total_amount=1570.0,
        line_items=[
            LineItemExtraction(
                description="Managed Cluster",
                quantity=2.0,
                unit_price=750.0,
                tax_rate=8.0,
                line_total=1500.0,
            )
        ],
        field_warnings=[
            FieldWarning(field_name="currency", reason="Inferred USD from '$' symbol.")
        ],
        extraction_notes=["Discount applied before grand total."],
    ).model_dump_json()

    captured = {}

    class FakeModels:
        def generate_content(self, **kwargs):
            captured["model"] = kwargs["model"]
            return SimpleNamespace(text=payload, parsed=None)

        def get(self, model: str):
            return SimpleNamespace(name=f"models/{model}")

    fake_client = SimpleNamespace(models=FakeModels())
    extractor = GeminiInvoiceExtractor(
        api_key="dummy-key", model_name="gemini-3.5-flash-lite", client=fake_client
    )

    ok, msg = extractor.verify_model_availability()
    assert ok is True
    assert "gemini-3.5-flash-lite" in msg

    result, raw_json = extractor.extract(_dummy_parsed_doc(tmp_path))
    assert captured["model"] == "gemini-3.5-flash-lite"
    assert result.supplier_name == "Acme Cloud Inc"
    assert result.supplier_tax_id == "US-94-3829102"
    assert result.due_date == "2026-12-10"
    assert result.currency == "USD"
    assert result.subtotal == 1500.0
    assert result.tax_amount == 120.0
    assert result.discount_amount == 50.0
    assert result.total_amount == 1570.0
    assert len(result.line_items) == 1
    assert result.line_items[0].tax_rate == 8.0
    assert result.invoice_number is None  # never fabricated
    assert any(w.field_name == "invoice_number" for w in result.field_warnings)
    assert any(w.field_name == "currency" for w in result.field_warnings)
    assert "Discount applied before grand total." in result.extraction_notes
    assert "Acme Cloud Inc" in raw_json


def test_extract_retries_rate_limit_and_timeout_then_succeeds(tmp_path: Path):
    payload = InvoiceExtractionSchema(
        supplier_name="Acme Inc",
        invoice_number="INV-1",
        invoice_date="2026-11-01",
        currency="USD",
        total_amount=50.0,
    ).model_dump_json()

    attempts = {"count": 0}

    class FlakyModels:
        def generate_content(self, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("429 rate limit exceeded")
            if attempts["count"] == 2:
                raise TimeoutError("Request timed out")
            return SimpleNamespace(text=payload, parsed=None)

    extractor = GeminiInvoiceExtractor(
        api_key="dummy",
        client=SimpleNamespace(models=FlakyModels()),
        max_retries=3,
        sleep_fn=lambda _: None,
    )
    result, _ = extractor.extract(_dummy_parsed_doc(tmp_path))
    assert attempts["count"] == 3
    assert result.invoice_number == "INV-1"


def test_extract_handles_invalid_json_empty_payload_and_api_errors(tmp_path: Path):
    class BadJsonModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="{not-valid-json", parsed=None)

    bad_extractor = GeminiInvoiceExtractor(
        api_key="dummy",
        client=SimpleNamespace(models=BadJsonModels()),
        max_retries=1,
    )
    with pytest.raises(AIExtractionError, match="schema validation"):
        bad_extractor.extract(_dummy_parsed_doc(tmp_path))

    class EmptyModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="", parsed=None)

    empty_extractor = GeminiInvoiceExtractor(
        api_key="dummy",
        client=SimpleNamespace(models=EmptyModels()),
        max_retries=1,
    )
    with pytest.raises(AIExtractionError, match="empty payload"):
        empty_extractor.extract(_dummy_parsed_doc(tmp_path))

    class FailingModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("400 Invalid argument: bad model")

    fail_extractor = GeminiInvoiceExtractor(
        api_key="dummy",
        client=SimpleNamespace(models=FailingModels()),
        max_retries=3,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AIExtractionError, match="Gemini API request failed"):
        fail_extractor.extract(_dummy_parsed_doc(tmp_path))
