from flask import Blueprint, render_template, jsonify, request as flask_request
from collections import defaultdict

from models.portfolio import Portfolio
from services.market_data import enrich_portfolio, get_portfolio_history
from services.geo_helpers import normalize_sector, resolve_geo_region


def _compute_closed_positions(portfolio: Portfolio) -> tuple[list[dict], float]:
    FX_SYMBOLS = {"EUR.USD", "EUR.CAD", "USD.CAD", "EUR.GBP"}
    qty_by_sym: dict[str, float] = defaultdict(float)
    proceeds_by_sym: dict[str, float] = defaultdict(float)
    currency_by_sym: dict[str, str] = {}
    trades_by_sym: dict[str, list] = defaultdict(list)

    for t in portfolio.trades:
        if t.symbol in FX_SYMBOLS:
            continue
        qty_by_sym[t.symbol] += t.quantity
        proceeds_by_sym[t.symbol] += t.proceeds
        currency_by_sym[t.symbol] = t.currency
        trades_by_sym[t.symbol].append(t)

    closed = []
    total_eur = 0.0

    for sym, net_qty in qty_by_sym.items():
        if abs(net_qty) > 0.001:
            continue
        pnl = proceeds_by_sym[sym]
        currency = currency_by_sym.get(sym, "USD")
        pnl_eur = portfolio.to_eur(pnl, currency)
        total_eur += pnl_eur
        last_trade  = max(trades_by_sym[sym], key=lambda t: t.date_time)
        first_trade = min(trades_by_sym[sym], key=lambda t: t.date_time)
        closed.append({
            "symbol":       sym,
            "pnl":          round(pnl, 2),
            "pnl_eur":      round(pnl_eur, 2),
            "currency":     currency,
            "open_date":    first_trade.date_time[:10],
            "close_date":   last_trade.date_time[:10],
            "trades_count": len(trades_by_sym[sym]),
        })

    closed.sort(key=lambda x: x["close_date"], reverse=True)
    return closed, round(total_eur, 2)


bp = Blueprint("dashboard", __name__)


@bp.route("/")
def index():
    return render_template("dashboard.html")


@bp.route("/api/portfolio")
def portfolio_data():
    portfolio = Portfolio.load()
    account_filter = flask_request.args.get("account", "all")

    def _pos_iter():
        for p in portfolio.positions.values():
            if account_filter == "all" or getattr(p, "account", "IB") == account_filter:
                yield p

    positions = []
    for p in _pos_iter():
        d = p.to_dict()
        d["market_value_eur"]   = round(portfolio.to_eur(p.market_value, p.currency), 2)
        d["unrealized_pnl_eur"] = round(portfolio.to_eur(p.unrealized_pnl, p.currency), 2)
        positions.append(d)

    sector_totals: dict[str, float] = defaultdict(float)
    for p in _pos_iter():
        mv_eur = portfolio.to_eur(p.market_value, p.currency)
        if p.sector_weights:
            total_pct = sum(p.sector_weights.values())
            for sec, pct in p.sector_weights.items():
                sector_totals[normalize_sector(sec)] += mv_eur * (pct / total_pct)
        else:
            sector = p.sector or ""
            if not sector or len(sector) > 40 or any(w in sector.lower() for w in ["asset management","partners","fund","gestion"]):
                sector = "Autre" if p.asset_class != "ETF" else None
            if sector:
                sector_totals[normalize_sector(sector)] += mv_eur

    geo_totals: dict[str, float] = defaultdict(float)
    for p in _pos_iter():
        mv_eur = portfolio.to_eur(p.market_value, p.currency)
        region_weights = resolve_geo_region(p)
        if region_weights is None:
            continue
        total_pct = sum(region_weights.values()) or 1.0
        for region, pct in region_weights.items():
            geo_totals[region] += mv_eur * (pct / total_pct)

    closed_positions, total_realized_eur = _compute_closed_positions(portfolio)
    active_accounts = list({getattr(p, "account", "IB") for p in portfolio.positions.values()})

    return jsonify({
        "total_value":        round(portfolio.total_market_value, 2),
        "total_cost":         round(portfolio.total_cost_basis, 2),
        "total_pnl":          round(portfolio.total_unrealized_pnl, 2),
        "total_pnl_pct":      round(portfolio.total_unrealized_pnl_pct, 2),
        "total_realized_eur": total_realized_eur,
        "last_import":        portfolio.last_import,
        "fx_rates":           portfolio.fx_rates,
        "positions":          positions,
        "closed_positions":   closed_positions,
        "sector_breakdown": [
            {"sector": k, "value": round(v, 2)}
            for k, v in sorted(sector_totals.items(), key=lambda x: -x[1])
        ],
        "geo_breakdown": [
            {"region": k, "value": round(v, 2)}
            for k, v in sorted(geo_totals.items(), key=lambda x: -x[1])
        ],
        "active_accounts": active_accounts,
        "account_filter":  account_filter,
    })


@bp.route("/api/portfolio/history")
def portfolio_history():
    portfolio = Portfolio.load()
    period = flask_request.args.get("period", "2y")
    data = get_portfolio_history(portfolio, period=period)
    return jsonify(data)


@bp.route("/api/refresh", methods=["POST"])
def refresh():
    portfolio = Portfolio.load()
    if not portfolio.positions:
        return jsonify({"error": "No positions loaded. Import a CSV first."}), 400

    warnings = enrich_portfolio(portfolio)
    portfolio.save()

    from services.market_data import HISTORY_CACHE_FILE
    try:
        if HISTORY_CACHE_FILE.exists():
            HISTORY_CACHE_FILE.unlink()
    except Exception:
        pass

    return jsonify({"success": True, "warnings": warnings})
