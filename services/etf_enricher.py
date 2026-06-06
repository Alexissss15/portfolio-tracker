"""
ETF data enrichment via Morningstar (unofficial API).

Flow:
  1. Find Morningstar SecId from ISIN  (or by ETF name search)
  2. Fetch MFsnapshot XML → parse holdings, sector breakdown, country exposure
  3. Fallback to yfinance funds_data for US-listed ETFs

Usage:
    from services.etf_enricher import fetch_etf_data
    data = fetch_etf_data(isin="IE00B4L5Y983")          # by ISIN
    data = fetch_etf_data(name="iShares MSCI World")    # by name
    data = fetch_etf_data(yf_symbol="IWDA.AS")          # by yfinance symbol (fallback)
"""

from __future__ import annotations
import logging
import time
from typing import Optional
import xml.etree.ElementTree as ET

import requests
import yfinance as yf

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.morningstar.fr/",
}

_MS_SCREENER = (
    "https://lt.morningstar.com/api/rest.svc/klr5zyak8x/security/screener"
    "?page=1&pageSize=5&outputType=json&version=1"
    "&languageId=fr-FR&currencyId=EUR"
    "&universeIds=ETEUR%24%24ALL"           # European ETF universe
    "&securityDataPoints=SecId%2CName%2CISIN%2CTicker%2COngoingCharge%2CReturnM12"
)
_MS_DETAIL = (
    "https://lt.morningstar.com/api/rest.svc/klr5zyak8x/security_details/{sec_id}"
    "?viewId=MFsnapshot&currencyId=EUR&languageId=fr-FR"
)

# ── Morningstar sector type → name ──────────────────────────────────────────
_SECTOR_TYPES: dict[str, str] = {
    "101": "Matières premières",
    "102": "Conso. cyclique",
    "103": "Services financiers",
    "104": "Immobilier",
    "205": "Conso. défensive",
    "206": "Santé",
    "207": "Services aux collectivités",
    "308": "Communication",
    "309": "Énergie",
    "310": "Industrie",
    "311": "Technologie",
}

# ── Morningstar region type → name ──────────────────────────────────────────
_REGION_TYPES: dict[str, str] = {
    "1":  "Amérique du Nord",
    "2":  "Canada",
    "3":  "Amérique Latine",
    "4":  "Royaume-Uni",
    "5":  "Europe développée",
    "6":  "Europe émergente",
    "7":  "Afrique / M.-Orient",
    "8":  "Japon",
    "9":  "Australasie",
    "10": "Asie développée",
    "11": "Asie émergente",
    "12": "Inde",
    "13": "Chine",
    "14": "Autre",
}

# ── ISO country code → readable name (FR) ───────────────────────────────────
_COUNTRY_NAMES: dict[str, str] = {
    "USA": "États-Unis", "CAN": "Canada", "GBR": "Royaume-Uni",
    "DEU": "Allemagne", "FRA": "France", "CHE": "Suisse",
    "JPN": "Japon", "AUS": "Australie", "NLD": "Pays-Bas",
    "SWE": "Suède", "DNK": "Danemark", "ESP": "Espagne",
    "ITA": "Italie", "KOR": "Corée du Sud", "TWN": "Taïwan",
    "HKG": "Hong Kong", "SGP": "Singapour", "IND": "Inde",
    "CHN": "Chine", "BRA": "Brésil", "MEX": "Mexique",
    "NOR": "Norvège", "FIN": "Finlande", "BEL": "Belgique",
    "AUT": "Autriche", "IRL": "Irlande", "PRT": "Portugal",
    "NZL": "Nouvelle-Zélande", "ISR": "Israël", "SAU": "Arabie Saoudite",
    "ZAF": "Afrique du Sud", "THA": "Thaïlande", "MYS": "Malaisie",
    "IDN": "Indonésie", "POL": "Pologne", "CZE": "Rép. Tchèque",
    "LUX": "Luxembourg",
}


