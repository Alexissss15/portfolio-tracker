"""
SEC EDGAR free API — fetches 10-K, 10-Q, 8-K filings for a ticker.
No API key required. US stocks only.
"""

import logging
from typing import Optional

import requests

logger = logging.getLogger(__name__)

BASE = "https://data.sec.gov"
SEARCH = "https://efts.sec.gov/LATEST/search-index"

HEADERS = {
    "User-Agent": "PortfolioTracker contact@example.com",
    "Accept": "application/json",
}

FORM_LABELS = {
    "10-K":  "Rapport annuel (10-K)",
    "10-Q":  "Rapport trimestriel (10-Q)",
    "8-K":   "Press release / Événement (8-K)",
    "DEF 14A": "Proxy Statement",
    "S-1":   "Introduction en bourse (S-1)",
}


def get_cik(ticker: str) -> Optional[str]:
    """Resolve ticker → zero-padded 10-digit CIK."""
    try:
        url = "https://www.sec.gov/files/company_tickers.json"
        r = requests.get(url, headers=HEADERS, timeout=10)
        data = r.json()
        ticker_up = ticker.upper()
        for entry in data.values():
            if entry.get("ticker", "").upper() == ticker_up:
                cik = str(entry["cik_str"]).zfill(10)
                return cik
    except Exception as exc:
        logger.warning("CIK lookup failed for %s: %s", ticker, exc)
    return None


def get_filings(ticker: str, forms: list = None, limit: int = 20) -> list[dict]:
    """
    Return recent SEC filings for a ticker.
    forms: list of form types e.g. ["10-K","10-Q","8-K"]. None = all three.
    """
    if forms is None:
        forms = ["10-K", "10-Q", "8-K"]

    cik = get_cik(ticker)
    if not cik:
        return []

    try:
        url = f"{BASE}/submissions/CIK{cik}.json"
        r = requests.get(url, headers=HEADERS, timeout=10)
        data = r.json()

        recent = data.get("filings", {}).get("recent", {})
        form_list   = recent.get("form", [])
        date_list   = recent.get("filingDate", [])
        acc_list    = recent.get("accessionNumber", [])
        desc_list   = recent.get("primaryDocument", [])
        docname_list= recent.get("primaryDocDescription", [])

        # Keywords that indicate earnings-related 8-K
        EARNINGS_KEYWORDS = (
            "earnings", "results", "revenue", "quarter", "annual",
            "financial results", "fourth quarter", "third quarter",
            "second quarter", "first quarter", "fiscal", "q1", "q2", "q3", "q4",
        )

        results = []
        for form, date, acc, doc, docname in zip(
            form_list, date_list, acc_list, desc_list, docname_list
        ):
            if form not in forms:
                continue

            # For 8-K: only keep earnings-related filings
            if form == "8-K":
                desc_lower = (docname or doc or "").lower()
                if not any(kw in desc_lower for kw in EARNINGS_KEYWORDS):
                    continue

            acc_clean = acc.replace("-", "")
            filing_url = (
                f"https://www.sec.gov/Archives/edgar/data/"
                f"{int(cik)}/{acc_clean}/{doc}"
            )
            results.append({
                "form":        form,
                "label":       FORM_LABELS.get(form, form),
                "date":        date,
                "url":         filing_url,
                "description": docname or doc,
                "accession":   acc,
            })
            if len(results) >= limit:
                break

        return results

    except Exception as exc:
        logger.warning("Filings fetch failed for %s: %s", ticker, exc)
        return []
