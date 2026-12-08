# The Invoice That Almost Got Paid — Kotlo Buddi Vamshika

## The problem, in my words

The goal of this challenge is to build an AI-assisted invoice verification system that helps finance teams identify incorrect, incomplete, or duplicate supplier invoices before they are processed.

Invoice information can come from digital PDFs or scanned documents. Manually checking every field, calculation, and duplicate invoice can be time-consuming and error-prone.

My solution combines AI-based information extraction with deterministic Python validation rules and human review.

The main principle is that **AI can assist with extraction, but it must never make the final financial approval decision.**

## Questions I asked (and the answers), and questions I'd still ask

### Questions considered during implementation

**1. How should the application handle scanned invoices?**

Answer: Use Tesseract OCR when a PDF does not contain sufficient embedded text. Use PyMuPDF for native PDF text extraction.

**2. What happens when the AI cannot identify an invoice field?**

Answer: Keep the missing field as null and report a warning instead of inventing information.

**3. How should duplicate invoices be detected?**

Answer: Use three levels of detection:
- SHA-256 file hash comparison.
- Normalized supplier name and invoice number matching.
- Fuzzy similarity matching.

**4. Should AI automatically approve invoices?**

Answer: No. All approval and rejection decisions require an explicit human reviewer.

**5. How should invoice calculations be verified?**

Answer: Use deterministic Python validation rules to check line-item calculations, subtotal, tax, discount, and grand total.

### Questions I'd still ask

- How should credit notes and revised invoices be handled?
- Should the system support multiple currencies and exchange rates?
- Should it integrate with existing ERP or accounting systems?
- What authentication and role-based permissions are required for finance reviewers?
- What retention and privacy policies should apply to uploaded invoices?

## Assumptions I made

1. The MVP processes one invoice at a time.
2. Each invoice uses a single currency.
3. Missing or uncertain fields should remain null rather than being guessed.
4. A configurable rounding tolerance of 0.02 is used for financial calculations.
5. Duplicate detection should identify potential matches, but a human reviewer must resolve uncertain cases.
6. AI extraction results must be checked using deterministic validation rules.
7. Rejected invoices should not automatically prevent corrected resubmissions.
8. Tesseract OCR may not be available in every environment, so the application should handle its absence gracefully.
9. Synthetic sample invoices are used for testing instead of confidential supplier documents.
10. SQLite and local file storage are sufficient for the MVP.

## What I built and how to run it

### Project overview

Smart Invoice Verifier is an AI-assisted invoice verification application built using:

- Python
- Streamlit
- Google Gemini API (`google-genai`)
- PyMuPDF
- Tesseract OCR
- Pydantic
- SQLite
- Pandas
- Pytest

### Key features

**1. Hybrid Document Parsing**
- Extracts embedded text from PDFs using PyMuPDF.
- Uses Tesseract OCR for scanned PDFs and image uploads.
- Applies image preprocessing to improve OCR extraction.
- Supports multiple pages.

**2. Gemini AI Extraction**
- Extracts structured invoice information using Google Gemini.
- Uses Pydantic schemas to validate extracted data.
- Reports missing and uncertain fields through warnings.
- Does not fabricate missing information.

**3. Deterministic Invoice Validation**
- Checks required invoice fields.
- Validates dates and currency codes.
- Checks line-item calculations.
- Validates subtotal, tax, discount, and grand total.
- Uses a configurable rounding tolerance.

**4. Three-Tier Duplicate Detection**
- Exact file hash comparison using SHA-256.
- Exact normalized supplier and invoice number matching.
- Fuzzy similarity-based duplicate detection.

**5. Human Review Workflow**
- Displays extracted invoice information alongside source documents.
- Allows reviewers to edit invoice fields.
- Supports re-validation after edits.
- Provides explicit Approve Invoice and Reject Invoice actions.
- Never automatically authorizes payments.

**6. Append-Only Audit Log**
- Stores invoice lifecycle events.
- Records reviewer decisions and notes.
- Uses SQLite triggers to prevent audit record updates and deletions.

