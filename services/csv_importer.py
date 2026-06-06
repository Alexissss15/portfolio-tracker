"""
Interactive Brokers Flex Query CSV importer.

IB exports come in two flavours:
  1. Multi-section CSV  – a single file with labelled sections like
       "Open Positions", "Trades", "Account Information", etc.
     Each section starts with a header row that has a "Statement"
     column whose value equals the section name, followed by rows
     where the first column is the section name again.
  2. Plain CSV  – a straightforward CSV with a single header row
     (produced when you export just one section from the Activity
     Statement or from a custom Flex Query).

The importer handles both formats automatically.
"""

from __future__ import annotations

import io
import csv
import logging
from datetime import datetime
from typing import Optional, Union

import pandas as pd

from config import IB_POSITION_COLUMNS, IB_TRADE_COLUMNS, IB_SECTION_ALIASES
from models.portfolio import Portfolio, Position, Trade
from services.import_utils import safe_float as _safe_float, preserve_enriched

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public entry-point
# ---------------------------------------------------------------------------

def import_ib_csv(file_content: Union[bytes, str], user_id=None) -> dict:
    """
    Parse an IB Flex Query CSV and return a dict with:
      - portfolio  : Portfolio instance (positions + trades)
      - summary    : human-readable import summary dict
      - errors     : list of non-fatal warning strings
    """
    if isinstance(file_content, bytes):
        # Try UTF-8 first, fall back to latin-1 (IB sometimes uses it)
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                text = file_content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("Cannot decode CSV file – unsupported encoding.")
    else:
        text = file_content

    errors: list[str] = []

    # Detect format
    sections = _split_into_sections(text)
    if sections:
        positions_df, trades_df = _parse_multi_section(sections, errors)
    else:
        positions_df, trades_df = _parse_plain_csv(text, errors)

    portfolio = Portfolio.load(user_id)
    portfolio.last_import = datetime.now().isoformat(timespec="seconds")

    n_positions = _load_positions(portfolio, positions_df, errors)
    n_trades    = _load_trades(portfolio, trades_df, errors)

    portfolio.save(user_id)

    summary = {
        "import_date":  portfolio.last_import,
        "positions":    n_positions,
        "trades":       n_trades,
        "total_symbols": len(portfolio.positions),
    }

    return {"portfolio": portfolio, "summary": summary, "errors": errors}


# ---------------------------------------------------------------------------
# Section detection & splitting
# ---------------------------------------------------------------------------

def _split_into_sections(text: str) -> dict[str, pd.DataFrame]:
    """
    Returns a dict  section_name -> DataFrame  for multi-section IB exports,
    or an empty dict if the file looks like a plain CSV.
    """
    lines = text.splitlines()
    if not lines:
        return {}

    # Detect multi-section format: second column must be "Header" or "Data"
    # in at least one of the first 40 rows.
    reader = csv.reader(io.StringIO(text))
    is_multi = False
    for i, row in enumerate(reader):
        if i > 40:
            break
        if len(row) >= 2 and row[1].strip().lower() in ("header", "data"):
            is_multi = True
            break

    if not is_multi:
        return {}

    # Build section DataFrames
    # IB Activity Statement has an extra "DataDiscriminator" col: row[2] is its header/value
    # Detect once whether this format is present
    sections: dict[str, list[list[str]]] = {}
    headers:  dict[str, list[str]]       = {}
    has_discriminator: dict[str, bool]   = {}

    reader = csv.reader(io.StringIO(text))
    for row in reader:
        if not row or not row[0].strip():
            continue
        raw_section = row[0].strip()
        section = IB_SECTION_ALIASES.get(raw_section, raw_section)

        if len(row) > 1 and row[1].strip().lower() == "header":
            # If third column is "DataDiscriminator", skip it
            col_start = 2
            if len(row) > 2 and row[2].strip() == "DataDiscriminator":
                col_start = 3
                has_discriminator[section] = True
            else:
                has_discriminator[section] = False
            headers[section] = [c.strip() for c in row[col_start:]]

        elif len(row) > 1 and row[1].strip().lower() in ("data", "subtotal", "total"):
            if row[1].strip().lower() != "data":
                continue  # skip SubTotal / Total rows
            if section not in sections:
                sections[section] = []
            col_start = 3 if has_discriminator.get(section) else 2
            sections[section].append([c.strip() for c in row[col_start:]])

    if not headers:
        return {}

    result = {}
    for section, hdr in headers.items():
        rows = sections.get(section, [])
        # Pad/trim rows to match header length
        n = len(hdr)
        padded = [r[:n] + [""] * max(0, n - len(r)) for r in rows]
        df = pd.DataFrame(padded, columns=hdr) if padded else pd.DataFrame(columns=hdr)
        result[section] = df

    return result


