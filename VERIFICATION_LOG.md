# Verification Log — Smart Invoice Verifier (SmartDocs Challenge)

All entries below record **only commands, tests, and checks actually executed** in this workspace, along with explicit scope and environment constraints.

---

## 1. Environment & Dependency Verification

- **Python**: `3.10.0` (`.venv` virtual environment created in workspace).
- **Installed Packages** (`requirements.txt` via `.venv\Scripts\python.exe -m pip install -r requirements.txt` + `pytest<9.0.0,>=8.3.0`):
  - `streamlit-1.65.0`, `google-genai-2.33.0`, `pymupdf-1.28.2`, `pytesseract-0.3.13`, `Pillow-12.3.0`, `pandas-2.3.3`, `pydantic-2.14.4`, `python-dotenv-1.2.4`, `openpyxl-3.1.5`, `pytest-8.4.2`.
  - *Note*: `pytest 9.2.0` hit a `dataclasses(slots=True)` issue on Python `3.10.0`, so `requirements.txt` pins `pytest>=8.3.0,<9.0.0` (`8.4.2`).
- **Gemini Model Verification**:
  - Verified via `ai.google.dev` search on `2026-12-05` that `gemini-2.5-*` is deprecated and `gemini-3.5-flash-lite` (alongside `gemini-3.6-flash` and `gemini-3.8-flash`) is an active supported Gemini API model. Set `gemini-3.5-flash-lite` as configurable default via `GEMINI_MODEL`.
- **Tesseract Binary**:
  - Not installed on this Windows host (`where.exe tesseract` and standard `Program Files` checks returned `False`).
  - `packages.txt` (`tesseract-ocr`, `tesseract-ocr-eng`) and `Dockerfile` include Tesseract for Streamlit Community Cloud and container deployments.

---

## 2. Synthetic Sample Generation Verification

Executed `.venv\Scripts\python.exe scripts\generate_samples.py` (exit code `0`):
- `sample_invoices/01_valid_acme_cloud.pdf` (clean native PDF)
- `sample_invoices/02_scanned_globex_logistics.pdf` (rasterized, rotated, noise-injected image-only PDF)
- `sample_invoices/02_scanned_globex_logistics.png` (rasterized scanned PNG image)
- `sample_invoices/03_missing_fields_northwind.pdf` (missing invoice number & date)
- `sample_invoices/04_math_error_initech.pdf` (line-item & grand-total arithmetic mismatch)
- `sample_invoices/05_duplicate_exact_hash_acme.pdf` (exact SHA-256 duplicate of sample 1)
- `sample_invoices/06_fuzzy_duplicate_acme.pdf` (near-duplicate with `LLC` suffix and `INV-2026-1O01` OCR-like typo)

---

## 3. Phase-by-Phase & Full Regression Test Results

### Phase 1 — Database Persistence & Append-Only Audit Log
Command: `.venv\Scripts\python.exe -m pytest -v tests\test_database_and_audit.py`
Result: **2 passed in 1.72s** (exit code `0`)

### Phase 2 — Human Review Workflow & Pipeline
Command: `.venv\Scripts\python.exe -m pytest -v tests\test_pipeline.py`
Result: **3 passed in 11.73s** (exit code `0`)

### Phase 3 — Streamlit UI Helpers, Excel Export & Synthetic Sample Parsing
Command: `.venv\Scripts\python.exe -m pytest -v tests\test_ui_and_samples.py`
Result: **3 passed, 1 skipped in 14.13s** (exit code `0`)

### Full Regression Suite (After Final Code Edits)
Command: `.venv\Scripts\python.exe -m pytest -v`
Result: **33 passed, 1 skipped in 13.68s** (exit code `0`)

