from collections import defaultdict
from datetime import datetime

import yfinance as yf
from flask import Blueprint, jsonify, render_template

from models.portfolio import Portfolio
from services.market_data import _yf_symbol

bp = Blueprint("dividends", __name__)


@bp.route("/dividends")
def dividends_page():
    return render_template("dividends.html")


@bp.route("/api/dividends")
def dividends_data():
    portfolio = Portfolio.load()
    today = datetime.today().date()

    received = []       # historical dividends paid
    upcoming = []       # future ex-dividend dates
    monthly_totals = defaultdict(float)  # YYYY-MM -> EUR amount

    for sym, pos in portfolio.positions.items():
        if pos.quantity <= 0:
            continue
        yf_sym = _yf_symbol(sym, pos.currency)
        rate = portfolio.fx_rates.get(pos.currency.upper(), 1.0) if pos.currency != "EUR" else 1.0

        # --- Historical dividends ---
        try:
            ticker = yf.Ticker(yf_sym)
            divs = ticker.dividends  # pandas Series indexed by date
            if divs is not None and not divs.empty:
                # First purchase date for this symbol
                sym_trades = [t for t in portfolio.trades if t.symbol == sym]
                if not sym_trades:
                    continue
                first_buy = min(t.date_time[:10] for t in sym_trades if t.quantity > 0)

                for dt, amount in divs.items():
                    date_str = str(dt)[:10]
                    # Only dividends after first purchase
                    if date_str < first_buy:
                        continue
                    # Qty held on that date (from trades) — must be > 0
                    qty = sum(
                        t.quantity for t in sym_trades
                        if t.date_time[:10] <= date_str
                    )
                    if qty <= 0:
                        continue
                    gross = float(amount) * qty
                    gross_eur = round(gross * rate, 2)
                    month = date_str[:7]
                    monthly_totals[month] += gross_eur
                    received.append({
                        "symbol":    sym,
                        "date":      date_str,
                        "amount":    round(float(amount), 4),
                        "qty":       qty,
                        "gross":     round(gross, 2),
                        "gross_eur": gross_eur,
                        "currency":  pos.currency,
                    })
        except Exception:
            pass

        # --- Upcoming ---
        if pos.ex_dividend_date:
            try:
                ex_date = datetime.strptime(pos.ex_dividend_date[:10], "%Y-%m-%d").date()
                if ex_date >= today:
                    ticker = yf.Ticker(yf_sym) if 'ticker' not in dir() else ticker
                    divs = ticker.dividends

                    # Last dividend amount = best estimate of next payment
                    last_amount = float(pos.dividend_rate / 4) if pos.dividend_rate else 0.0
                    frequency_label = "trimestriel"

                    if divs is not None and not divs.empty:
                        last_amount = float(divs.iloc[-1])

                        # Detect frequency from gaps between last payments
                        if len(divs) >= 3:
                            dates = [d.date() for d in divs.index[-4:]]
                            gaps = [(dates[i+1] - dates[i]).days for i in range(len(dates)-1)]
                            avg_gap = sum(gaps) / len(gaps)
                            if avg_gap < 45:
                                frequency_label = "mensuel"
                            elif avg_gap < 100:
                                frequency_label = "trimestriel"
                            elif avg_gap < 200:
                                frequency_label = "semestriel"
                            else:
                                frequency_label = "annuel"

                    est_next = round(last_amount * pos.quantity, 4)
                    est_next_eur = round(est_next * rate, 2)
                    est_annual = pos.dividend_rate * pos.quantity if pos.dividend_rate else est_next * (12 / {"mensuel":1,"trimestriel":3,"semestriel":6,"annuel":12}[frequency_label])
                    est_annual_eur = round(est_annual * rate, 2)

                    upcoming.append({
                        "symbol":          sym,
                        "description":     pos.description,
                        "ex_date":         str(ex_date),
                        "last_amount":     round(last_amount, 4),
                        "frequency":       frequency_label,
                        "qty":             pos.quantity,
                        "est_next_eur":    est_next_eur,
                        "est_annual_eur":  est_annual_eur,
                        "currency":        pos.currency,
                    })
            except Exception:
                pass

    received.sort(key=lambda x: x["date"], reverse=True)
    upcoming.sort(key=lambda x: x["ex_date"])

    total_received_eur = round(sum(r["gross_eur"] for r in received), 2)
    total_upcoming_eur = round(sum(u["est_next_eur"] for u in upcoming), 2)

    # Revenu annuel estimé = dividendes reçus sur les 12 derniers mois
    from datetime import timedelta
    one_year_ago = str((today - timedelta(days=365)))
    est_annual_eur = round(sum(
        r["gross_eur"] for r in received if r["date"] >= one_year_ago
    ), 2)

    monthly = [
        {"month": k, "value": round(v, 2)}
        for k, v in sorted(monthly_totals.items())
    ]

    return jsonify({
        "received":           received,
        "upcoming":           upcoming,
        "monthly":            monthly,
        "total_received_eur": total_received_eur,
        "total_upcoming_eur": total_upcoming_eur,
        "est_annual_eur":     est_annual_eur,
    })
