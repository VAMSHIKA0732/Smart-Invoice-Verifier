"""End-to-end single-invoice verification pipeline orchestrator."""

from __future__ import annotations

from typing import Optional

from config import Settings
from src.db.repository import InvoiceRepository
from src.models.schemas import (
    InvoiceRecord,
    InvoiceStatus,
)
from src.services.ai_extractor import AIExtractionError, GeminiInvoiceExtractor
from src.services.document_parser import DocumentParser
from src.services.duplicate_detector import DuplicateDetector
from src.services.validator import InvoiceValidator, determine_automated_status
from src.utils.file_security import save_secure_upload
from src.utils.hashing import compute_sha256
from src.utils.normalization import (
    normalize_currency,
    normalize_invoice_number,
    normalize_supplier_name,
)


class InvoicePipeline:
    """Coordinates secure upload, parsing, AI extraction, validation, duplicate detection, and persistence."""

    def __init__(
        self,
        settings: Settings,
        repository: InvoiceRepository,
        parser: Optional[DocumentParser] = None,
        extractor: Optional[GeminiInvoiceExtractor] = None,
        validator: Optional[InvoiceValidator] = None,
        duplicate_detector: Optional[DuplicateDetector] = None,
    ) -> None:
        self.settings = settings
        self.repo = repository
        self.parser = parser or DocumentParser(
            renders_dir=settings.uploads_dir / "renders",
            tesseract_cmd=settings.tesseract_cmd,
            min_chars_per_page=settings.ocr_min_chars_per_page,
        )
        self.extractor = extractor or GeminiInvoiceExtractor(
            api_key=settings.gemini_api_key,
            model_name=settings.gemini_model,
        )
        self.validator = validator or InvoiceValidator(
            rounding_tolerance=settings.rounding_tolerance,
            high_value_threshold=settings.high_value_threshold,
            ocr_min_confidence_warning=settings.ocr_min_confidence_warning,
        )
        self.duplicate_detector = duplicate_detector or DuplicateDetector(
            fuzzy_threshold=settings.fuzzy_duplicate_threshold,
            rounding_tolerance=settings.rounding_tolerance,
        )

    def process_upload(
        self,
        *,
        filename: str,
        content: bytes,
        mime_type: str,
        actor: str = "system",
    ) -> InvoiceRecord:
        """Process one uploaded invoice file through the full verification pipeline."""
        saved_path = save_secure_upload(
            filename=filename,
            content=content,
            uploads_dir=self.settings.uploads_dir,
            max_bytes=self.settings.max_upload_bytes,
        )
        file_hash = compute_sha256(content)

        parsed_doc = self.parser.parse(
            file_path=saved_path,
            file_hash=file_hash,
            mime_type=mime_type,
            original_name=filename,
        )

        candidates = self.repo.find_candidate_invoices_for_duplicate_check()
        page_images = [p.image_path for p in parsed_doc.pages]

        try:
            extraction, raw_ai_json = self.extractor.extract(parsed_doc)
        except AIExtractionError as exc:
            # Persist document safely in EXTRACTION_FAILED state so human can still inspect/edit
            hash_duplicates = self.duplicate_detector.detect(
                file_hash=file_hash,
                supplier_name=None,
                supplier_tax_id=None,
                invoice_number=None,
                invoice_date=None,
                currency=None,
                total_amount=None,
                candidates=candidates,
            )
            failed_record = InvoiceRecord(
                file_name=filename,
                file_path=str(saved_path),
                file_hash=file_hash,
                mime_type=mime_type,
                page_count=parsed_doc.page_count,
                extraction_method=parsed_doc.extraction_method,
                raw_text=parsed_doc.raw_text,
                ai_raw_json=None,
                ocr_confidence=parsed_doc.ocr_confidence,
                extraction_notes=parsed_doc.parser_warnings + [str(exc)],
                page_image_paths=page_images,
                status=InvoiceStatus.EXTRACTION_FAILED,
                duplicate_matches=hash_duplicates,
            )
            invoice_id = self.repo.create_invoice(failed_record)
            self.repo.append_audit_log(
                invoice_id, "UPLOADED", actor, {"file_name": filename, "file_hash": file_hash}
            )
            self.repo.append_audit_log(
                invoice_id, "EXTRACTION_FAILED", actor, {"error": str(exc)}
            )
            loaded = self.repo.get_invoice(invoice_id)
            assert loaded is not None
            return loaded

        norm_vendor = normalize_supplier_name(extraction.supplier_name)
        norm_inv = normalize_invoice_number(extraction.invoice_number)
        norm_currency = normalize_currency(extraction.currency)

        duplicate_matches = self.duplicate_detector.detect(
            file_hash=file_hash,
            supplier_name=extraction.supplier_name,
            supplier_tax_id=extraction.supplier_tax_id,
            invoice_number=extraction.invoice_number,
            invoice_date=extraction.invoice_date,
            currency=norm_currency,
            total_amount=extraction.total_amount,
            candidates=candidates,
        )

        validation_issues = self.validator.validate(
            supplier_name=extraction.supplier_name,
            invoice_number=extraction.invoice_number,
            invoice_date=extraction.invoice_date,
            due_date=extraction.due_date,
            currency=norm_currency,
            subtotal=extraction.subtotal,
            tax_amount=extraction.tax_amount,
            discount_amount=extraction.discount_amount,
            total_amount=extraction.total_amount,
            line_items=extraction.line_items,
            ocr_confidence=parsed_doc.ocr_confidence,
            field_warnings=extraction.field_warnings,
            duplicate_matches=duplicate_matches,
        )

        status = determine_automated_status(validation_issues, duplicate_matches)

        record = InvoiceRecord(
            file_name=filename,
            file_path=str(saved_path),
            file_hash=file_hash,
            mime_type=mime_type,
            page_count=parsed_doc.page_count,
            supplier_name=extraction.supplier_name,
            supplier_name_normalized=norm_vendor,
            supplier_tax_id=extraction.supplier_tax_id,
            supplier_address=extraction.supplier_address,
            invoice_number=extraction.invoice_number,
            invoice_number_normalized=norm_inv,
            po_number=extraction.po_number,
            invoice_date=extraction.invoice_date,
            due_date=extraction.due_date,
            currency=norm_currency,
            subtotal=extraction.subtotal,
            tax_amount=extraction.tax_amount,
            discount_amount=extraction.discount_amount,
            total_amount=extraction.total_amount,
            extraction_method=parsed_doc.extraction_method,
            raw_text=parsed_doc.raw_text,
            ai_raw_json=raw_ai_json,
            ocr_confidence=parsed_doc.ocr_confidence,
            field_warnings=extraction.field_warnings,
            extraction_notes=extraction.extraction_notes,
            page_image_paths=page_images,
            status=status,
            line_items=extraction.line_items,
            validation_results=validation_issues,
            duplicate_matches=duplicate_matches,
        )

        invoice_id = self.repo.create_invoice(record)
        self.repo.append_audit_log(
            invoice_id,
            "UPLOADED",
            actor,
            {"file_name": filename, "file_hash": file_hash, "page_count": parsed_doc.page_count},
        )
        self.repo.append_audit_log(
            invoice_id,
            "EXTRACTED",
            actor,
            {
                "model": self.extractor.model_name,
                "extraction_method": parsed_doc.extraction_method,
                "ocr_confidence": parsed_doc.ocr_confidence,
                "warning_count": len(extraction.field_warnings),
            },
        )
        self.repo.append_audit_log(
            invoice_id,
            "VALIDATED",
            actor,
            {
                "status": status.value,
                "failed_rules": [i.rule_code for i in validation_issues if not i.passed],
            },
        )
        if duplicate_matches:
            self.repo.append_audit_log(
                invoice_id,
                "DUPLICATE_DETECTED",
                actor,
                {
                    "matches": [
                        {
                            "matched_invoice_id": m.matched_invoice_id,
                            "match_type": m.match_type.value,
                            "similarity_score": m.similarity_score,
                        }
                        for m in duplicate_matches
                    ]
                },
            )

        loaded = self.repo.get_invoice(invoice_id)
        assert loaded is not None
        return loaded