def _parse_multi_section(
    sections: dict[str, pd.DataFrame],
    errors: list[str],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Extract position and trade DataFrames from a multi-section dict."""

    position_keys = ["Open Positions", "Positions ouvertes", "Positions"]
    trade_keys    = ["Trades", "Transactions", "Trade Confirmation"]

    positions_df = pd.DataFrame()
    for key in position_keys:
        if key in sections and not sections[key].empty:
            positions_df = sections[key]
            break

    trades_df = pd.DataFrame()
    for key in trade_keys:
        if key in sections and not sections[key].empty:
            trades_df = sections[key]
            break

    return positions_df, trades_df


def _parse_plain_csv(text: str, errors: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Parse a plain single-section CSV.
    Detect automatically whether it looks like positions or trades.
    """
    df = pd.read_csv(io.StringIO(text), dtype=str, on_bad_lines="skip").fillna("")
    cols_lower = {c.lower() for c in df.columns}

    is_positions = any(
        c in cols_lower
        for c in ("quantity", "pos", "open price", "close price", "cost basis")
    )
    is_trades = any(
        c in cols_lower
        for c in ("trade date", "t. price", "tradeprice", "proceeds", "ibcommission")
    )

    if is_positions:
        return df, pd.DataFrame()
    if is_trades:
        return pd.DataFrame(), df

    # Cannot determine – treat as positions and let _load_positions sort it out
    errors.append(
        "Could not determine section type from column names; "
        "treating as positions."
    )
    return df, pd.DataFrame()


# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------

def _resolve_column(df: pd.DataFrame, candidates: list[str]) -> Optional[str]:
    """Return the first candidate column name that exists in df (case-insensitive)."""
    col_map = {c.lower(): c for c in df.columns}
    for cand in candidates:
        match = col_map.get(cand.lower())
        if match is not None:
            return match
    return None


def _load_positions(
    portfolio: Portfolio,
    df: pd.DataFrame,
    errors: list[str],
) -> int:
    if df.empty:
        return 0

    col = lambda key: _resolve_column(df, IB_POSITION_COLUMNS[key])

    sym_col      = col("symbol")
    qty_col      = col("quantity")
    avg_col      = col("avg_cost")       # unit cost (FR: Coût)
    cost_col     = col("cost_basis")     # total cost (FR: Coût d'acquisition)
    desc_col     = col("description")
    cur_col      = col("currency")
    ac_col       = col("asset_class")
    close_col    = col("close_price")
    mv_col       = col("market_value")
    pnl_col      = col("unrealized_pnl")

    if not sym_col or not qty_col:
        errors.append(
            f"Positions section missing required columns (Symbol / Quantity). "
            f"Found: {list(df.columns)}"
        )
        return 0

    count = 0
    for _, row in df.iterrows():
        symbol = str(row[sym_col]).strip().upper()
        if not symbol or symbol in ("SYMBOL", "TOTAL", "SYMBOLE", ""):
            continue

        qty = _safe_float(row[qty_col])
        if qty == 0:
            continue

        # Prefer unit avg cost; fall back to total_cost / qty
        if avg_col:
            avg_cost = _safe_float(row[avg_col])
        elif cost_col and qty:
            avg_cost = _safe_float(row[cost_col]) / qty
        else:
            avg_cost = 0.0

        close = _safe_float(row[close_col]) if close_col else 0.0
        mv    = _safe_float(row[mv_col]) if mv_col else qty * close
        pnl   = _safe_float(row[pnl_col]) if pnl_col else mv - qty * avg_cost
        cost_basis = avg_cost * qty
        pnl_pct = (pnl / cost_basis * 100) if cost_basis else 0.0

        # Asset class: IB FR uses "Actions" — normalise to "STK"
        raw_ac = str(row[ac_col]).strip() if ac_col else "STK"
        asset_class = "STK" if raw_ac in ("Actions", "Stocks", "STK") else raw_ac

        pos = Position(
            symbol=symbol,
            description=str(row[desc_col]).strip() if desc_col else symbol,
            quantity=qty,
            avg_cost=avg_cost,
            currency=str(row[cur_col]).strip() if cur_col else "USD",
            asset_class=asset_class,
            current_price=close,
            market_value=mv,
            unrealized_pnl=pnl,
            unrealized_pnl_pct=round(pnl_pct, 2),
        )
        # Preserve enriched data (sector, geo_weights, ter, etc.) from previous import
        preserve_enriched(pos, portfolio.positions.get(symbol))
        portfolio.positions[symbol] = pos
        count += 1

    return count


def _load_trades(
    portfolio: Portfolio,
    df: pd.DataFrame,
    errors: list[str],
) -> int:
    if df.empty:
        return 0

    col = lambda key: _resolve_column(df, IB_TRADE_COLUMNS[key])

    sym_col  = col("symbol")
    dt_col   = col("date_time")
    qty_col  = col("quantity")
    price_col = col("price")

    if not sym_col:
        errors.append(
            f"Trades section missing Symbol column. Found: {list(df.columns)}"
        )
        return 0

    comm_col  = col("commission")
    proc_col  = col("proceeds")
    rpnl_col  = col("realized_pnl")
    cur_col   = col("currency")
    desc_col  = col("description")

    count = 0
    existing_keys = {(t.symbol, t.date_time, t.quantity) for t in portfolio.trades}
    for _, row in df.iterrows():
        symbol = str(row[sym_col]).strip().upper()
        if not symbol or symbol in ("SYMBOL", "TOTAL", ""):
            continue

        trade = Trade(
            symbol=symbol,
            date_time=str(row[dt_col]).strip() if dt_col else "",
            quantity=_safe_float(row[qty_col]) if qty_col else 0.0,
            price=_safe_float(row[price_col]) if price_col else 0.0,
            commission=_safe_float(row[comm_col]) if comm_col else 0.0,
            proceeds=_safe_float(row[proc_col]) if proc_col else 0.0,
            realized_pnl=_safe_float(row[rpnl_col]) if rpnl_col else 0.0,
            currency=str(row[cur_col]).strip() if cur_col else "USD",
            description=str(row[desc_col]).strip() if desc_col else "",
        )
        key = (trade.symbol, trade.date_time, trade.quantity)
        if key not in existing_keys:
            existing_keys.add(key)
            portfolio.trades.append(trade)
            count += 1

    return count
