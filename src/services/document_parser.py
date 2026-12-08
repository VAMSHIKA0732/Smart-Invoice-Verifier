"""Hybrid document parser using PyMuPDF (native PDF text & rendering) and Tesseract OCR."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

import pymupdf
import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

from src.models.schemas import ParsedDocument, ParsedPage


class DocumentParseError(RuntimeError):
    """Raised when a document cannot be opened, decoded, or rendered."""


_OCR_CONFIG = "--oem 3 --psm 3 -c preserve_interword_spaces=1"
_MIN_OCR_WIDTH_PX = 1800
_PDF_RENDER_DPI = 250


def resolve_tesseract_cmd(configured_cmd: Optional[str] = None) -> Optional[str]:
    """Locate the Tesseract executable from config, PATH, or standard install paths."""
    if configured_cmd and Path(configured_cmd).is_file():
        return configured_cmd

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path

    common_paths = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path("/usr/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
    ]
    for candidate in common_paths:
        if candidate.is_file():
            return str(candidate)
    return None


def _preprocess_for_ocr(img: Image.Image) -> Image.Image:
    """Convert to high-contrast grayscale and upscale small scans for full-page OCR."""
    gray = ImageOps.grayscale(img)
    contrasted = ImageOps.autocontrast(gray, cutoff=1)
    width, height = contrasted.size
    if width > 0 and width < _MIN_OCR_WIDTH_PX:
        scale = _MIN_OCR_WIDTH_PX / float(width)
        new_size = (int(round(width * scale)), int(round(height * scale)))
        contrasted = contrasted.resize(new_size, Image.Resampling.BICUBIC)
    return contrasted


def _reconstruct_text_from_tsv_dict(data: dict) -> str:
    """Reconstruct full-page reading-order text from Tesseract image_to_data output."""
    words = data.get("text", [])
    blocks = data.get("block_num", [])
    pars = data.get("par_num", [])
    lines = data.get("line_num", [])

    if not words:
        return ""

    # Fallback when mocked data only supplies text/conf without layout coordinates
    if not (len(blocks) == len(words) and len(pars) == len(words) and len(lines) == len(words)):
        return " ".join(str(w).strip() for w in words if str(w).strip()).strip()

    grouped_lines: dict[tuple[int, int, int], list[str]] = {}
    for blk, par, line, word in zip(blocks, pars, lines, words):
        token = str(word).strip()
        if not token:
            continue
        key = (int(blk), int(par), int(line))
        grouped_lines.setdefault(key, []).append(token)

    ordered_lines: list[str] = []
    prev_block: Optional[int] = None
    for (blk, _par, _line), tokens in sorted(grouped_lines.items()):
        if prev_block is not None and blk != prev_block:
            ordered_lines.append("")
        ordered_lines.append(" ".join(tokens))
        prev_block = blk
    return "\n".join(ordered_lines).strip()


def _run_tesseract_ocr(
    image_path: Path, tesseract_cmd: Optional[str]
) -> tuple[str, Optional[float], Optional[str]]:
    """Run full-page Tesseract OCR on an image and return (text, mean_confidence, warning)."""
    if not tesseract_cmd:
        return (
            "",
            None,
            "Tesseract OCR executable not found on system; OCR text and confidence are unavailable.",
        )

    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    try:
        with Image.open(image_path) as img:
            proc_img = _preprocess_for_ocr(img)
            string_text = pytesseract.image_to_string(
                proc_img, config=_OCR_CONFIG
            ).strip()
            data = pytesseract.image_to_data(
                proc_img, config=_OCR_CONFIG, output_type=pytesseract.Output.DICT
            )
    except Exception as exc:
        return "", None, f"Tesseract OCR failed on {image_path.name}: {exc}"

    reconstructed_text = _reconstruct_text_from_tsv_dict(data)
    text = string_text if len(string_text) >= len(reconstructed_text) else reconstructed_text

    confidences: list[float] = []
    for raw_conf, word in zip(data.get("conf", []), data.get("text", [])):
        if not str(word).strip():
            continue
        try:
            val = float(raw_conf)
            if 0.0 <= val <= 100.0:
                confidences.append(val)
        except (TypeError, ValueError):
            continue

    mean_conf = round(sum(confidences) / len(confidences), 2) if confidences else None
    return text, mean_conf, None


class DocumentParser:
    """Extracts text, OCR confidence, and PNG page previews from PDFs and images."""

    def __init__(
        self,
        renders_dir: Path,
        tesseract_cmd: Optional[str] = None,
        min_chars_per_page: int = 50,
    ) -> None:
        self.renders_dir = renders_dir
        self.tesseract_cmd = resolve_tesseract_cmd(tesseract_cmd)
        self.min_chars_per_page = min_chars_per_page

    def parse(
        self,
        file_path: Path,
        file_hash: str,
        mime_type: str,
        original_name: Optional[str] = None,
    ) -> ParsedDocument:
        """Parse a PDF or image file into text, page renders, and OCR confidence."""
        if not file_path.exists():
            raise DocumentParseError(f"File does not exist: {file_path}")

        self.renders_dir.mkdir(parents=True, exist_ok=True)
        suffix = file_path.suffix.lower()
        display_name = original_name or file_path.name

        if suffix == ".pdf":
            return self._parse_pdf(file_path, display_name, file_hash, mime_type)
        return self._parse_image(file_path, display_name, file_hash, mime_type)

    def _parse_pdf(
        self, file_path: Path, display_name: str, file_hash: str, mime_type: str
    ) -> ParsedDocument:
        try:
            doc = pymupdf.open(str(file_path))
        except Exception as exc:
            raise DocumentParseError(f"Unable to open PDF '{display_name}': {exc}") from exc

        if doc.is_encrypted:
            doc.close()
            raise DocumentParseError(f"PDF '{display_name}' is password-protected.")
        if len(doc) == 0:
            doc.close()
            raise DocumentParseError(f"PDF '{display_name}' contains zero pages.")

        pages: list[ParsedPage] = []
        warnings: list[str] = []
        used_native = False
        used_ocr = False
        ocr_conf_values: list[float] = []

        try:
            stem = file_path.stem
            zoom = pymupdf.Matrix(_PDF_RENDER_DPI / 72, _PDF_RENDER_DPI / 72)
            for idx, page in enumerate(doc, start=1):
                render_path = self.renders_dir / f"{stem}_page_{idx}.png"
                pix = page.get_pixmap(matrix=zoom, alpha=False)
                pix.save(str(render_path))

                native_text = page.get_text("text").strip()
                non_ws_len = len("".join(native_text.split()))
                if non_ws_len >= self.min_chars_per_page:
                    used_native = True
                    pages.append(
                        ParsedPage(
                            page_number=idx,
                            text=native_text,
                            ocr_used=False,
                            ocr_confidence=None,
                            image_path=str(render_path),
                        )
                    )
                else:
                    used_ocr = True
                    ocr_text, ocr_conf, ocr_warn = _run_tesseract_ocr(
                        render_path, self.tesseract_cmd
                    )
                    if ocr_warn:
                        warnings.append(ocr_warn)
                    if ocr_conf is not None:
                        ocr_conf_values.append(ocr_conf)
                    if ocr_text and native_text and native_text not in ocr_text:
                        combined = f"{native_text}\n{ocr_text}".strip()
                    else:
                        combined = ocr_text or native_text
                    pages.append(
                        ParsedPage(
                            page_number=idx,
                            text=combined,
                            ocr_used=True,
                            ocr_confidence=ocr_conf,
                            image_path=str(render_path),
                        )
                    )
        finally:
            page_count = len(doc)
            doc.close()

        if used_native and used_ocr:
            method = "hybrid_pdf_ocr"
        elif used_ocr:
            method = "tesseract_ocr"
        else:
            method = "pymupdf_text"

        if page_count > 1:
            raw_text = "\n\n--- PAGE BREAK ---\n\n".join(
                f"[Page {p.page_number}]\n{p.text}" for p in pages if p.text.strip()
            )
        else:
            raw_text = "\n\n".join(p.text for p in pages if p.text.strip())

        mean_ocr_conf = (
            round(sum(ocr_conf_values) / len(ocr_conf_values), 2)
            if ocr_conf_values
            else None
        )

        return ParsedDocument(
            file_name=display_name,
            file_path=str(file_path),
            file_hash=file_hash,
            mime_type=mime_type,
            page_count=page_count,
            extraction_method=method,
            raw_text=raw_text,
            ocr_confidence=mean_ocr_conf,
            pages=pages,
            parser_warnings=list(dict.fromkeys(warnings)),
        )

    def _parse_image(
        self, file_path: Path, display_name: str, file_hash: str, mime_type: str
    ) -> ParsedDocument:
        render_path = self.renders_dir / f"{file_path.stem}_page_1.png"
        try:
            with Image.open(file_path) as img:
                rgb_img = img.convert("RGB")
                rgb_img.save(render_path, format="PNG")
        except (UnidentifiedImageError, OSError, Exception) as exc:
            raise DocumentParseError(
                f"Unable to decode image '{display_name}': {exc}"
            ) from exc

        ocr_text, ocr_conf, ocr_warn = _run_tesseract_ocr(
            render_path, self.tesseract_cmd
        )
        warnings = [ocr_warn] if ocr_warn else []

        return ParsedDocument(
            file_name=display_name,
            file_path=str(file_path),
            file_hash=file_hash,
            mime_type=mime_type,
            page_count=1,
            extraction_method="tesseract_ocr",
            raw_text=ocr_text,
            ocr_confidence=ocr_conf,
            pages=[
                ParsedPage(
                    page_number=1,
                    text=ocr_text,
                    ocr_used=True,
                    ocr_confidence=ocr_conf,
                    image_path=str(render_path),
                )
            ],
            parser_warnings=warnings,
        )
