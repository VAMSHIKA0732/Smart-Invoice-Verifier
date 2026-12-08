"""Normalization helpers for vendor names, invoice numbers, and currencies."""

from __future__ import annotations

import re
from typing import Optional

_LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "llc",
    "llp",
    "ltd",
    "limited",
    "corp",
    "corporation",
    "co",
    "company",
    "pvt",
    "private",
    "plc",
    "gmbh",
    "sa",
    "pty",
}

_CURRENCY_SYMBOL_MAP = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "£": "GBP",
    "₹": "INR",
    "RS": "INR",
    "RS.": "INR",
    "¥": "JPY",
}


def normalize_supplier_name(name: Optional[str]) -> str:
    """Normalize supplier name for deterministic & fuzzy matching."""
    if not name:
        return ""
    cleaned = name.lower().strip()
    cleaned = cleaned.replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    tokens = [tok for tok in cleaned.split() if tok]
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def normalize_invoice_number(invoice_number: Optional[str]) -> str:
    """Canonicalize invoice numbers by uppercasing and stripping separators/whitespace."""
    if not invoice_number:
        return ""
    cleaned = invoice_number.upper().strip()
    cleaned = re.sub(r"[^A-Z0-9]", "", cleaned)
    return cleaned


def normalize_tax_id(tax_id: Optional[str]) -> str:
    """Canonicalize tax IDs (GST/VAT/EIN) by uppercasing and stripping separators."""
    if not tax_id:
        return ""
    return re.sub(r"[^A-Z0-9]", "", tax_id.upper().strip())


def normalize_currency(currency: Optional[str]) -> Optional[str]:
    """Normalize common currency symbols or codes to 3-letter ISO-4217 uppercase."""
    if not currency:
        return None
    stripped = currency.strip().upper()
    if stripped in _CURRENCY_SYMBOL_MAP:
        return _CURRENCY_SYMBOL_MAP[stripped]
    if re.fullmatch(r"[A-Z]{3}", stripped):
        return stripped
    return stripped
