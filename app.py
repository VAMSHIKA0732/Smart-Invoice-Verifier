"""Streamlit entry point for Smart Invoice Verifier."""

from __future__ import annotations

import streamlit as st

from config import SUPPORTED_GEMINI_MODELS, Settings, load_settings
from src.db.database import init_db
from src.db.repository import InvoiceRepository
from src.services.ai_extractor import GeminiInvoiceExtractor
from src.services.document_parser import DocumentParser, resolve_tesseract_cmd
from src.services.duplicate_detector import DuplicateDetector
from src.services.pipeline import InvoicePipeline
from src.services.review_service import ReviewService
from src.services.validator import InvoiceValidator
from src.ui.audit_view import render_audit_view
from src.ui.dashboard_view import render_dashboard_view
from src.ui.review_view import render_review_view
from src.ui.upload_view import render_upload_view


def build_app_services(
    settings: Settings,
    *,
    selected_model: str | None = None,
    rounding_tol: float | None = None,
    fuzzy_thresh: float | None = None,
    high_val_thresh: float | None = None,
) -> tuple[InvoiceRepository, GeminiInvoiceExtractor, InvoicePipeline, ReviewService]:
    """Construct repository, extractor, pipeline, and review service from one Settings object."""
    init_db(settings.db_path)
    repo = InvoiceRepository(settings.db_path)

    eff_model = selected_model or settings.gemini_model
    eff_tol = settings.rounding_tolerance if rounding_tol is None else rounding_tol
    eff_fuzzy = settings.fuzzy_duplicate_threshold if fuzzy_thresh is None else fuzzy_thresh
    eff_high = settings.high_value_threshold if high_val_thresh is None else high_val_thresh

    extractor = GeminiInvoiceExtractor(
        api_key=settings.gemini_api_key,
        model_name=eff_model,
    )
    validator = InvoiceValidator(
        rounding_tolerance=eff_tol,
        high_value_threshold=eff_high,
        ocr_min_confidence_warning=settings.ocr_min_confidence_warning,
    )
    duplicate_detector = DuplicateDetector(
        fuzzy_threshold=eff_fuzzy,
        rounding_tolerance=eff_tol,
    )
    parser = DocumentParser(
        renders_dir=settings.uploads_dir / "renders",
        tesseract_cmd=settings.tesseract_cmd,
        min_chars_per_page=settings.ocr_min_chars_per_page,
    )
    pipeline = InvoicePipeline(
        settings=settings,
        repository=repo,
        parser=parser,
        extractor=extractor,
        validator=validator,
        duplicate_detector=duplicate_detector,
    )
    review_service = ReviewService(repository=repo, validator=validator)
    return repo, extractor, pipeline, review_service


def main() -> None:
    st.set_page_config(
        page_title="Smart Invoice Verifier",
        page_icon="🧾",
        layout="wide",
    )

    settings = load_settings()

    st.title("Smart Invoice Verifier")
    st.caption(
        "AI-assisted supplier invoice extraction, deterministic verification, 3-tier duplicate detection, and human-in-the-loop approval."
    )

    with st.sidebar:
        st.header("Configuration & Health")
        reviewer_name = st.text_input(
            "Reviewer Identity",
            value="finance.reviewer",
            help="Recorded in the append-only audit log for edits and approvals.",
        ).strip() or "finance.reviewer"

        model_choices = list(dict.fromkeys([settings.gemini_model, *SUPPORTED_GEMINI_MODELS]))
        selected_model = st.selectbox(
            "Gemini Model",
            options=model_choices,
            index=0,
            help="Configurable Gemini model used for structured invoice extraction.",
        )

        rounding_tol = st.number_input(
            "Rounding Tolerance",
            min_value=0.0,
            max_value=5.0,
            value=float(settings.rounding_tolerance),
            step=0.01,
            format="%.2f",
        )
        fuzzy_thresh = st.slider(
            "Fuzzy Duplicate Threshold",
            min_value=0.50,
            max_value=0.99,
            value=float(settings.fuzzy_duplicate_threshold),
            step=0.01,
        )
        high_val_thresh = st.number_input(
            "High-Value Review Threshold",
            min_value=0.0,
            value=float(settings.high_value_threshold),
            step=500.0,
        )

        st.divider()
        if settings.gemini_api_key:
            st.success("GEMINI_API_KEY: Configured")
        else:
            st.error("GEMINI_API_KEY: Missing")
            st.caption("Set `GEMINI_API_KEY` in `.env` or Streamlit Secrets.")

        tess_path = resolve_tesseract_cmd(settings.tesseract_cmd)
        if tess_path:
            st.success("Tesseract OCR: Available")
        else:
            st.warning("Tesseract OCR: Not found on PATH")
            st.caption("Native PDFs still work; scanned files fall back to Gemini image vision.")

        repo, extractor, pipeline, review_service = build_app_services(
            settings,
            selected_model=selected_model,
            rounding_tol=rounding_tol,
            fuzzy_thresh=fuzzy_thresh,
            high_val_thresh=high_val_thresh,
        )
        if st.button("Verify Gemini Model Availability"):
            ok, msg = extractor.verify_model_availability()
            if ok:
                st.success(msg)
            else:
                st.error(msg)

    tab_upload, tab_review, tab_dash, tab_audit = st.tabs(
        ["1. Upload Invoice", "2. Review Queue", "3. Dashboard & Export", "4. Audit Log"]
    )

    with tab_upload:
        render_upload_view(pipeline=pipeline, settings=settings, actor=reviewer_name)
    with tab_review:
        render_review_view(repo=repo, review_service=review_service, actor=reviewer_name)
    with tab_dash:
        render_dashboard_view(repo=repo)
    with tab_audit:
        render_audit_view(repo=repo)


if __name__ == "__main__":
    main()
