"""
Trade Republic CSV importer.

Trade Republic exports transaction history as CSV (from web app or mobile).

Known formats:

Format A — English (semicolon):
  Date;Time;Type;Name;ISIN;Shares;Price;Amount;Tax;Fee;Total;Currency

Format B — French (semicolon):
  Date;Heure;Type;Titre;ISIN;Quantité;Cours;Montant;Taxe;Frais;Total;Devise

Format C — German (semicolon):
  Datum;Uhrzeit;Typ;Titel;ISIN;Anteile;Kurs;Betrag;Steuer;Gebühren;Gesamt;Währung

Transaction types:
  buy / achat / kauf → positive quantity
  sell / vente / verkauf → negative quantity
  dividend / dividende → special (not a trade)

Note: TR does not export a positions CSV — positions are reconstructed from trades.
"""
from __future__ import annotations

import io
import logging
from datetime import datetime
from typing import Union

import pandas as pd

from models.portfolio import Portfolio, Position, Trade
from services.import_utils import safe_float as _safe_float, preserve_enriched

logger = logging.getLogger(__name__)

ACCOUNT_ID = "TR"

# Column synonyms — key = canonical, value = variants (lowercase)
_COL_MAP = {
    "date":     ["date", "datum", "date"],
    "time":     ["time", "heure", "uhrzeit"],
    "type":     ["type", "typ"],
    "name":     ["name", "titre", "titel", "title"],
    "isin":     ["isin"],
    "shares":   ["shares", "quantité", "quantite", "anteile", "stück", "stuck", "qty"],
    "price":    ["price", "cours", "kurs", "prix"],
    "amount":   ["amount", "montant", "betrag"],
    "tax":      ["tax", "taxe", "steuer"],
    "fee":      ["fee", "frais", "gebühren", "gebuhren"],
    "total":    ["total", "gesamt"],
    "currency": ["currency", "devise", "währung", "wahrung"],
}

_BUY_TYPES  = {"buy", "achat", "kauf", "purchase", "sparplan", "savings plan"}
_SELL_TYPES = {"sell", "vente", "verkauf", "sale"}
_DIV_TYPES  = {"dividend", "dividende", "dividends", "dividends (cid)", "cash interest"}


def detect_tr(text: str) -> bool:
    """Return True if file looks like a Trade Republic export."""
    sample = text[:2000].lower()
    tr_hints = ["trade republic", "isin", "sparplan", "savings plan", "gesamt", "betrag"]
    col_hints = ["shares", "anteile", "quantité"]
    return (
        sum(1 for h in tr_hints if h in sample) >= 1
        or sum(1 for h in col_hints if h in sample) >= 1
    )


def import_tr_csv(file_content: Union[bytes, str], account: str = ACCOUNT_ID, user_id=None) -> dict:
    text = _decode(file_content)
    errors: list[str] = []

    sep = ";" if text.count(";") > text.count(",") else ","

    try:
        df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, on_bad_lines="skip").fillna("")
    except Exception as e:
        return {"portfolio": Portfolio.load(user_id), "summary": {}, "errors": [str(e)]}

    df.columns = [c.strip().lower() for c in df.columns]

    # Build column mapping
    c = {}
    for canonical, variants in _COL_MAP.items():
        for v in variants:
            if v in df.columns:
                c[canonical] = v
                break

    if "shares" not in c and "amount" not in c:
        errors.append(f"TR: format CSV non reconnu. Colonnes: {list(df.columns)}")
        return {"portfolio": Portfolio.load(user_id), "summary": {}, "errors": errors}

    portfolio = Portfolio.load(user_id)
    portfolio.last_import = datetime.now().isoformat(timespec="seconds")

    existing = {(t.symbol, t.date_time, t.quantity) for t in portfolio.trades}
    n_trades    = 0
    n_dividends = 0

    for _, row in df.iterrows():
        tx_type = str(row.get(c.get("type", ""), "")).strip().lower()

        # Symbol = ISIN preferred, fallback to Name
        symbol = str(row.get(c.get("isin", ""), "")).strip().upper()
        if not symbol or symbol in ("", "NAN", "-"):
            symbol = str(row.get(c.get("name", ""), "")).strip().upper()
        if not symbol:
            continue

        shares = _safe_float(row.get(c.get("shares", ""), 0))
        price  = _safe_float(row.get(c.get("price", ""), 0))
        fee    = _safe_float(row.get(c.get("fee", ""), 0))
        ccy    = str(row.get(c.get("currency", ""), "EUR")).strip().upper() or "EUR"
        desc   = str(row.get(c.get("name", ""), symbol)).strip()

        raw_date = str(row.get(c.get("date", ""), "")).strip()
        raw_time = str(row.get(c.get("time", ""), "")).strip()
        dt = _parse_datetime(raw_date, raw_time)

        # Dividend — record as synthetic trade with qty=0 for P&L tracking
        if tx_type in _DIV_TYPES:
            n_dividends += 1
            continue  # dividends handled separately via yfinance

        # Determine direction
        if tx_type in _SELL_TYPES:
            qty = -abs(shares)
        elif tx_type in _BUY_TYPES:
            qty = abs(shares)
        else:
            # Try to infer from sign of amount
            amount = _safe_float(row.get(c.get("amount", ""), 0))
            qty = abs(shares) if amount < 0 else -abs(shares)

        if qty == 0:
            continue

        # proceeds: negative for buys (cash out), positive for sells (cash in)
        proceeds = -(qty * price)

        trade = Trade(
            symbol=symbol,
            date_time=dt,
            quantity=qty,
            price=price,
            commission=-abs(fee),
            proceeds=proceeds,
            currency=ccy,
            description=desc,
            account=account,
        )
        key = (trade.symbol, trade.date_time, trade.quantity)
        if key not in existing:
            existing.add(key)
            portfolio.trades.append(trade)
            n_trades += 1

    # Reconstruct positions from TR trade history
    _rebuild_tr_positions(portfolio, account)

    portfolio.save(user_id)
    return {
        "portfolio": portfolio,
        "summary": {
            "import_date":   portfolio.last_import,
            "positions":     len([p for p in portfolio.positions.values() if p.account == account]),
            "trades":        n_trades,
            "dividends":     n_dividends,
            "total_symbols": len(portfolio.positions),
            "account":       account,
        },
        "errors": errors,
    }


