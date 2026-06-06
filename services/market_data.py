"""
Yahoo Finance data fetcher via yfinance.
Enriches portfolio positions with live prices and key ratios.
"""

import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import yfinance as yf

from models.portfolio import Portfolio, Position

HISTORY_CACHE_FILE = Path(__file__).parent.parent / "data" / "portfolio_history.json"
HISTORY_CACHE_TTL_HOURS = 12

logger = logging.getLogger(__name__)


def fetch_fx_rates(portfolio: Portfolio):
    """Fetch EUR/USD and EUR/CAD rates, store as USD->EUR and CAD->EUR."""
    currencies = {p.currency for p in portfolio.positions.values() if p.currency != "EUR"}
    for currency in currencies:
        pair = f"EUR{currency}=X"
        try:
            ticker = yf.Ticker(pair)
            hist = ticker.history(period="1d")
            if not hist.empty:
                eur_per_foreign = float(hist["Close"].iloc[-1])
                # rate stored as foreign->EUR (e.g. 1 USD = 0.92 EUR)
                portfolio.fx_rates[currency] = round(1 / eur_per_foreign, 6)
        except Exception as exc:
            logger.warning("FX rate failed for %s: %s", pair, exc)


def enrich_portfolio(portfolio: Portfolio) -> list[str]:
    """Fetch live data for all positions. Returns a list of warning strings."""
    errors = []

    fetch_fx_rates(portfolio)

    positions = [(key, p) for key, p in portfolio.positions.items()
                 if p.asset_class in ("STK", "ETF", "")]

    if not positions:
        return errors

    for i, (key, pos) in enumerate(positions):
        try:
            # Use pos.symbol (clean ticker e.g. ATE.PA) not the dict key (e.g. ATE.PA_BD)
            yf_sym = _yf_symbol(pos.symbol, pos.currency)
            ticker = yf.Ticker(yf_sym)
            _enrich_position(pos, ticker)
            logger.info("Enriched %s (%s) → %.2f", pos.symbol, yf_sym, pos.current_price)
        except Exception as exc:
            errors.append(f"{pos.symbol}: {exc}")
            logger.warning("Failed to fetch %s: %s", pos.symbol, exc)
        if i < len(positions) - 1:
            time.sleep(0.2)

    portfolio.save()
    return errors


def _yf_symbol(symbol: str, currency: str) -> str:
    """
    Map symbol + currency to Yahoo Finance ticker.
    - If symbol already contains an exchange suffix (dot + 1-4 uppercase letters),
      return as-is (BD/TR tickers e.g. ATE.PA, STLAM.MI).
    - If symbol contains spaces or parentheses, it's a full product name not a
      ticker (e.g. TR positions like 'PHYSICAL GOLD USD (ACC)') — return as-is
      so the caller skips it gracefully on lookup failure.
    - Otherwise add exchange suffix based on currency (IB-style bare symbols).
    """
    import re
    # Already has exchange suffix
    if re.search(r'\.[A-Z]{1,4}$', symbol):
        return symbol
    # Full product name — not a valid yfinance ticker
    if ' ' in symbol or '(' in symbol:
        return symbol
    # IB bare symbols: add suffix by currency
    suffix_map = {"CAD": ".TO", "GBP": ".L", "EUR": ".PA"}
    suffix = suffix_map.get(currency.upper(), "")
    return symbol + suffix if suffix else symbol


_ETF_NAME_HINTS = (
    "ucits", " etf", "(acc)", "(dist)", "(c)", "(d)", " acc ", " dist ",
    "index fund", "msci", "s&p 500", "stoxx", "cac 40", "nasdaq",
    "world quality", "amundi", "lyxor", "ishares", "xtrackers", "vanguard etf",
    "invesco", "spdr", "bnp easy", "wisdomtree",
)

