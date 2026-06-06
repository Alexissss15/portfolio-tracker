"""
Bourse Direct importer — positions (Excel/CSV) + historique des ordres.

Format positions BD (export portefeuille) :
  Nom | ISIN | Cours | Devise | Variation Veille % | Quantité | PRU (EUR)
  | +/- value (EUR) | +/- value % | Valorisation (EUR) | Réglement | MIC | Marché

Format historique ordres BD :
  Date | Sens | ISIN | Libellé | Quantité | Cours | Montant brut | Frais | Montant net | Devise
"""
from __future__ import annotations

import io
import logging
import time
from datetime import datetime
from typing import Optional, Union

import pandas as pd
import yfinance as yf

from models.portfolio import Portfolio, Position, Trade
from services.import_utils import preserve_enriched

logger = logging.getLogger(__name__)

ACCOUNT_ID = "BD"


# ── Column name variants (all lowercase) ────────────────────────────────────

_ISIN_COLS    = ["isin", "code isin", "code_isin"]
_LABEL_COLS   = ["nom", "libellé", "libelle", "titre", "désignation", "designation", "name", "valeur"]
_QTY_COLS     = ["quantité", "quantite", "nombre", "qté", "qte", "titres", "qté détenue", "quantite detenue"]
_PRICE_COLS   = ["cours", "prix", "price", "dernier cours", "cours actuel"]
_PRU_COLS     = ["pru (eur)", "pru", "prix de revient unitaire", "coût unitaire", "prix moyen", "pru eur", "coût moyen"]
_MV_COLS      = ["valorisation (eur)", "valorisation", "valeur actuelle", "valeur portefeuille", "valorisation eur", "montant"]
_PNL_COLS     = ["+/- value (eur)", "+/- value", "plus-value", "+/- value eur", "+/- values (eur)", "plus ou moins value", "+/- val."]
_PNLPCT_COLS  = ["+/- value %", "+/- %", "variation %", "perf %", "rendement %"]
_CCY_COLS     = ["devise", "currency", "monnaie", "devises"]
_DATE_COLS    = ["date", "date opération", "date operation", "date d'opération", "date exécution", "date exec"]
_SENS_COLS    = ["sens", "opération", "operation", "type", "mouvement", "sens opération", "sens operation"]
_GROSS_COLS   = ["montant brut", "montant_brut", "brut", "montant"]
_FEE_COLS     = ["frais ttc", "frais", "commission", "frais de courtage", "frais et taxes"]
_NET_COLS     = ["montant net", "montant_net", "net"]


def detect_bd(text: str) -> bool:
    sample = text[:3000].lower()
    hints = ["bourse direct", "valorisation", "pru (eur)", "+/- value", "euronext",
             "mic", "montant brut", "frais ttc", "réglement", "reglement"]
    return sum(1 for h in hints if h in sample) >= 2


def import_bd_csv(file_content: Union[bytes, str], account: str = ACCOUNT_ID, user_id=None) -> dict:
    errors: list[str] = []
    portfolio = Portfolio.load(user_id)
    portfolio.last_import = datetime.now().isoformat(timespec="seconds")

    frames = _read_all_frames(file_content, errors)
    if not frames:
        return {"portfolio": portfolio, "summary": {}, "errors": errors + ["Aucune donnée lisible dans le fichier"]}

    # Snapshot enriched data before purge — restored after re-import
    _enriched_snapshot = {k: p for k, p in portfolio.positions.items() if p.account == account}
    portfolio.positions = {k: p for k, p in portfolio.positions.items() if p.account != account}

    n_positions = 0
    n_trades    = 0

    for df in frames:
        if df.empty:
            continue
        cols = set(df.columns)

        has_sens = _resolve(cols, _SENS_COLS) is not None
        has_mv   = _resolve(cols, _MV_COLS)   is not None

        if has_sens:
            n_trades += _load_bd_trades(portfolio, df, account, errors)
        elif has_mv or _resolve(cols, _QTY_COLS):
            n_positions += _load_bd_positions(portfolio, df, account, errors, _enriched_snapshot)
        else:
            logger.warning(f"BD: feuille non reconnue, colonnes: {list(df.columns)[:10]}")

    portfolio.save(user_id)
    return {
        "portfolio": portfolio,
        "summary": {
            "import_date":   portfolio.last_import,
            "positions":     n_positions,
            "trades":        n_trades,
            "total_symbols": len(portfolio.positions),
            "account":       account,
        },
        "errors": errors,
    }


