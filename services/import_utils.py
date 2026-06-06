"""Shared helpers for CSV importers."""
from __future__ import annotations
from typing import Union, Optional


# Fields set by yfinance/Morningstar enrichment — never present in broker CSVs.
# Preserved across re-imports so a refresh isn't needed after every import.
_ENRICHED_FIELDS = (
    "sector", "industry", "country",
    "pe_ratio", "ev_ebitda", "profit_margin",
    "next_earnings", "ir_website",
    "dividend_rate", "ex_dividend_date",
    "ter", "aum", "ytd_return", "etf_type",
    "geo_exposure", "geo_weights", "sector_weights",
)


def preserve_enriched(new_pos, existing_pos) -> None:
    """
    Copy enriched fields from *existing_pos* onto *new_pos* when they are missing.
    Call this after building a fresh Position from CSV data.
    Only copies if the new field is falsy (None / "" / 0) and the existing value is set.
    """
    if existing_pos is None:
        return
    for field in _ENRICHED_FIELDS:
        if not getattr(new_pos, field, None):
            val = getattr(existing_pos, field, None)
            if val is not None:
                setattr(new_pos, field, val)


def safe_float(value: Union[str, float, int, None]) -> float:
    """Parse a numeric string, handling commas, spaces and European decimal separators."""
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).replace(",", ".").replace(" ", "").replace("\xa0", "").strip()
    # If multiple dots remain (e.g. "1.234.567"), strip all but the last
    parts = cleaned.split(".")
    if len(parts) > 2:
        cleaned = "".join(parts[:-1]) + "." + parts[-1]
    try:
        return float(cleaned)
    except (ValueError, TypeError):
        return 0.0
