# Smart Invoice Verifier

An AI-assisted supplier invoice verification application built for the **SmartDocs** software developer hiring challenge using **Python**, **Streamlit**, **Google Gemini API (`google-genai`)**, **PyMuPDF**, **Tesseract OCR**, **SQLite**, **Pydantic**, and **Pandas**.

Designed with strict financial guardrails: AI handles unstructured document extraction with explicit uncertainty indicators, deterministic Python rules handle all arithmetic and duplicate checks, and **human approval is always explicit and recorded in an append-only audit log**.

---

## Architecture

The project uses a **layered modular architecture** that decouples UI presentation from extraction, validation, duplicate detection, and persistence:

```text
+-------------------------------------------------------------------+
|                     Presentation Layer (Streamlit)                |
|   Upload Invoice  |  Review Queue  |  Dashboard & Export  | Audit |
+----------------------------------+--------------------------------+
                                   |
                                   v
+-------------------------------------------------------------------+
|                   Application / Service Layer                     |
|  - InvoicePipeline (orchestrates upload -> parse -> extract ->    |
|    duplicate check -> deterministic validation -> SQLite save)    |
|  - DocumentParser (PyMuPDF text/200-DPI PNG + Tesseract OCR)      |
|  - GeminiInvoiceExtractor (google-genai structured JSON output)   |
|  - InvoiceValidator (deterministic math, date, schema checks)     |
|  - DuplicateDetector (SHA-256 hash + exact key + fuzzy heuristic) |
|  - ReviewService (human edits, re-validation, explicit decisions) |
+----------------------------------+--------------------------------+
                                   |
                                   v
+-------------------------------------------------------------------+
|                     Data Access & Storage Layer                   |
|  - InvoiceRepository (SQLite CRUD, Pandas queries, append-only)   |
|  - Secure Local Storage (data/uploads/ with magic-byte checks)    |
+-------------------------------------------------------------------+
```

---

## Key Features

- **Single Invoice Upload (MVP)**: Secure upload of `.pdf`, `.png`, `.jpg`, `.jpeg`, and `.tiff` invoices with max file size limits (`10 MB` default), magic-byte inspection, filename sanitization, and built-in synthetic sample invoice runner.
- **Hybrid Document Parsing**:
  - **PyMuPDF (`pymupdf`)** extracts embedded text from native PDFs and renders 200-DPI PNG page previews.
  - **Tesseract OCR (`pytesseract`)** runs automatically on scanned/image-only PDFs and image uploads, reporting genuine word-level OCR confidence (`0–100%`).
- **Gemini Multimodal Extraction**:
  - Uses the official `google-genai` SDK with configurable `GEMINI_MODEL` (`gemini-3.5-flash-lite` default; `gemini-3.6-flash` and `gemini-3.8-flash` selectable).
  - Validates structured JSON with Pydantic (`InvoiceExtractionSchema`).
  - **No fabricated confidence scores**: Missing fields remain `null`, and uncertain/ambiguous fields emit explicit `field_warnings`.
- **Deterministic Validation Engine**:
  - Validates required fields, ISO-4217 currency codes, non-negative amounts, date validity/ordering, line-item math, line-sum reconciliation, discount bounds, grand total formula, OCR/field warnings, and high-value thresholds using configurable `ROUNDING_TOLERANCE` (default `0.02`).
- **Three-Tier Duplicate Detection**:
  1. **Exact File Hash (`EXACT_FILE_HASH`)**: SHA-256 binary comparison (`score = 1.0`).
  2. **Exact Normalized Business Key (`EXACT_INVOICE_KEY`)**: Normalized supplier name + invoice number, with supplier tax ID + invoice number fallback (`score = 1.0`).
  3. **Fuzzy Similarity Match (`FUZZY_HEURISTIC`)**: Weighted score `0.35 * vendor_sim + 0.35 * invoice_num_sim + 0.20 * amount_closeness + 0.10 * date_proximity`, where `amount_closeness = max(0.0, 1.0 - min(rel_diff / 0.10, 1.0))` (or `1.0` within tolerance) and `date_proximity = max(0.0, 1.0 - min(day_diff / 30, 1.0))`—both strictly in `[0, 1]`. Flagged as an `OPEN` warning requiring human review.
- **Side-by-Side Human Review Queue**:
  - Displays rendered source pages and raw extracted text alongside editable header fields and an editable line-item table.
  - Supports duplicate resolution (`Confirm Duplicate` or `Mark False Positive`), `Save Edits & Re-validate`, and explicit `Approve Invoice` / `Reject Invoice` decisions.
  - **Never auto-approves or authorizes payment.**
- **Append-Only SQLite Audit Log**:
  - Enforced by SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers (`RAISE(ABORT, ...)`), recording uploads, extractions, validations, field edit diffs (`before` → `after`), and reviewer decisions.
- **Pandas Analytics & Export**:
  - KPI metrics, status/vendor filtering, supplier spend charts, CSV download, and multi-sheet Excel (`.xlsx` via `openpyxl`) export.

---

## Validation Formulas

With configurable `ROUNDING_TOLERANCE` (default `0.02`):

- **Line Item Check (`MATH_LINE_ITEMS`)**:  
  `|quantity * unit_price - line_total| <= ROUNDING_TOLERANCE`
- **Line Items Sum (`MATH_LINE_SUM`)**:  
  `|sum(line_total) - subtotal| <= max(ROUNDING_TOLERANCE, line_count * ROUNDING_TOLERANCE)`
- **Discount Bounds (`MATH_DISCOUNT_BOUNDS`)**:  
  `discount_amount <= subtotal + tax_amount + ROUNDING_TOLERANCE`