# ── File reading ─────────────────────────────────────────────────────────────

_XLS_MAGIC  = b'\xd0\xcf\x11\xe0'  # Old .xls binary → xlrd
_XLSX_MAGIC = b'PK\x03\x04'         # .xlsx (zip) → openpyxl


def _excel_engine(content: bytes) -> Optional[str]:
    if content[:4] == _XLS_MAGIC:
        return "xlrd"
    if content[:4] == _XLSX_MAGIC:
        return "calamine"   # plus tolérant que openpyxl sur les fichiers BD
    return None


def _read_all_frames(content: Union[bytes, str], errors: list) -> list[pd.DataFrame]:
    """
    Read all sheets from Excel (.xls/.xlsx) or parse CSV.
    Auto-detects the real header row (BD sometimes adds title rows at the top).
    Returns list of cleaned DataFrames.
    """
    frames = []

    # ── Excel ──
    if isinstance(content, bytes):
        engine = _excel_engine(content)
        if engine:
            try:
                buf = io.BytesIO(content)
                # List sheets — pass engine explicitly to avoid pandas/openpyxl kwarg bug
                xl = pd.ExcelFile(buf, engine=engine)
                for sheet in xl.sheet_names:
                    try:
                        buf.seek(0)
                        raw = pd.read_excel(buf, sheet_name=sheet,
                                            header=None, dtype=str,
                                            engine=engine).fillna("")
                        header_row = _find_header_row(raw)
                        if header_row is None:
                            logger.warning(f"BD: header non trouvé dans '{sheet}'")
                            continue
                        buf.seek(0)
                        df = pd.read_excel(buf, sheet_name=sheet,
                                           header=header_row, dtype=str,
                                           engine=engine).fillna("")
                        df.columns = [_clean_col(c) for c in df.columns]
                        df = df[df.apply(
                            lambda r: any(v.strip() for v in r.astype(str)), axis=1
                        )]
                        if not df.empty:
                            frames.append(df)
                    except Exception as e:
                        errors.append(f"Feuille '{sheet}': {e}")
            except Exception as e:
                errors.append(f"Erreur Excel: {e}")
            if frames:
                return frames

    # ── CSV (tab / semicolon / comma) ──
    try:
        text = _decode(content)
        sep = _detect_sep(text)
        df = _read_csv_smart(text, sep, errors)
        if df is not None and not df.empty:
            frames.append(df)
    except Exception as e:
        errors.append(f"Erreur CSV: {e}")

    return frames


def _read_csv_smart(text: str, sep: str, errors: list) -> Optional[pd.DataFrame]:
    """Read CSV, auto-detect header row."""
    lines = text.splitlines()
    raw_rows = []
    import csv
    for row in csv.reader(lines, delimiter=sep):
        raw_rows.append(row)

    if not raw_rows:
        return None

    # Find header row
    header_idx = None
    for i, row in enumerate(raw_rows[:15]):
        row_low = [c.strip().lower() for c in row]
        # A good header row contains known column keywords
        matches = sum(1 for c in row_low if any(
            c == v for variants in [_ISIN_COLS, _QTY_COLS, _LABEL_COLS, _MV_COLS, _PRICE_COLS]
            for v in variants
        ))
        if matches >= 2:
            header_idx = i
            break

    if header_idx is None:
        # Fall back: assume first row is header
        header_idx = 0

    headers = [_clean_col(c) for c in raw_rows[header_idx]]
    data_rows = raw_rows[header_idx + 1:]
    # Pad/trim rows
    n = len(headers)
    padded = [r[:n] + [""] * max(0, n - len(r)) for r in data_rows]
    df = pd.DataFrame(padded, columns=headers)
    df = df[df.apply(lambda r: any(v.strip() for v in r.astype(str)), axis=1)]
    return df