def _rebuild_tr_positions(portfolio: Portfolio, account: str):
    """Rebuild current positions for TR from its trade history."""
    from collections import defaultdict
    qty_map:   dict[str, float]  = defaultdict(float)
    cost_map:  dict[str, float]  = defaultdict(float)
    desc_map:  dict[str, str]    = {}
    ccy_map:   dict[str, str]    = {}

    for t in portfolio.trades:
        if t.account != account:
            continue
        sym = t.symbol
        qty_map[sym]  += t.quantity
        if t.quantity > 0:
            cost_map[sym] += t.quantity * t.price
        desc_map[sym] = t.description or sym
        ccy_map[sym]  = t.currency

    for sym, qty in qty_map.items():
        if qty <= 0.001:
            # Remove closed position
            key = f"{sym}_{account}"
            portfolio.positions.pop(key, None)
            continue

        total_bought = sum(
            t.quantity for t in portfolio.trades
            if t.account == account and t.symbol == sym and t.quantity > 0
        )
        total_cost = cost_map[sym]
        avg_cost = total_cost / total_bought if total_bought else 0

        key = f"{sym}_{account}"
        existing = portfolio.positions.get(key)
        desc = desc_map.get(sym, sym)
        # Detect ETF from name when ISIN not resolved to a real ticker
        _ETF_HINTS = ("ucits","(acc)","(dist)"," acc "," dist ","msci","s&p 500","stoxx",
                      "cac 40","index fund","world quality","amundi","lyxor","ishares",
                      "xtrackers","invesco","spdr","bnp easy","wisdomtree","etf")
        desc_low = desc.lower()
        inferred_class = "ETF" if any(h in desc_low for h in _ETF_HINTS) else (existing.asset_class if existing else "STK")
        pos = Position(
            symbol=sym,
            description=desc,
            quantity=round(qty, 6),
            avg_cost=round(avg_cost, 4),
            currency=ccy_map.get(sym, "EUR"),
            account=account,
            asset_class=inferred_class,
            current_price=existing.current_price if existing else 0.0,
            market_value=existing.market_value   if existing else qty * avg_cost,
            unrealized_pnl=existing.unrealized_pnl if existing else 0.0,
        )
        # Preserve ALL enriched fields (sector, geo_weights, sector_weights, ter, etc.)
        preserve_enriched(pos, existing)
        portfolio.positions[key] = pos


def _parse_datetime(date_str: str, time_str: str = "") -> str:
    combined = (date_str + " " + time_str).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
        "%d/%m/%Y %H:%M",    "%d/%m/%Y",
        "%d.%m.%Y %H:%M",    "%d.%m.%Y",
    ):
        try:
            return datetime.strptime(combined[:len(fmt)], fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return date_str or datetime.now().strftime("%Y-%m-%d")


def _decode(content: Union[bytes, str]) -> str:
    if isinstance(content, str):
        return content
    for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("Cannot decode file")