- **Grand Total (`MATH_GRAND_TOTAL`)**:  
  `|(subtotal + tax_amount - discount_amount) - total_amount| <= ROUNDING_TOLERANCE`

---

## Project Structure

```text
Smart-Invoice-Verifier/
├── app.py                          # Streamlit application entry point
├── config.py                       # Configuration, thresholds, secrets/env loading
├── requirements.txt                # Python dependencies
├── packages.txt                    # System apt dependencies (tesseract-ocr) for Streamlit Cloud
├── Dockerfile                      # Optional container deployment
├── pyproject.toml                  # Pytest configuration
├── .env.example                    # Environment variable template
├── .gitignore                      # Excludes .env, secrets, data/, *.db, uploads/
├── .streamlit/config.toml          # Streamlit upload size & server settings
├── scripts/generate_samples.py     # Synthetic test invoice generator
├── sample_invoices/                # 7 synthetic sample files (PDF + scanned PNG)
├── src/
│   ├── models/schemas.py           # Pydantic schemas and enums
│   ├── db/                         # SQLite schema, triggers, repository, Pandas queries
│   ├── services/                   # Parser, AI extractor, validator, duplicate detector, pipeline, review
│   ├── utils/                      # SHA-256 hashing, normalization, secure upload checks
│   └── ui/                         # Upload, Review Queue, Dashboard & Export, Audit Log views
└── tests/                          # Pytest unit, integration, and UI verification tests
```

---

## Installation & Configuration

### 1. Prerequisites
- **Python 3.10+**
- **Tesseract OCR** (required for scanned PDFs and image uploads; native PDFs work even without Tesseract):
  - **Windows**: Install via [UB Mannheim Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) or `winget install UB-Mannheim.TesseractOCR`, then set `TESSERACT_CMD` in `.env` if not on `PATH`.
  - **macOS**: `brew install tesseract`
  - **Ubuntu/Debian**: `sudo apt-get install tesseract-ocr tesseract-ocr-eng`
- **Google Gemini API Key**: Obtain one from [Google AI Studio](https://aistudio.google.com/).

### 2. Install Dependencies
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Configure Environment
Copy `.env.example` to `.env` and add your API key (never commit `.env`):
```bash
cp .env.example .env
```
```ini
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
MAX_UPLOAD_SIZE_MB=10
ROUNDING_TOLERANCE=0.02
FUZZY_DUPLICATE_THRESHOLD=0.80
HIGH_VALUE_THRESHOLD=10000.00
```

### 4. Generate Synthetic Sample Invoices (Optional — already present in `sample_invoices/`)
```bash
python scripts/generate_samples.py
```

---

## Usage Guide

Run the Streamlit app:
```bash
streamlit run app.py
```

1. **Sidebar Configuration**: Enter your Reviewer Identity (recorded in `audit_logs`), select/verify the Gemini model (`Verify Gemini Model Availability`), and adjust rounding tolerance or duplicate thresholds if needed.
2. **1. Upload Invoice**: Upload a single PDF/PNG/JPG/TIFF invoice (or pick a synthetic file from `sample_invoices/`) and click **Extract & Verify**. Review the extracted summary, field warnings, validation issues, and duplicate alerts.
3. **2. Review Queue**: Inspect the rendered source page(s) and raw extracted text on the left alongside editable header fields and line items on the right. Resolve any duplicate alerts (`Confirm Duplicate` or `Mark False Positive`), click **Save Edits & Re-validate**, and record an explicit **Approve Invoice** or **Reject Invoice** decision.
4. **3. Dashboard & Export**: Monitor KPIs, filter invoices by status or supplier/invoice number, view status/spend charts, and export filtered CSV or Excel (`.xlsx`) reports.
5. **4. Audit Log**: Inspect the immutable, append-only history of all lifecycle actions and before/after edit diffs.

---

## Testing

Run the offline automated test suite (no real `GEMINI_API_KEY` required):
```bash
pytest -v
```
To also run the Streamlit `AppTest` check from a local shell outside sandboxed loopback restrictions:
```powershell
$env:RUN_STREAMLIT_APPTEST="1"; pytest -v tests\test_ui_and_samples.py
```

---

## Streamlit Community Cloud Deployment

1. Initialize a clean Git repository inside `Smart-Invoice-Verifier/` and push to a public or private GitHub repository (confirm `.env`, `.streamlit/secrets.toml`, `data/`, and `*.db` are untracked via `git status`):
   ```bash
   cd Smart-Invoice-Verifier
   git init
   git status
   ```
2. Sign in to [Streamlit Community Cloud](https://share.streamlit.io/) and click **New app**.
3. Select your GitHub repository, branch, and set **Main file path** to `app.py`.
4. `packages.txt` automatically installs `tesseract-ocr` and `tesseract-ocr-eng` alongside Python dependencies from `requirements.txt`.
5. Open **App Settings → Secrets** and add:
   ```toml
   GEMINI_API_KEY = "your_api_key_here"
   GEMINI_MODEL = "gemini-3.5-flash-lite"
   ```
6. Deploy and verify using the sidebar **Verify Gemini Model Availability** button and the built-in synthetic sample selector.
   - *Storage note*: Streamlit Community Cloud uses ephemeral container storage, so SQLite state and uploaded files reset when the app restarts.

### Optional Docker Deployment
```bash
docker build -t smart-invoice-verifier .
docker run -p 8501:8501 -e GEMINI_API_KEY="your_key" -v "$(pwd)/data:/app/data" smart-invoice-verifier
```