**7. Dashboard and Export**
- Displays invoice statistics.
- Shows invoice status and supplier spending.
- Supports CSV and Excel exports.

### Project structure

```text
Smart-Invoice-Verifier/
│
├── app.py
├── config.py
├── requirements.txt
├── packages.txt
├── Dockerfile
├── .env.example
├── .gitignore
├── README.md
│
├── sample_invoices/
├── scripts/
│   └── generate_samples.py
│
├── src/
│   ├── db/
│   ├── models/
│   ├── services/
│   ├── ui/
│   └── utils/
│
└── tests/
```

### How to run locally

**Prerequisites**
- Python 3.10 or higher.
- Tesseract OCR.
- Google Gemini API key.

**1. Clone the repository**

```bash
git clone https://github.com/VAMSHIKA0732/Smart-Invoice-Verifier.git
cd Smart-Invoice-Verifier
```

**2. Create a virtual environment**

Windows:

```powershell
python -m venv .venv
.venv\Scripts\activate
```

**3. Install dependencies**

```bash
pip install -r requirements.txt
```

**4. Configure environment variables**

Copy `.env.example` to `.env` and configure:

```text
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
MAX_UPLOAD_SIZE_MB=10
ROUNDING_TOLERANCE=0.02
FUZZY_DUPLICATE_THRESHOLD=0.80
HIGH_VALUE_THRESHOLD=10000.00
```

Never commit your actual `.env` file or API key.

**5. Run the application**

```bash
python -m streamlit run app.py
```

Open the local URL displayed in the terminal.

## How I checked it works

I used automated tests and sample invoices to verify the application.

Testing covers:

- AI extraction and structured output validation.
- Native PDF text extraction and scanned document OCR.
- Invoice field and arithmetic validation.
- Exact and fuzzy duplicate detection.
- Database operations and audit logging.
- Human approval and rejection workflows.
- CSV and Excel export.
- UI and sample invoice behavior.

Run the test suite:

```powershell
python -m pytest -v
```

For the optional Streamlit AppTest:

```powershell
$env:RUN_STREAMLIT_APPTEST="1"
pytest -v tests\test_ui_and_samples.py
```

Sample invoices include:
- Valid Acme Cloud invoice.
- Scanned Globex Logistics invoice.
- Northwind invoice with missing fields.
- Initech invoice with a mathematical error.
- Exact duplicate Acme invoice.
- Fuzzy duplicate Acme invoice.

## How I used AI tools

I used AI tools as development assistants throughout the project.

**Antigravity**
- Assisted with project implementation and code generation.
- Helped debug document parsing and OCR issues.
- Assisted with test development and code improvements.

**ChatGPT**
- Helped plan the application architecture.
- Provided guidance on Python implementation and debugging.
- Helped understand Git, GitHub, and deployment steps.
- Assisted with documentation and project organization.

**Google Gemini API**
- Integrated into the application for structured invoice information extraction.
- Used to convert unstructured invoice content into structured data.

I reviewed the implementation and tested the application using sample invoices. AI-generated extraction results are not trusted as final financial decisions; deterministic validation and human review remain essential.

**Total development time:** [Enter your actual total hours spent on the challenge.]

## What I'd do next with more time

- Add batch invoice processing.
- Improve OCR accuracy for different invoice layouts and languages.
- Add multi-currency support.
- Integrate with ERP and accounting platforms.
- Add authentication and role-based reviewer permissions.
- Introduce cloud database storage and secure document management.
- Improve dashboard analytics and reporting.
- Expand automated testing and deployment monitoring.

## Demo: 3–5 minute video

**GitHub Repository:**  
https://github.com/VAMSHIKA0732/Smart-Invoice-Verifier

**Live Application:**  
(https://smart-invoice-verifier.streamlit.app/)

**Demo Video:**  
https://drive.google.com/file/d/1LABMPp75-FDv1OGN_YccM_UFHJQfalA6/view?usp=sharing