def _find_header_row(raw: pd.DataFrame) -> Optional[int]:
    """Find the row index that looks like a header (contains known BD column keywords)."""
    keywords = set()
    for variants in [_ISIN_COLS, _QTY_COLS, _LABEL_COLS, _MV_COLS, _PRICE_COLS, _SENS_COLS]:
        keywords.update(variants)

    for i, row in raw.iterrows():
        values = [_clean_col(str(v)) for v in row]
        matches = sum(1 for v in values if v in keywords)
        if matches >= 2:
            return i  # type: ignore

    return None


# ── Data loading ─────────────────────────────────────────────────────────────

def _load_bd_positions(portfolio: Portfolio, df: pd.DataFrame, account: str, errors: list,
                       enriched_snapshot: dict | None = None) -> int:
    cols = set(df.columns)
    isin_col   = _resolve(cols, _ISIN_COLS)
    label_col  = _resolve(cols, _LABEL_COLS)
    qty_col    = _resolve(cols, _QTY_COLS)
    price_col  = _resolve(cols, _PRICE_COLS)
    pru_col    = _resolve(cols, _PRU_COLS)
    mv_col     = _resolve(cols, _MV_COLS)
    pnl_col    = _resolve(cols, _PNL_COLS)
    pnlpct_col = _resolve(cols, _PNLPCT_COLS)
    ccy_col    = _resolve(cols, _CCY_COLS)

    if not qty_col:
        errors.append(f"BD positions: colonne quantité introuvable. Colonnes: {list(cols)}")
        return 0

    count = 0
    for _, row in df.iterrows():
        # Try ISIN first, fall back to Nom
        isin  = _str(row, isin_col).upper()
        label = _str(row, label_col)

        symbol = isin if isin and isin not in ("", "NAN", "ISIN", "N/A", "-") else label.upper()
        if not symbol or symbol in ("NOM", "TITRE", "LIBELLE", ""):
            continue

        qty = _float(row, qty_col)
        if qty <= 0:
            continue

        price    = _float(row, price_col)
        avg_cost = _float(row, pru_col) if pru_col else price
        mv       = _float(row, mv_col)  if mv_col  else qty * price
        pnl      = _float(row, pnl_col) if pnl_col else (mv - qty * avg_cost)
        pnl_pct  = _pct(row,   pnlpct_col) if pnlpct_col else 0.0
        ccy      = _str(row, ccy_col).upper() or "EUR"
        desc     = label or symbol

        # Resolve ISIN → ticker (e.g. FR0000071946 → ALTEN.PA)
        ticker = _resolve_ticker(symbol) if len(symbol) == 12 else symbol
        time.sleep(0.15)  # avoid rate limiting

        key = f"{ticker}_{account}"
        pos = Position(
            symbol=ticker,
            description=desc,
            quantity=qty,
            avg_cost=avg_cost,
            currency=ccy,
            current_price=price,
            market_value=mv,
            unrealized_pnl=round(pnl, 4),
            unrealized_pnl_pct=round(pnl_pct, 2),
            account=account,
        )
        # Restore enriched data (geo_weights, sector_weights, ter, etc.) from snapshot
        preserve_enriched(pos, (enriched_snapshot or {}).get(key))
        portfolio.positions[key] = pos
        count += 1
        logger.info(f"BD: {symbol} → {ticker} | {desc[:28]} | qty={qty} | mv={mv:.2f}€")

    return count


