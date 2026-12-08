"""Google Gemini API structured invoice extractor using the google-genai SDK."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Optional

from google import genai
from google.genai import types
from pydantic import ValidationError

from config import get_gemini_api_key
from src.models.schemas import FieldWarning, InvoiceExtractionSchema, ParsedDocument
from src.utils.normalization import normalize_currency


class AIExtractionError(RuntimeError):
    """Base error for Gemini extraction failures."""


class MissingApiKeyError(AIExtractionError):
    """Raised when GEMINI_API_KEY is not configured."""


_SYSTEM_PROMPT = """You are a meticulous financial document extraction engine.
Extract invoice header fields and line items from the provided invoice page image(s) and OCR/PDF text.

Strict accuracy rules:
1. Extract ONLY information visibly present in the document.
2. If any field is absent, unreadable, or blank, return null for that field. NEVER guess or fabricate values.
3. Do NOT fabricate numeric confidence scores. Instead, add an entry to `field_warnings` for any field that is missing, blurry, partially cut off, has an ambiguous date format (e.g., 03/04/2026), or required currency inference from a symbol like "$".
4. Normalize dates to YYYY-MM-DD when unambiguous. If ambiguous, preserve null or add a clear field warning explaining the ambiguity.
5. Keep `discount_amount` as a positive number if a discount is shown, and `currency` as a 3-letter ISO-4217 code (e.g., USD, EUR, INR, GBP).
6. Extract every line item row accurately with description, quantity, unit_price, tax_rate (if shown), and line_total.
"""


class GeminiInvoiceExtractor:
    """Extracts structured invoice fields using Gemini multimodal structured output."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: str = "gemini-3.5-flash-lite",
        client: Optional[Any] = None,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        resolved_key = get_gemini_api_key() if api_key is None else api_key
        self.api_key = (resolved_key or "").strip()
        self.model_name = model_name
        self._client = client
        self.max_retries = max(1, max_retries)
        self.sleep_fn = sleep_fn

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise MissingApiKeyError(
                "GEMINI_API_KEY is not set. Add it in .env, environment variables, or Streamlit Secrets."
            )
        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def verify_model_availability(self) -> tuple[bool, str]:
        """Verify that the API key is present and the configured Gemini model is reachable."""
        try:
            client = self._get_client()
            model_info = client.models.get(model=self.model_name)
            display = getattr(model_info, "name", self.model_name)
            return True, f"Verified Gemini model availability: {display}"
        except MissingApiKeyError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, f"Gemini model check failed for '{self.model_name}': {exc}"

    def extract(self, parsed_doc: ParsedDocument) -> tuple[InvoiceExtractionSchema, str]:
        """Run Gemini structured extraction over rendered page images and extracted text."""
        client = self._get_client()

        contents: list[Any] = [
            self._build_text_prompt(parsed_doc),
        ]
        # Attach up to 5 rendered page PNGs for multimodal visual grounding
        for page in parsed_doc.pages[:5]:
            img_path = Path(page.image_path)
            if img_path.exists():
                contents.append(
                    types.Part.from_bytes(
                        data=img_path.read_bytes(),
                        mime_type="image/png",
                    )
                )

        config = types.GenerateContentConfig(
            system_instruction=_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=InvoiceExtractionSchema,
            temperature=0.0,
        )

        last_exc: Optional[Exception] = None
        response: Any = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=self.model_name,
                    contents=contents,
                    config=config,
                )
                break
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries and self._is_transient_error(exc):
                    self.sleep_fn(float(2 ** (attempt - 1)))
                    continue
                raise AIExtractionError(
                    f"Gemini API request failed ({self.model_name}): {exc}"
                ) from exc

        if response is None:
            raise AIExtractionError(f"Gemini API returned no response: {last_exc}")

        raw_text = (getattr(response, "text", None) or "").strip()
        parsed_obj = getattr(response, "parsed", None)

        try:
            if isinstance(parsed_obj, InvoiceExtractionSchema):
                extraction = parsed_obj
                if not raw_text:
                    raw_text = extraction.model_dump_json(indent=2)
            elif isinstance(parsed_obj, dict):
                extraction = InvoiceExtractionSchema.model_validate(parsed_obj)
                if not raw_text:
                    raw_text = extraction.model_dump_json(indent=2)
            elif raw_text:
                cleaned_json = self._strip_markdown_fences(raw_text)
                extraction = InvoiceExtractionSchema.model_validate_json(cleaned_json)
            else:
                raise AIExtractionError("Gemini API returned an empty payload.")
        except (ValidationError, ValueError) as exc:
            raise AIExtractionError(
                f"Gemini response failed schema validation: {exc}"
            ) from exc

        extraction = self._post_process(extraction, parsed_doc)
        return extraction, raw_text or extraction.model_dump_json(indent=2)

    @staticmethod
    def _build_text_prompt(parsed_doc: ParsedDocument) -> str:
        ocr_note = (
            f"OCR mean word confidence: {parsed_doc.ocr_confidence:.1f}%"
            if parsed_doc.ocr_confidence is not None
            else "Native PDF text extracted (OCR not required)."
        )
        warnings_block = (
            "\n".join(f"- {w}" for w in parsed_doc.parser_warnings)
            if parsed_doc.parser_warnings
            else "None"
        )
        text_excerpt = (parsed_doc.raw_text or "[No text extracted; inspect attached page image(s)]")[:15000]

        return (
            f"Filename: {parsed_doc.file_name}\n"
            f"Pages: {parsed_doc.page_count}\n"
            f"Extraction method: {parsed_doc.extraction_method}\n"
            f"{ocr_note}\n"
            f"Parser warnings:\n{warnings_block}\n\n"
            f"Extracted Document Text:\n"
            f"---\n{text_excerpt}\n---"
        )

    @staticmethod
    def _strip_markdown_fences(text: str) -> str:
        stripped = text.strip()
        if stripped.startswith("```"):
            lines = stripped.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            return "\n".join(lines).strip()
        return stripped

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        if isinstance(exc, (TimeoutError, ConnectionError)):
            return True
        msg = str(exc).lower()
        transient_markers = (
            "429",
            "rate limit",
            "resource exhausted",
            "quota",
            "timeout",
            "timed out",
            "deadline",
            "unavailable",
            "500",
            "502",
            "503",
            "504",
            "temporarily",
        )
        return any(m in msg for m in transient_markers)

    @staticmethod
    def _post_process(
        extraction: InvoiceExtractionSchema, parsed_doc: ParsedDocument
    ) -> InvoiceExtractionSchema:
        extraction.currency = normalize_currency(extraction.currency)

        existing_warn_fields = {w.field_name for w in extraction.field_warnings}
        critical_fields = [
            "supplier_name",
            "invoice_number",
            "invoice_date",
            "currency",
            "total_amount",
        ]
        for field_name in critical_fields:
            val = getattr(extraction, field_name)
            if (val is None or (isinstance(val, str) and not val.strip())) and field_name not in existing_warn_fields:
                extraction.field_warnings.append(
                    FieldWarning(
                        field_name=field_name,
                        reason="Missing or not detected in source document; requires human entry.",
                    )
                )

        if parsed_doc.parser_warnings:
            for pw in parsed_doc.parser_warnings:
                if pw not in extraction.extraction_notes:
                    extraction.extraction_notes.append(pw)

        return extraction