| Test Module | Count | Outcome | Scope & Notes |
| :--- | :--- | :--- | :--- |
| `tests/test_ai_extractor.py` | 5 | PASSED | Env model/key config, missing `GEMINI_API_KEY`, full header+line extraction preserving `None` & field warnings, rate-limit/`TimeoutError` retry, invalid JSON/empty/API error handling (mocked `google-genai` client). |
| `tests/test_database_and_audit.py` | 2 | PASSED | SQLite `PRAGMA foreign_keys = ON`, orphan FK rejection, invoice/line-item/validation CRUD, Pandas DataFrames, and `BEFORE UPDATE`/`BEFORE DELETE` append-only triggers across all 6 lifecycle events. |
| `tests/test_document_parser.py` | 4 | PASSED | Native PDF extraction/rendering (`pymupdf`), mocked `pytesseract` word-level confidence aggregation, missing-Tesseract graceful degradation, corrupt file error handling. |
| `tests/test_duplicate_detector.py` | 6 | PASSED | Bounded `[0, 1]` `compute_amount_closeness` & `compute_date_proximity`, Tier 1 hash match, Tier 2 normalized vendor+invoice# & tax ID fallback, Tier 3 fuzzy OCR-typo warning (`OPEN`), safe `None` handling. |
| `tests/test_file_security_and_norm.py` | 5 | PASSED | SHA-256 hashing, vendor/invoice#/tax ID/currency normalization, upload size/extension/magic-byte & path-traversal checks. |
| `tests/test_pipeline.py` | 3 | PASSED | Never auto-approves/auto-rejects, explicit human approval/rejection with actor/notes/timestamp, field + line-item edits with re-validation & before/after audit diff, missing API key `EXTRACTION_FAILED` persistence. |
| `tests/test_ui_and_samples.py` | 4 | 3 PASSED, 1 SKIPPED | Real parsing of all 7 synthetic sample files, `openpyxl` `.xlsx` workbook generation, UI helpers + `app.py` import passed. `test_streamlit_apptest_renders` skipped when `RUN_STREAMLIT_APPTEST != 1` (sandbox blocks Windows `asyncio` `socket.socketpair()`). |
| `tests/test_validator.py` | 5 | PASSED | `READY_FOR_REVIEW` routing, `±0.02` rounding tolerance boundaries, missing fields/dates/warnings, discount bounds/negative amounts/grand-total mismatch, exact vs. fuzzy duplicate warning routing (`DUP_FUZZY_WARNING` → `NEEDS_REVIEW`). |

---

## 4. Manual Verification Checklist & Known Limitations

### Manual Checks Remaining (Require Local Browser / Live Credentials)
| Check | Status | How to Verify |
| :--- | :--- | :--- |
| Live Gemini API extraction (`gemini-3.5-flash-lite`) | Not executed (`GEMINI_API_KEY` not set) | Add key to `.env`, run `streamlit run app.py`, click **Verify Gemini Model Availability**, and process `01_valid_acme_cloud.pdf`. |
| Live Tesseract OCR on scanned invoice | Not executed (`tesseract.exe` not installed locally) | Install Tesseract (or deploy to Streamlit Cloud via `packages.txt`) and process `02_scanned_globex_logistics.pdf`. |
| Interactive Streamlit browser / `AppTest` UI run | `AppTest` skipped in sandbox (`socket.socketpair()` blocked) | Run `$env:RUN_STREAMLIT_APPTEST="1"; .venv\Scripts\python.exe -m pytest -v tests\test_ui_and_samples.py` and `streamlit run app.py` locally. |

### Known Limitations
1. **No Live API Key in Test Environment**: `GeminiInvoiceExtractor` tests ran offline with mocked `google-genai` client payloads.
2. **No Local Tesseract Binary**: OCR extraction and confidence aggregation were tested via mocked `pytesseract` outputs and missing-Tesseract graceful degradation; native PDF parsing and image rendering ran against real PyMuPDF/Pillow libraries.
3. **Ephemeral Cloud Storage**: On Streamlit Community Cloud, SQLite (`data/invoices.db`) and `data/uploads/` reset on container restart; Docker volume mounting or managed DB/object storage is required for persistent cloud hosting.
4. **SmartDocs Rubric Alignment**: If the SmartDocs challenge prompt specifies additional exact headings or filenames beyond `README.md`, `QUESTIONS_AND_ASSUMPTIONS.md`, and `VERIFICATION_LOG.md`, share them to align 1:1.
