"""Pydantic domain schemas and enums for invoice extraction, validation, and review."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class InvoiceStatus(str, Enum):
    """Lifecycle statuses for invoices. Human approval is always explicit."""

    PENDING = "PENDING"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    DUPLICATE_FLAGGED = "DUPLICATE_FLAGGED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ValidationSeverity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class DuplicateMatchType(str, Enum):
    EXACT_FILE_HASH = "EXACT_FILE_HASH"
    EXACT_INVOICE_KEY = "EXACT_INVOICE_KEY"
    FUZZY_HEURISTIC = "FUZZY_HEURISTIC"


class DuplicateResolution(str, Enum):
    OPEN = "OPEN"
    CONFIRMED_DUPLICATE = "CONFIRMED_DUPLICATE"
    FALSE_POSITIVE = "FALSE_POSITIVE"


class LineItemExtraction(BaseModel):
    """Single invoice line item extracted from a document or edited by a reviewer."""

    description: Optional[str] = Field(
        default=None, description="Item or service description as printed on the invoice."
    )
    quantity: Optional[float] = Field(
        default=None, description="Numeric quantity, or null if not printed."
    )
    unit_price: Optional[float] = Field(
        default=None, description="Numeric unit price before line total, or null if missing."
    )
    tax_rate: Optional[float] = Field(
        default=None, description="Tax percentage for this line if explicitly shown, else null."
    )
    line_total: Optional[float] = Field(
        default=None, description="Numeric line total amount, or null if missing."
    )


class FieldWarning(BaseModel):
    """Explicit uncertainty indicator for a specific extracted field."""

    field_name: str = Field(
        description="Name of the field with uncertainty (e.g., invoice_date, total_amount)."
    )
    reason: str = Field(
        description="Specific reason for uncertainty (e.g., blurry print, ambiguous date format, missing)."
    )


class InvoiceExtractionSchema(BaseModel):
    """Structured schema used with Gemini structured output. Never stores fabricated confidence."""

    supplier_name: Optional[str] = Field(
        default=None, description="Legal or trading name of the supplier/vendor, or null."
    )
    supplier_tax_id: Optional[str] = Field(
        default=None, description="Supplier VAT/GST/EIN/TIN tax identifier if shown, else null."
    )
    supplier_address: Optional[str] = Field(
        default=None, description="Supplier billing address if shown, else null."
    )
    invoice_number: Optional[str] = Field(
        default=None, description="Invoice identifier/number exactly as printed, or null."
    )
    po_number: Optional[str] = Field(
        default=None, description="Purchase order reference if shown, else null."
    )
    invoice_date: Optional[str] = Field(
        default=None, description="Invoice issue date normalized to YYYY-MM-DD, or null."
    )
    due_date: Optional[str] = Field(
        default=None, description="Payment due date normalized to YYYY-MM-DD, or null."
    )
    currency: Optional[str] = Field(
        default=None, description="3-letter ISO-4217 currency code (e.g. USD, EUR, INR), or null."
    )
    subtotal: Optional[float] = Field(
        default=None, description="Numeric subtotal before tax/discount, or null if not printed."
    )
    tax_amount: Optional[float] = Field(
        default=None, description="Numeric total tax amount, or null if not printed."
    )
    discount_amount: Optional[float] = Field(
        default=None, description="Numeric discount amount (positive number), or null if not printed."
    )
    total_amount: Optional[float] = Field(
        default=None, description="Numeric grand total amount due, or null if not printed."
    )
    line_items: list[LineItemExtraction] = Field(
        default_factory=list, description="Extracted invoice line items."
    )
    field_warnings: list[FieldWarning] = Field(
        default_factory=list,
        description="Explicit field-level uncertainty warnings whenever text is unclear, ambiguous, or missing.",
    )
    extraction_notes: list[str] = Field(
        default_factory=list,
        description="Document-level extraction observations (e.g., multi-page split, low scan quality).",
    )


class ParsedPage(BaseModel):
    """Parsed content and rendered preview image metadata for one page."""

    page_number: int
    text: str
    ocr_used: bool
    ocr_confidence: Optional[float] = None
    image_path: str


class ParsedDocument(BaseModel):
    """Unified output of PyMuPDF + Tesseract parsing."""

    file_name: str
    file_path: str
    file_hash: str
    mime_type: str
    page_count: int
    extraction_method: str
    raw_text: str
    ocr_confidence: Optional[float] = None
    pages: list[ParsedPage] = Field(default_factory=list)
    parser_warnings: list[str] = Field(default_factory=list)


class ValidationIssue(BaseModel):
    """Result of a single deterministic validation rule."""

    rule_code: str
    severity: ValidationSeverity
    passed: bool
    field_name: Optional[str] = None
    message: str


class DuplicateMatchRecord(BaseModel):
    """Detected duplicate relationship between two invoices."""

    id: Optional[int] = None
    invoice_id: Optional[int] = None
    matched_invoice_id: int
    matched_invoice_number: Optional[str] = None
    matched_supplier_name: Optional[str] = None
    matched_invoice_date: Optional[str] = None
    matched_total_amount: Optional[float] = None
    matched_status: Optional[str] = None
    match_type: DuplicateMatchType
    similarity_score: float
    match_reason: str
    resolution_status: DuplicateResolution = DuplicateResolution.OPEN
    created_at: Optional[str] = None


class AuditEventRecord(BaseModel):
    """Append-only audit log entry."""

    id: Optional[int] = None
    invoice_id: int
    action: str
    actor: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[str] = None


class InvoiceRecord(BaseModel):
    """Complete persisted invoice record including line items, validations, and duplicates."""

    id: Optional[int] = None
    file_name: str
    file_path: str
    file_hash: str
    mime_type: str
    page_count: int = 1
    supplier_name: Optional[str] = None
    supplier_name_normalized: str = ""
    supplier_tax_id: Optional[str] = None
    supplier_address: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_number_normalized: str = ""
    po_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    currency: Optional[str] = None
    subtotal: Optional[float] = None
    tax_amount: Optional[float] = None
    discount_amount: Optional[float] = None
    total_amount: Optional[float] = None
    extraction_method: str = "unknown"
    raw_text: str = ""
    ai_raw_json: Optional[str] = None
    ocr_confidence: Optional[float] = None
    field_warnings: list[FieldWarning] = Field(default_factory=list)
    extraction_notes: list[str] = Field(default_factory=list)
    page_image_paths: list[str] = Field(default_factory=list)
    status: InvoiceStatus = InvoiceStatus.PENDING
    reviewer_notes: Optional[str] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    line_items: list[LineItemExtraction] = Field(default_factory=list)
    validation_results: list[ValidationIssue] = Field(default_factory=list)
    duplicate_matches: list[DuplicateMatchRecord] = Field(default_factory=list)