def _load_bd_trades(portfolio: Portfolio, df: pd.DataFrame, account: str, errors: list) -> int:
    cols = set(df.columns)
    date_col  = _resolve(cols, _DATE_COLS)
    sens_col  = _resolve(cols, _SENS_COLS)
    isin_col  = _resolve(cols, _ISIN_COLS)
    label_col = _resolve(cols, _LABEL_COLS)
    qty_col   = _resolve(cols, _QTY_COLS)
    price_col = _resolve(cols, _PRICE_COLS)
    gross_col = _resolve(cols, _GROSS_COLS)
    fee_col   = _resolve(cols, _FEE_COLS)
    ccy_col   = _resolve(cols, _CCY_COLS)

    if not qty_col or not (isin_col or label_col):
        errors.append(f"BD trades: colonnes manquantes. Colonnes: {list(cols)}")
        return 0

    existing = {(t.symbol, t.date_time, t.quantity) for t in portfolio.trades}
    count = 0

    for _, row in df.iterrows():
        isin  = _str(row, isin_col).upper()
        label = _str(row, label_col)
        symbol = isin if isin and isin not in ("", "NAN", "-") else label.upper()
        if not symbol:
            continue

        qty = _float(row, qty_col)
        if qty == 0:
            continue

        sens = _str(row, sens_col).lower() if sens_col else "achat"
        is_sell = any(k in sens for k in ["vente", "sell", "cession", "remb"])
        qty = -abs(qty) if is_sell else abs(qty)

        price    = _float(row, price_col)
        gross    = _float(row, gross_col) if gross_col else abs(qty * price)
        fee      = _float(row, fee_col)   if fee_col   else 0.0
        proceeds = gross if is_sell else -gross
        ccy      = _str(row, ccy_col).upper() or "EUR"
        dt       = _parse_date(_str(row, date_col))

        trade = Trade(
            symbol=symbol,
            date_time=dt,
            quantity=qty,
            price=price,
            commission=-abs(fee),
            proceeds=proceeds,
            currency=ccy,
            description=label or symbol,
            account=account,
        )
        key = (trade.symbol, trade.date_time, trade.quantity)
        if key not in existing:
            existing.add(key)
            portfolio.trades.append(trade)
            count += 1

    return count


# ── ISIN → Ticker resolution ─────────────────────────────────────────────────

_isin_cache: dict[str, str] = {}

def _resolve_ticker(isin: str) -> str:
    """
    Convert ISIN to yfinance ticker symbol.
    e.g. FR0000071946 → ALTEN.PA
    Returns the ISIN unchanged if lookup fails.
    """
    if not isin or len(isin) != 12:
        return isin
    if isin in _isin_cache:
        return _isin_cache[isin]

    try:
        t = yf.Ticker(isin)
        sym = (t.info or {}).get("symbol", "")
        if sym and 1 < len(sym) < 25 and sym != isin:
            _isin_cache[isin] = sym
            logger.info(f"ISIN {isin} → {sym}")
            return sym
    except Exception as e:
        logger.debug(f"ISIN lookup failed for {isin}: {e}")

    _isin_cache[isin] = isin
    return isin


# ── Helpers ──────────────────────────────────────────────────────────────────

def _clean_col(c: str) -> str:
    return str(c).strip().lower().replace("\xa0", " ")


def _resolve(cols: set, candidates: list) -> Optional[str]:
    for c in candidates:
        if c in cols:
            return c
    return None


def _str(row, col: Optional[str]) -> str:
    if not col:
        return ""
    return str(row.get(col, "")).strip().replace("\xa0", "")


def _float(row, col: Optional[str]) -> float:
    if not col:
        return 0.0
    try:
        v = str(row.get(col, "")).replace("\xa0", "").replace(" ", "").replace(",", ".")
        return float(v)
    except Exception:
        return 0.0


def _pct(row, col: Optional[str]) -> float:
    """Parse percentage — handles both '-8,48%' strings and raw floats like -0.0847."""
    if not col:
        return 0.0
    try:
        v = str(row.get(col, "")).replace("\xa0", "").replace(" ", "").replace(",", ".").replace("%", "")
        f = float(v)
        # calamine returns raw ratio (e.g. -0.084) — convert to %
        if abs(f) < 2.0 and f != 0.0:
            return round(f * 100, 4)
        return f
    except Exception:
        return 0.0


def _parse_date(raw: str) -> str:
    for fmt in ("%d/%m/%Y", "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S",
                "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw[:len(fmt)], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw or datetime.now().strftime("%Y-%m-%d")


def _detect_sep(text: str) -> str:
    counts = {"\t": text.count("\t"), ";": text.count(";"), ",": text.count(",")}
    return max(counts, key=counts.get)


def _decode(content: Union[bytes, str]) -> str:
    if isinstance(content, str):
        return content
    for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("Cannot decode file")