# ── Commodity ETF detection ──────────────────────────────────────────────────
_COMMODITY_MAP: dict[str, str] = {
    # Gold
    "gold": "Or", "or usd": "Or", "gold usd": "Or", "physical gold": "Or",
    # Silver
    "silver": "Argent", "physical silver": "Argent",
    # Copper
    "copper": "Cuivre", "physical copper": "Cuivre",
    # Platinum / Palladium
    "platinum": "Platine", "palladium": "Palladium",
    # Oil & Gas
    "oil": "Pétrole", "crude": "Pétrole", "brent": "Pétrole",
    "natural gas": "Gaz naturel", "gas": "Gaz naturel",
    # Broad commodities
    "commodity": "Matières premières", "commodities": "Matières premières",
    "bloomberg commodity": "Matières premières",
    # Agriculture
    "wheat": "Agriculture", "corn": "Agriculture", "agriculture": "Agriculture",
    # Energy
    "energy": "Énergie",
    # Metals
    "metal": "Métaux", "metals": "Métaux", "industrial metal": "Métaux",
}

def _detect_commodity(name: str) -> Optional[str]:
    """Return commodity sector name if ETF tracks a commodity, else None."""
    n = (name or "").lower()
    for keyword, label in _COMMODITY_MAP.items():
        if keyword in n:
            return label
    return None

def _name_looks_like_etf(name: str) -> bool:
    n = (name or "").lower()
    return any(h in n for h in _ETF_NAME_HINTS)


def _enrich_position(pos: Position, ticker: yf.Ticker):
    info = {}
    try:
        info = ticker.fast_info
    except Exception:
        pass

    # Current price
    try:
        pos.current_price = float(info.last_price or 0)
    except Exception:
        pos.current_price = 0.0

    if pos.current_price == 0:
        try:
            hist = ticker.history(period="1d")
            if not hist.empty:
                pos.current_price = float(hist["Close"].iloc[-1])
        except Exception:
            pass

    # Recalculate live P&L
    if pos.current_price and pos.avg_cost:
        pos.market_value = pos.current_price * pos.quantity
        pos.unrealized_pnl = (pos.current_price - pos.avg_cost) * pos.quantity
        cost = pos.avg_cost * pos.quantity
        pos.unrealized_pnl_pct = round(pos.unrealized_pnl / cost * 100, 2) if cost else 0.0

    # Full info — stocks and ETFs
    try:
        full_info = ticker.info
        quote_type = full_info.get("quoteType", "").upper()
        # Also detect ETF from description/name when yfinance quoteType is wrong/missing
        is_etf = (quote_type in ("ETF", "MUTUALFUND")
                  or _name_looks_like_etf(pos.description)
                  or _name_looks_like_etf(full_info.get("longName", "")))

        if not pos.description or pos.description == pos.symbol:
            pos.description = full_info.get("longName", pos.symbol) or pos.symbol

        if is_etf:
            # ── ETF-specific fields ──
            pos.asset_class = "ETF"
            # Detect commodity ETF first — different treatment from equity ETFs
            commodity = _detect_commodity(pos.description or pos.symbol)
            if commodity:
                pos.sector       = commodity          # e.g. "Or", "Cuivre"
                pos.geo_exposure = "Matières premières"  # no geographic meaning
                pos.geo_weights  = None                  # no look-through
                pos.sector_weights = {commodity: 100.0}  # 100% in this commodity
                # Don't try Morningstar look-through for commodities
            pos.ter         = _safe_pct(full_info.get("annualReportExpenseRatio")
                                        or full_info.get("expenseRatio"))
            pos.aum         = _safe(full_info.get("totalAssets"))
            pos.ytd_return  = _safe_pct(full_info.get("ytdReturn")
                                        or full_info.get("threeYearAverageReturn"))
            # Detect Acc vs Dist from name
            name_lower = (pos.description or "").lower()
            if any(k in name_lower for k in ["acc", "accumul", "(c)", "capitaliz"]):
                pos.etf_type = "Acc"
            elif any(k in name_lower for k in ["dist", "distribut", "(d)", "income"]):
                pos.etf_type = "Dist"
            # Category as sector proxy
            cat = full_info.get("category") or full_info.get("fundFamily") or ""
            if cat:
                pos.sector = cat
            # ── Geographic exposure: name-based heuristic ──
            etf_name   = (pos.description or "").lower()
            etf_cat    = cat.lower()
            etf_symbol = pos.symbol.lower()
            geo = _detect_etf_geo(etf_name + " " + etf_cat + " " + etf_symbol)
            if geo:
                pos.geo_exposure = geo

            # ── Look-through geo weights via Morningstar (equity ETFs only) ──
            if not pos.geo_weights and not commodity:
                try:
                    from services.etf_enricher import fetch_etf_data
                    yf_sym = _yf_symbol(pos.symbol, pos.currency)
                    etf_data = fetch_etf_data(
                        isin=getattr(pos, "isin", None),
                        name=pos.description,
                        yf_symbol=yf_sym if " " not in pos.symbol else None,
                    )
                    if etf_data.get("country_weights"):
                        pos.geo_weights = {
                            cw["country"]: cw["weight"]
                            for cw in etf_data["country_weights"]
                            if cw["weight"] > 0.5
                        }
                    if etf_data.get("sector_weights"):
                        pos.sector_weights = {
                            sw["sector"]: sw["weight"]
                            for sw in etf_data["sector_weights"]
                            if sw["weight"] > 0.3
                        }
                        # Clear the wrong fundFamily label
                        pos.sector = ""
                    # Also update TER/AUM from Morningstar if better
                    if etf_data.get("ter") and not pos.ter:
                        pos.ter = etf_data["ter"]
                except Exception as exc:
                    logger.debug("ETF geo look-through failed for %s: %s", pos.symbol, exc)
        else:
            # ── Stock-specific fields ──
            pos.pe_ratio      = _safe(full_info.get("trailingPE"))
            pos.ev_ebitda     = _safe(full_info.get("enterpriseToEbitda"))
            pos.profit_margin = _safe(full_info.get("profitMargins"))
            if pos.profit_margin:
                pos.profit_margin = round(pos.profit_margin * 100, 2)
            pos.sector   = full_info.get("sector", pos.sector) or pos.sector
            pos.industry = full_info.get("industry", pos.industry) or pos.industry
            pos.country  = full_info.get("country") or pos.country
            pos.ir_website = _resolve_ir_website(pos.symbol, full_info)

        # Dividends (both stocks and distributing ETFs)
        pos.dividend_rate = _safe(full_info.get("dividendRate")) or _safe(full_info.get("yield"))
        ex_div = full_info.get("exDividendDate")
        if ex_div:
            try:
                pos.ex_dividend_date = str(datetime.fromtimestamp(int(ex_div)).date()) if isinstance(ex_div, (int, float)) else str(ex_div)[:10]
            except Exception:
                pos.ex_dividend_date = str(ex_div)[:10]

    except Exception as exc:
        logger.debug("Could not fetch full info for %s: %s", pos.symbol, exc)

    # Next earnings date — yfinance returns dict or DataFrame depending on version
    try:
        cal = ticker.calendar
        if isinstance(cal, dict):
            # New yfinance: {"Earnings Date": [datetime, ...], ...}
            dates = cal.get("Earnings Date") or cal.get("earningsDate") or []
            if dates:
                pos.next_earnings = str(dates[0])[:10]
        elif cal is not None:
            # Old yfinance: DataFrame
            try:
                if not cal.empty:
                    col = next((c for c in cal.columns if "Earnings" in c), None)
                    if col:
                        val = cal[col].iloc[0]
                        if val:
                            pos.next_earnings = str(val)[:10]
            except Exception:
                pass
    except Exception as exc:
        logger.debug("Earnings date failed for %s: %s", pos.symbol, exc)


