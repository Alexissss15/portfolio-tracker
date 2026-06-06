import xml.etree.ElementTree as ET
from datetime import datetime

import requests
from flask import Blueprint, render_template, jsonify, abort, request

from models.portfolio import Portfolio
from services.market_data import get_historical_prices, _yf_symbol
from services.etf_enricher import fetch_etf_data
from services.sec_edgar import get_filings

bp = Blueprint("positions", __name__)


@bp.route("/position/<path:symbol>")
def position_detail(symbol: str):
    return render_template("position_detail.html", symbol=symbol.upper())


@bp.route("/api/position/<path:symbol>")
def position_data(symbol: str):
    portfolio = Portfolio.load()
    sym_upper = symbol.upper()
    # Try direct key first (e.g. "AAPL_IB"), then search by pos.symbol field
    pos = portfolio.positions.get(sym_upper)
    if not pos:
        for p in portfolio.positions.values():
            if p.symbol.upper() == sym_upper:
                pos = p
                break
    if not pos:
        abort(404)

    trades = [
        t.to_dict() for t in portfolio.trades
        if t.symbol == pos.symbol
    ]
    trades.sort(key=lambda t: t.get("date_time", ""), reverse=True)

    yf_sym = _yf_symbol(symbol.upper(), pos.currency)
    history = get_historical_prices(yf_sym, period="1y")

    return jsonify({
        "position": pos.to_dict(),
        "trades":   trades,
        "history":  history,
    })


@bp.route("/api/etf/<path:symbol>")
def etf_data(symbol: str):
    """
    Rich ETF data: holdings, sector breakdown, country/geo exposure.
    Sources: Morningstar (primary) → yfinance (fallback).
    """
    sym_upper = symbol.upper()
    portfolio = Portfolio.load()
    pos = portfolio.positions.get(sym_upper)
    if not pos:
        for p in portfolio.positions.values():
            if p.symbol.upper() == sym_upper:
                pos = p
                break
    if not pos:
        abort(404)

    yf_sym = _yf_symbol(pos.symbol, pos.currency) if not any(c.isspace() for c in pos.symbol) else None
    isin   = getattr(pos, "isin", None)

    data = fetch_etf_data(
        isin=isin,
        name=pos.description or pos.symbol,
        yf_symbol=yf_sym,
    )
    return jsonify(data)


@bp.route("/earnings")
def earnings_page():
    return render_template("earnings.html")


@bp.route("/api/news/<symbol>")
def news(symbol: str):
    symbol = symbol.upper()
    portfolio = Portfolio.load()
    pos = portfolio.positions.get(symbol)
    yf_sym = _yf_symbol(symbol, pos.currency if pos else "USD")
    results = []
    try:
        url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={yf_sym}&region=US&lang=en-US"
        resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        root = ET.fromstring(resp.text)
        ns = {"media": "http://search.yahoo.com/mrss/"}
        # Keywords to match against title for relevance filtering
        description = (pos.description if pos else "").lower()
        keywords = [symbol.lower(), yf_sym.lower()]
        # Add significant words from company name (skip short/generic words)
        SKIP = {"the","inc","corp","co","ltd","plc","group","sa","nv","ag","se","lp","llc","class","a","b"}
        if description:
            keywords += [w for w in description.replace(".", " ").split() if len(w) > 3 and w not in SKIP]

        for item in root.findall(".//item")[:25]:  # scan more, filter down
            title = item.findtext("title", "").strip()
            link  = item.findtext("link", "").strip()
            pub   = item.findtext("pubDate", "").strip()
            source = item.findtext("source", symbol).strip()
            # relevance check — title must contain at least one keyword
            title_lower = title.lower()
            if not any(kw in title_lower for kw in keywords):
                continue
            # thumbnail
            thumb = None
            media = item.find("media:content", ns)
            if media is not None:
                thumb = media.get("url")
            # format date
            try:
                dt = datetime.strptime(pub, "%a, %d %b %Y %H:%M:%S %z")
                pub = dt.strftime("%d/%m/%Y %H:%M")
            except Exception:
                pass
            if title and link:
                results.append({"title": title, "url": link, "published": pub,
                                 "source": source, "thumbnail": thumb})
            if len(results) >= 10:
                break
    except Exception:
        pass
    return jsonify(results)


@bp.route("/api/filings/<symbol>")
def filings(symbol: str):
    symbol = symbol.upper()
    portfolio = Portfolio.load()
    pos = portfolio.positions.get(symbol)
    # SEC EDGAR = US stocks only
    if pos and pos.currency not in ("USD",):
        return jsonify({"error": "SEC EDGAR disponible uniquement pour les actions US.", "filings": []})
    forms = request.args.getlist("forms") or ["10-K", "10-Q", "8-K"]
    data = get_filings(symbol, forms=forms, limit=30)
    return jsonify({"filings": data})


@bp.route("/api/earnings")
def earnings_calendar():
    portfolio = Portfolio.load()
    events = [
        {
            "symbol":   sym,
            "date":     pos.next_earnings,
            "company":  pos.description,
        }
        for sym, pos in portfolio.positions.items()
        if pos.next_earnings
    ]
    events.sort(key=lambda e: e["date"])
    return jsonify(events)