def fetch_etf_data(
    isin: Optional[str] = None,
    name: Optional[str] = None,
    yf_symbol: Optional[str] = None,
) -> dict:
    """
    Returns dict with keys:
      holdings        : list[{name, weight, isin, country}]
      sector_weights  : list[{sector, weight}]
      country_weights : list[{country, weight}]
      region_weights  : list[{region, weight}]
      source          : "morningstar" | "yfinance" | "none"
      as_of_date      : str
      description_long: str
    """
    result: dict = {
        "holdings":        [],
        "sector_weights":  [],
        "country_weights": [],
        "region_weights":  [],
        "source":          "none",
        "as_of_date":      "",
        "description_long": "",
        # Fund metrics
        "ter":             None,   # Total Expense Ratio (%)
        "aum_eur":         None,   # Assets Under Management in EUR
        "sharpe_3y":       None,   # Sharpe ratio 3Y
        "ytd_return":      None,   # YTD return (%)
        "return_1y":       None,   # 1Y return (%)
        "morningstar_rating": None, # Star rating
    }

    # ── 1. Try Morningstar ───────────────────────────────────────────────
    sec_id = None

    if isin:
        sec_id = _ms_find_secid(isin=isin)
    if not sec_id and name:
        sec_id = _ms_find_secid(name=name)
    if not sec_id and yf_symbol:
        # Try to resolve ISIN from yfinance then search Morningstar
        try:
            info = yf.Ticker(yf_symbol).info
            yf_isin = info.get("isin")
            if yf_isin:
                sec_id = _ms_find_secid(isin=yf_isin)
            if not sec_id:
                long_name = info.get("longName") or info.get("shortName") or ""
                if long_name:
                    sec_id = _ms_find_secid(name=long_name)
        except Exception:
            pass

    if sec_id:
        try:
            ms_data = _ms_fetch_snapshot(sec_id)
            if ms_data:
                result.update(ms_data)
                result["source"] = "morningstar"
                return result
        except Exception as exc:
            logger.warning("Morningstar snapshot failed for %s: %s", sec_id, exc)

    # ── 2. Fallback: yfinance funds_data ─────────────────────────────────
    if yf_symbol:
        try:
            yf_data = _yf_funds_data(yf_symbol)
            if yf_data:
                result.update(yf_data)
                result["source"] = "yfinance"
                return result
        except Exception as exc:
            logger.warning("yfinance funds_data failed for %s: %s", yf_symbol, exc)

    return result


# ── Morningstar helpers ──────────────────────────────────────────────────────

def _ms_find_secid(isin: Optional[str] = None, name: Optional[str] = None) -> Optional[str]:
    """Search Morningstar screener to get SecId from ISIN or name."""
    if not isin and not name:
        return None
    try:
        if isin:
            url = (_MS_SCREENER
                   + "%2CReturnM0%2CReturnM12"
                   + f"&filters=ISIN%3AIN%3A{isin}")
        else:
            # Name search — try both ETF and Global universes
            clean = name[:40].replace("&", "%26")
            url = (
                "https://lt.morningstar.com/api/rest.svc/klr5zyak8x/security/screener"
                f"?page=1&pageSize=5&outputType=json&version=1"
                f"&languageId=fr-FR&currencyId=EUR"
                f"&universeIds=ETEUR%24%24ALL%7CETGLO%24%24ALL"
                f"&securityDataPoints=SecId%2CName%2CISIN%2CTicker%2COngoingCharge%2CReturnM12"
                f"&term={clean}"
            )

        resp = requests.get(url, headers=_HEADERS, timeout=10)
        data = resp.json()
        rows = data.get("rows", [])
        if rows:
            return rows[0].get("SecId")
    except Exception as exc:
        logger.debug("MS screener failed: %s", exc)
    return None