def get_historical_prices(symbol: str, period: str = "1y") -> list[dict]:
    """Return OHLCV list for charting."""
    try:
        ticker = yf.Ticker(symbol)
        hist = ticker.history(period=period)
        if hist.empty:
            return []
        hist = hist.reset_index()
        return [
            {
                "date":   str(r["Date"])[:10],
                "open":   round(float(r["Open"]), 4),
                "high":   round(float(r["High"]), 4),
                "low":    round(float(r["Low"]), 4),
                "close":  round(float(r["Close"]), 4),
                "volume": int(r["Volume"]),
            }
            for _, r in hist.iterrows()
        ]
    except Exception as exc:
        logger.warning("Historical prices failed for %s: %s", symbol, exc)
        return []


# Known correct IR URLs (overrides yfinance which often returns stale/wrong URLs)
_IR_OVERRIDES: dict = {
    "AMZN":  "https://ir.aboutamazon.com",
    "GOOG":  "https://abc.xyz/investor-relations/",
    "GOOGL": "https://abc.xyz/investor-relations/",
    "MSFT":  "https://www.microsoft.com/en-us/investor",
    "AAPL":  "https://investor.apple.com",
    "UBER":  "https://investor.uber.com",
    "HIMS":  "https://investors.forhims.com",
    "CPNG":  "https://ir.coupang.com",
    "BWXT":  "https://investors.bwxt.com",
    "ACN":   "https://investor.accenture.com",
    "SPGI":  "https://investor.spglobal.com",
    "V":     "https://investor.visa.com",
    "MA":    "https://investor.mastercard.com",
    "NVO":   "https://www.novonordisk.com/investors.html",
    "ZTS":   "https://ir.zoetis.com",
    "CSU":   "https://www.csisoftware.com/investors",
    "MSCI":  "https://ir.msci.com",
}


