"""Three-tier duplicate invoice detection: file hash, exact normalized key, and fuzzy similarity."""

from __future__ import annotations

from datetime import date
from difflib import SequenceMatcher
from typing import Optional

from src.models.schemas import (
    DuplicateMatchRecord,
    DuplicateMatchType,
    DuplicateResolution,
    InvoiceRecord,
)
from src.utils.normalization import (
    normalize_invoice_number,
    normalize_supplier_name,
    normalize_tax_id,
)


def _seq_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _parse_date(val: Optional[str]) -> Optional[date]:
    if not val:
        return None
    try:
        return date.fromisoformat(val.strip())
    except ValueError:
        return None


def compute_amount_closeness(
    amount_a: Optional[float],
    amount_b: Optional[float],
    rounding_tolerance: float = 0.02,
    max_relative_diff: float = 0.10,
) -> float:
    """Compute normalized amount closeness strictly in [0.0, 1.0].

    Formula:
    - If either amount is None: 0.0
    - If abs(amount_a - amount_b) <= rounding_tolerance: 1.0
    - Otherwise: max(0.0, 1.0 - min(rel_diff / max_relative_diff, 1.0))
      where rel_diff = abs(amount_a - amount_b) / max(abs(amount_a), abs(amount_b), 1.0).
    """
    if amount_a is None or amount_b is None:
        return 0.0
    diff = abs(amount_a - amount_b)
    if diff <= rounding_tolerance:
        return 1.0
    denom = max(abs(amount_a), abs(amount_b), 1.0)
    rel_diff = diff / denom
    if max_relative_diff <= 0:
        return 0.0
    score = 1.0 - min(rel_diff / max_relative_diff, 1.0)
    return round(max(0.0, min(1.0, score)), 4)


def compute_date_proximity(
    date_a: Optional[date],
    date_b: Optional[date],
    max_window_days: int = 30,
) -> float:
    """Compute normalized date proximity strictly in [0.0, 1.0].

    Formula:
    - If either date is None: 0.0
    - Otherwise: max(0.0, 1.0 - min(abs((date_a - date_b).days) / max_window_days, 1.0)).
    """
    if date_a is None or date_b is None or max_window_days <= 0:
        return 0.0
    day_diff = abs((date_a - date_b).days)
    score = 1.0 - min(day_diff / float(max_window_days), 1.0)
    return round(max(0.0, min(1.0, score)), 4)