def _ms_fetch_snapshot(sec_id: str) -> Optional[dict]:
    """Fetch MFsnapshot XML and parse holdings, sectors, countries."""
    url = _MS_DETAIL.format(sec_id=sec_id)
    resp = requests.get(url, headers={**_HEADERS, "Accept": "application/xml, text/xml"}, timeout=15)
    if not resp.ok:
        return None
    root = ET.fromstring(resp.text)

    result: dict = {
        "holdings":        [],
        "sector_weights":  [],
        "country_weights": [],
        "region_weights":  [],
        "as_of_date":      "",
        "description_long": "",
    }

    # ── Description / strategy ──
    strat = _find_text(root, "InvestmentStrategy")
    if strat:
        result["description_long"] = strat[:600]

    # ── Portfolio date ──
    portfolio_el = _first(root, "Portfolio")
    if portfolio_el is not None:
        result["as_of_date"] = portfolio_el.get("date", "")

    # ── TER / Ongoing Charge ──
    for tag in ("OngoingCharge", "TotalExpenseRatio", "NetExpenseRatio"):
        val = _find_text(root, tag)
        if val:
            try:
                result["ter"] = round(float(val), 4)
                break
            except ValueError:
                pass

    # ── AUM (Net Asset Value in EUR) ──
    nav_el = _first(root, "NetAssetValue")
    if nav_el is not None:
        currency = _child_text(nav_el, "Currency") or ""
        day_val  = _child_text(nav_el, "DayEndValue")
        if day_val:
            try:
                result["aum_eur"] = float(day_val)
                result["aum_currency"] = currency
            except ValueError:
                pass

    # ── Performance: 1Y return from screener data already passed via OngoingCharge context ──
    # Sharpe ratio (3Y period = type "3")
    for sr_el in root.iter("SharpeRatio"):
        if sr_el.text:
            try:
                result["sharpe_3y"] = round(float(sr_el.text), 3)
                break
            except ValueError:
                pass

    # ── Morningstar analyst rating ──
    rating_el = _first(root, "RatingText")
    if rating_el is not None and rating_el.text:
        result["morningstar_rating"] = rating_el.text.strip()

    # ── Top holdings (HoldingDetail, sorted by weight, top 10) ──
    holdings_raw = []
    for hd in root.iter("HoldingDetail"):
        sec_name = _child_text(hd, "SecurityName") or hd.get("externalName", "")
        weight_txt = _child_text(hd, "Weighting")
        isin_txt = _child_text(hd, "ISIN") or ""
        country_txt = _child_text(hd, "CountryId") or ""
        if sec_name and weight_txt:
            try:
                w = float(weight_txt)
                holdings_raw.append({
                    "name":    sec_name,
                    "weight":  round(w, 4),
                    "isin":    isin_txt,
                    "country": _COUNTRY_NAMES.get(country_txt, country_txt),
                })
            except ValueError:
                pass
    holdings_raw.sort(key=lambda x: -x["weight"])
    result["holdings"] = holdings_raw[:15]

    # ── Sector breakdown (GlobalStockSectorBreakdown, salePosition=L) ──
    for gsb in root.iter("GlobalStockSectorBreakdown"):
        if gsb.get("salePosition") == "L":
            for bv in gsb:
                t = bv.get("type", "")
                sector = _SECTOR_TYPES.get(t)
                if sector and bv.text:
                    try:
                        w = float(bv.text)
                        if w > 0.05:
                            result["sector_weights"].append({"sector": sector, "weight": round(w, 2)})
                    except ValueError:
                        pass
            result["sector_weights"].sort(key=lambda x: -x["weight"])
            break

    # ── Country exposure (top 15 countries, salePosition=L, type=Equity) ──
    for ce in root.iter("CountryExposure"):
        if ce.get("salePosition") == "L" and ce.get("type") == "Equity":
            for cev in ce:
                country_id = cev.get("countryId", "")
                country_name = _COUNTRY_NAMES.get(country_id, country_id)
                if cev.text:
                    try:
                        w = float(cev.text)
                        if w > 0.1:
                            result["country_weights"].append({"country": country_name, "weight": round(w, 2)})
                    except ValueError:
                        pass
            result["country_weights"].sort(key=lambda x: -x["weight"])
            result["country_weights"] = result["country_weights"][:15]
            break

    # ── Regional exposure (salePosition=L) ──
    for re_el in root.iter("RegionalExposure"):
        if re_el.get("salePosition") == "L":
            for bv in re_el:
                t = bv.get("type", "")
                region = _REGION_TYPES.get(t)
                if region and bv.text:
                    try:
                        w = float(bv.text)
                        if w > 0.1:
                            result["region_weights"].append({"region": region, "weight": round(w, 2)})
                    except ValueError:
                        pass
            result["region_weights"].sort(key=lambda x: -x["weight"])
            break

    return result if (result["holdings"] or result["sector_weights"] or result["country_weights"]) else None


# ── yfinance fallback ────────────────────────────────────────────────────────

def _yf_funds_data(yf_symbol: str) -> Optional[dict]:
    ticker = yf.Ticker(yf_symbol)
    result: dict = {"holdings": [], "sector_weights": [], "country_weights": [], "region_weights": []}

    try:
        fd = ticker.funds_data
        # Holdings
        top_h = fd.top_holdings
        if top_h is not None and not top_h.empty:
            top_h = top_h.reset_index()
            for _, row in top_h.head(15).iterrows():
                name = str(row.get("Holding Name") or row.get("holdingName") or row.iloc[0] or "")
                weight = float(row.get("% Assets") or row.get("holdingPercent") or 0)
                if weight < 1:
                    weight = round(weight * 100, 2)
                result["holdings"].append({"name": name, "weight": round(weight, 2), "isin": "", "country": ""})

        # Sectors
        sw = fd.sector_weightings
        if sw:
            yf_sector_map = {
                "realestate": "Immobilier", "consumer_cyclical": "Conso. cyclique",
                "basic_materials": "Matières premières", "consumer_defensive": "Conso. défensive",
                "technology": "Technologie", "communication_services": "Communication",
                "financial_services": "Services financiers", "utilities": "Services aux collectivités",
                "industrials": "Industrie", "energy": "Énergie", "healthcare": "Santé",
            }
            for k, v in (sw.items() if isinstance(sw, dict) else {}):
                sector = yf_sector_map.get(k, k)
                w = float(v) * 100 if float(v) < 1 else float(v)
                if w > 0.05:
                    result["sector_weights"].append({"sector": sector, "weight": round(w, 2)})
            result["sector_weights"].sort(key=lambda x: -x["weight"])
    except Exception as exc:
        logger.debug("yfinance funds_data error for %s: %s", yf_symbol, exc)

    return result if (result["holdings"] or result["sector_weights"]) else None


# ── XML helpers ──────────────────────────────────────────────────────────────

def _first(root: ET.Element, tag: str) -> Optional[ET.Element]:
    return next(root.iter(tag), None)

def _find_text(root: ET.Element, tag: str) -> Optional[str]:
    el = next(root.iter(tag), None)
    return el.text.strip() if el is not None and el.text else None

def _child_text(el: ET.Element, tag: str) -> Optional[str]:
    child = el.find(tag)
    return child.text.strip() if child is not None and child.text else None