def _resolve_ir_website(symbol: str, info: dict) -> Optional[str]:
    """Return best IR URL: override map first, then yfinance, filtering dead URLs."""
    if symbol.upper() in _IR_OVERRIDES:
        return _IR_OVERRIDES[symbol.upper()]
    raw = info.get("irWebsite") or ""
    # Filter out dead phoenix/phx IR platforms
    if any(dead in raw for dead in ("phoenix.zhtml", "phx.corporate-ir.net", "corporate-ir.net")):
        raw = ""
    if raw:
        return raw
    # Fall back to website if it looks like an IR subdomain
    website = info.get("website") or ""
    if any(kw in website for kw in ("investor", "/ir", "ir.")):
        return website
    return None


def _detect_etf_geo(text: str) -> str:
    """
    Infer the *underlying geographic exposure* of an ETF from its name/category/symbol.
    Returns canonical region labels used by geo_helpers.resolve_geo_region:
      "Amérique du Nord", "Europe", "Asie-Pacifique", "Marchés émergents", "Monde", or ""

    Examples:
      "bnp easy s&p 500"    → "Amérique du Nord"
      "amundi msci india"   → "Marchés émergents"
      "lyxor euro stoxx 50" → "Europe"
      "amundi msci world"   → "Monde"
      "ishares emerging"    → "Marchés émergents"
      "amundi cac 40"       → "Europe"
    """
    t = text.lower()

    # World / Global first (before US check, because "world" includes US)
    if any(k in t for k in ["world", "acwi", "all country", "global", "monde"]):
        return "Monde"

    # Emerging Markets (before Asia to catch "msci em", "emerging markets")
    if any(k in t for k in ["emerging", "emergent", "em equity", "msci em", "msci emerging",
                             "india", "inde", "msci india",
                             "china", "chine", "hang seng",
                             "brazil", "brésil",
                             "southeast asia", "asean"]):
        return "Marchés émergents"

    # United States
    if any(k in t for k in [
        "s&p 500", "s&p500", "sp500", "nasdaq", "dow jones", "russell 2000",
        "russell1000", "russell 1000", "us equity", "united states", "usa equity",
        "us large", "us small", "us mid", "msci usa", "msci us ", "wilshire",
        "north america", "amérique du nord",
    ]):
        return "Amérique du Nord"

    # Asia-Pacific developed (Japan, Australia, Korea, HK, Singapore)
    if any(k in t for k in [
        "japan", "japon", "nikkei", "topix",
        "korea", "corée",
        "pacific", "asia pacific", "asia ex",
        "msci asia", "australia",
    ]):
        return "Asie-Pacifique"

    # Europe
    if any(k in t for k in [
        "euro stoxx", "eurostoxx", "stoxx europe", "stoxx 600",
        "cac 40", "cac40", "dax", "ftse 100", "ftse100",
        "euronext", "msci europe", "europe eq", "european equity",
        "euro zone", "eurozone", "msci emu",
        "france", "germany", "italia",
    ]):
        return "Europe"

    return ""


def _safe(val) -> Optional[float]:
    try:
        f = float(val)
        return round(f, 2) if f == f else None  # NaN check
    except (TypeError, ValueError):
        return None


def _safe_pct(val) -> Optional[float]:
    """Convert ratio to %, e.g. 0.0020 → 0.20"""
    v = _safe(val)
    if v is None:
        return None
    # yfinance returns expense ratios as small ratios (0.002 = 0.2%)
    if abs(v) < 1.0:
        return round(v * 100, 3)
    return v