class DuplicateDetector:
    """Detects exact and near-duplicate invoices against persisted records."""

    def __init__(
        self,
        fuzzy_threshold: float = 0.80,
        rounding_tolerance: float = 0.02,
        max_date_window_days: int = 30,
    ) -> None:
        self.fuzzy_threshold = fuzzy_threshold
        self.rounding_tolerance = rounding_tolerance
        self.max_date_window_days = max_date_window_days

    def detect(
        self,
        *,
        file_hash: str,
        supplier_name: Optional[str],
        supplier_tax_id: Optional[str],
        invoice_number: Optional[str],
        invoice_date: Optional[str],
        currency: Optional[str],
        total_amount: Optional[float],
        candidates: list[InvoiceRecord],
        exclude_invoice_id: Optional[int] = None,
    ) -> list[DuplicateMatchRecord]:
        """Run 3-tier duplicate detection against candidate persisted invoices."""
        matches: list[DuplicateMatchRecord] = []

        norm_vendor = normalize_supplier_name(supplier_name)
        norm_inv = normalize_invoice_number(invoice_number)
        norm_tax = normalize_tax_id(supplier_tax_id)
        parsed_date = _parse_date(invoice_date)

        for cand in candidates:
            if cand.id is None:
                continue
            if exclude_invoice_id is not None and cand.id == exclude_invoice_id:
                continue

            # Tier 1: Exact binary SHA-256 file hash match
            if file_hash and cand.file_hash == file_hash:
                matches.append(
                    self._build_match(
                        cand=cand,
                        match_type=DuplicateMatchType.EXACT_FILE_HASH,
                        score=1.0,
                        reason=f"Identical file SHA-256 hash matches invoice #{cand.id} ({cand.file_name}).",
                    )
                )
                continue

            # Tier 2: Exact normalized vendor + invoice number (or tax ID + invoice number)
            cand_vendor = cand.supplier_name_normalized or normalize_supplier_name(
                cand.supplier_name
            )
            cand_inv = cand.invoice_number_normalized or normalize_invoice_number(
                cand.invoice_number
            )
            cand_tax = normalize_tax_id(cand.supplier_tax_id)

            exact_vendor_inv = bool(
                norm_vendor and norm_inv and norm_vendor == cand_vendor and norm_inv == cand_inv
            )
            exact_tax_inv = bool(
                norm_tax and norm_inv and norm_tax == cand_tax and norm_inv == cand_inv
            )

            if exact_vendor_inv or exact_tax_inv:
                reason = (
                    f"Exact normalized vendor '{norm_vendor}' and invoice number '{norm_inv}' match invoice #{cand.id}."
                    if exact_vendor_inv
                    else f"Exact supplier tax ID '{norm_tax}' and invoice number '{norm_inv}' match invoice #{cand.id}."
                )
                matches.append(
                    self._build_match(
                        cand=cand,
                        match_type=DuplicateMatchType.EXACT_INVOICE_KEY,
                        score=1.0,
                        reason=reason,
                    )
                )
                continue

            # Tier 3: Fuzzy similarity match (flagged as warning requiring human review)
            fuzzy_match = self._evaluate_fuzzy(
                cand=cand,
                norm_vendor=norm_vendor,
                norm_inv=norm_inv,
                parsed_date=parsed_date,
                currency=currency,
                total_amount=total_amount,
                cand_vendor=cand_vendor,
                cand_inv=cand_inv,
            )
            if fuzzy_match is not None:
                matches.append(fuzzy_match)

        matches.sort(key=lambda m: m.similarity_score, reverse=True)
        return matches

    def _evaluate_fuzzy(
        self,
        *,
        cand: InvoiceRecord,
        norm_vendor: str,
        norm_inv: str,
        parsed_date: Optional[date],
        currency: Optional[str],
        total_amount: Optional[float],
        cand_vendor: str,
        cand_inv: str,
    ) -> Optional[DuplicateMatchRecord]:
        if currency and cand.currency and currency.upper() != cand.currency.upper():
            return None

        vendor_sim = _seq_ratio(norm_vendor, cand_vendor)
        inv_sim = _seq_ratio(norm_inv, cand_inv)
        amount_closeness = compute_amount_closeness(
            total_amount, cand.total_amount, rounding_tolerance=self.rounding_tolerance
        )
        cand_date = _parse_date(cand.invoice_date)
        date_proximity = compute_date_proximity(
            parsed_date, cand_date, max_window_days=self.max_date_window_days
        )

        composite = round(
            0.35 * vendor_sim
            + 0.35 * inv_sim
            + 0.20 * amount_closeness
            + 0.10 * date_proximity,
            4,
        )

        amount_exact = amount_closeness == 1.0
        same_date = date_proximity == 1.0
        high_vendor_amount_date_overlap = (
            vendor_sim >= 0.85 and amount_exact and same_date
        )

        if composite >= self.fuzzy_threshold or high_vendor_amount_date_overlap:
            effective_score = max(
                composite, 0.82 if high_vendor_amount_date_overlap else composite
            )
            reason = (
                f"Potential near-duplicate of invoice #{cand.id} "
                f"(score={effective_score:.2f}; vendor_sim={vendor_sim:.2f}, "
                f"invoice_num_sim={inv_sim:.2f}, amount_closeness={amount_closeness:.2f}, "
                f"date_proximity={date_proximity:.2f}). Human review required."
            )
            return self._build_match(
                cand=cand,
                match_type=DuplicateMatchType.FUZZY_HEURISTIC,
                score=round(effective_score, 4),
                reason=reason,
            )

        return None

    @staticmethod
    def _build_match(
        *,
        cand: InvoiceRecord,
        match_type: DuplicateMatchType,
        score: float,
        reason: str,
    ) -> DuplicateMatchRecord:
        assert cand.id is not None
        return DuplicateMatchRecord(
            matched_invoice_id=cand.id,
            matched_invoice_number=cand.invoice_number,
            matched_supplier_name=cand.supplier_name,
            matched_invoice_date=cand.invoice_date,
            matched_total_amount=cand.total_amount,
            matched_status=cand.status.value,
            match_type=match_type,
            similarity_score=score,
            match_reason=reason,
            resolution_status=DuplicateResolution.OPEN,
        )