def get_portfolio_history(portfolio: Portfolio, period: str = "2y") -> list[dict]:
    """
    Reconstruct portfolio value over time.

    Two-source approach:
      - Symbols WITH trade history  → trade-based qty reconstruction (accurate)
      - Symbols WITHOUT trade history (snapshot imports) → use current qty from position
        for all historical dates (approximation, but far better than ignoring them)

    Results are cached for HISTORY_CACHE_TTL_HOURS hours.
    """
    # Check cache
    if HISTORY_CACHE_FILE.exists():
        try:
            cached = json.loads(HISTORY_CACHE_FILE.read_text())
            cached_at = datetime.fromisoformat(cached.get("generated_at", "2000-01-01"))
            if datetime.now() - cached_at < timedelta(hours=HISTORY_CACHE_TTL_HOURS):
                return cached["data"]
        except Exception:
            pass

    FX_SYMBOLS = {"EUR.USD", "EUR.CAD", "USD.CAD", "EUR.GBP"}

    # ── Build trade timeline: actual symbol (not dict key) → trades ──────────
    trades_by_sym: dict[str, list] = {}   # sym → [(date, qty, currency)]
    trade_details: dict[str, list] = {}   # sym → [(date, qty, price)]
    for t in portfolio.trades:
        if t.symbol in FX_SYMBOLS:
            continue
        trades_by_sym.setdefault(t.symbol, []).append((t.date_time[:10], t.quantity, t.currency))
        trade_details.setdefault(t.symbol, []).append((t.date_time[:10], t.quantity, t.price))

    # ── Build snapshot map: actual symbol → (qty, currency) ─────────────────
    # For positions imported without individual trades (BD snapshots, etc.)
    snapshot: dict[str, tuple] = {}  # sym → (qty, currency)
    for pos in portfolio.positions.values():
        if pos.quantity > 0 and pos.symbol not in trades_by_sym:
            snapshot[pos.symbol] = (pos.quantity, pos.currency)
        # Also fill currencies for trade-based symbols
        if pos.symbol in trades_by_sym:
            trades_by_sym[pos.symbol] = [
                (d, q, pos.currency) for d, q, _ in trades_by_sym[pos.symbol]
            ]

    # ── All unique real symbols to fetch ─────────────────────────────────────
    all_symbols = set(trades_by_sym.keys()) | set(snapshot.keys())

    # Currency per symbol
    currencies: dict[str, str] = {}
    for sym, trades in trades_by_sym.items():
        currencies[sym] = trades[0][2] if trades else "USD"
    for sym, (qty, ccy) in snapshot.items():
        currencies[sym] = ccy

    # ── Build yfinance ticker map (skip names with spaces — not real tickers) ──
    sym_to_yf: dict[str, str] = {}  # portfolio sym → yfinance ticker
    for sym in all_symbols:
        ccy = currencies.get(sym, "USD")
        yf_sym = _yf_symbol(sym, ccy)
        # Skip full product names (spaces → not valid yfinance tickers)
        if ' ' not in yf_sym and yf_sym:
            sym_to_yf[sym] = yf_sym

    # ── Batch download all tickers + FX in one call ───────────────────────────
    fx_pairs = {"EURUSD=X": "USD", "EURCAD=X": "CAD"}
    all_yf_tickers = list(sym_to_yf.values()) + list(fx_pairs.keys())

    price_history: dict[str, dict] = {}
    fx_history: dict[str, dict] = {}

    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            raw = yf.download(
                all_yf_tickers,
                period=period,
                auto_adjust=True,
                progress=False,
                threads=True,
            )

        # yf.download returns multi-level columns when >1 ticker: (field, ticker)
        # Single ticker returns flat columns.
        if len(all_yf_tickers) == 1:
            closes_df = raw[["Close"]].rename(columns={"Close": all_yf_tickers[0]})
        else:
            closes_df = raw["Close"] if "Close" in raw.columns.get_level_values(0) else raw

        # Build price_history per portfolio symbol
        yf_to_sym = {v: k for k, v in sym_to_yf.items()}
        for yf_ticker in closes_df.columns:
            col = closes_df[yf_ticker].dropna()
            date_close = {str(d)[:10]: float(v) for d, v in col.items()}
            if yf_ticker in fx_pairs:
                ccy = fx_pairs[yf_ticker]
                fx_history[ccy] = {d: round(1 / v, 6) for d, v in date_close.items() if v != 0}
            elif yf_ticker in yf_to_sym:
                sym = yf_to_sym[yf_ticker]
                if date_close:
                    price_history[sym] = date_close

    except Exception as exc:
        logger.warning("Batch download failed (%s), falling back to per-ticker fetch", exc)
        # Fallback: fetch individually
        for pair, ccy in fx_pairs.items():
            try:
                hist = yf.Ticker(pair).history(period=period).reset_index()
                fx_history[ccy] = {str(r["Date"])[:10]: round(1 / float(r["Close"]), 6) for _, r in hist.iterrows()}
            except Exception as e2:
                logger.warning("FX fallback failed %s: %s", pair, e2)
        for sym, yf_sym in sym_to_yf.items():
            try:
                hist = yf.Ticker(yf_sym).history(period=period).reset_index()
                price_history[sym] = {str(r["Date"])[:10]: float(r["Close"]) for _, r in hist.iterrows()}
            except Exception as e2:
                logger.warning("History fallback failed %s: %s", sym, e2)

    # ── Build sorted date axis ────────────────────────────────────────────────
    all_dates = sorted({d for closes in price_history.values() for d in closes})
    if not all_dates:
        return []

    # Forward-fill prices and FX rates
    def _ffill(series: dict) -> dict:
        filled = {}
        last = None
        for d in all_dates:
            if d in series:
                last = series[d]
            if last is not None:
                filled[d] = last
        return filled

    price_history = {sym: _ffill(closes) for sym, closes in price_history.items()}
    fx_history    = {ccy: _ffill(rates)  for ccy, rates  in fx_history.items()}

    # ── Compute portfolio value per date ─────────────────────────────────────
    result = []
    for date in all_dates:
        total_eur = 0.0
        total_cost_eur = 0.0

        # 1) Trade-based positions (accurate qty reconstruction)
        for sym, trades in trades_by_sym.items():
            closes = price_history.get(sym, {})
            price = closes.get(date)
            if price is None:
                continue
            qty = sum(q for d, q, _ in trades if d <= date)
            if qty <= 0:
                continue
            ccy = currencies.get(sym, "USD")
            rate = 1.0 if ccy == "EUR" else fx_history.get(ccy, {}).get(date, portfolio.fx_rates.get(ccy, 1.0))
            total_eur += qty * price * rate
            for d, q, p in trade_details.get(sym, []):
                if d <= date and q > 0:
                    total_cost_eur += q * p * rate

        # 2) Snapshot positions (no trade history — use current qty as constant)
        for sym, (qty, ccy) in snapshot.items():
            closes = price_history.get(sym, {})
            price = closes.get(date)
            if price is None:
                continue
            rate = 1.0 if ccy == "EUR" else fx_history.get(ccy, {}).get(date, portfolio.fx_rates.get(ccy, 1.0))
            total_eur += qty * price * rate
            # Cost proxy: use current avg_cost from position
            for pos in portfolio.positions.values():
                if pos.symbol == sym:
                    total_cost_eur += qty * pos.avg_cost * rate
                    break

        if total_eur > 0:
            pnl_pct = round((total_eur - total_cost_eur) / total_cost_eur * 100, 2) if total_cost_eur > 0 else 0.0
            result.append({
                "date":    date,
                "value":   round(total_eur, 2),
                "cost":    round(total_cost_eur, 2),
                "pnl_pct": pnl_pct,
            })

    # ── Always cap with today's real value ───────────────────────────────────
    today = datetime.now().strftime("%Y-%m-%d")
    real_value = round(portfolio.total_market_value, 2)
    real_cost  = round(portfolio.total_cost_basis, 2)
    real_pnl   = round((real_value - real_cost) / real_cost * 100, 2) if real_cost else 0.0
    if result and result[-1]["date"] < today and real_value > 0:
        result.append({"date": today, "value": real_value, "cost": real_cost, "pnl_pct": real_pnl})
    elif result and result[-1]["date"] == today:
        result[-1] = {"date": today, "value": real_value, "cost": real_cost, "pnl_pct": real_pnl}

    # Save cache
    try:
        HISTORY_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        HISTORY_CACHE_FILE.write_text(json.dumps({
            "generated_at": datetime.now().isoformat(),
            "data": result,
        }, indent=2))
    except Exception:
        pass

    return result
