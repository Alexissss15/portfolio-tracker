"""
Financial Analyst–grade portfolio analysis.
Computes concentration, valuation, performance attribution, risk insights.
"""
from __future__ import annotations

from collections import defaultdict

from flask import Blueprint, jsonify, render_template

from models.portfolio import Portfolio
from services.geo_helpers import normalize_sector, resolve_geo_region

bp = Blueprint("analysis", __name__)


# ── helpers ────────────────────────────────────────────────────────────────

def _pct(part: float, total: float) -> float:
    return round(part / total * 100, 1) if total else 0.0


def _grade(score: float) -> dict:
    """Convert 0-100 score to letter grade + label."""
    if score >= 85:
        return {"letter": "A", "label": "Excellent", "color": "green"}
    if score >= 70:
        return {"letter": "B", "label": "Bon", "color": "green"}
    if score >= 55:
        return {"letter": "C", "label": "Moyen", "color": "yellow"}
    if score >= 40:
        return {"letter": "D", "label": "Risqué", "color": "red"}
    return {"letter": "F", "label": "Très risqué", "color": "red"}


# ── routes ──────────────────────────────────────────────────────────────────

@bp.route("/analysis")
def analysis_page():
    return render_template("analysis.html")


@bp.route("/api/analysis")
def analysis_data():
    portfolio = Portfolio.load()
    positions = list(portfolio.positions.values())

    if not positions:
        return jsonify({"error": "no_data"})

    total_eur = portfolio.total_market_value
    total_cost = portfolio.total_cost_basis

    # ── 1. Holdings enriched ─────────────────────────────────────────────
    holdings = []
    for p in positions:
        if p.quantity <= 0:
            continue
        mv_eur = portfolio.to_eur(p.market_value, p.currency)
        cost_eur = portfolio.to_eur(p.avg_cost * p.quantity, p.currency)
        pnl_eur = mv_eur - cost_eur
        pnl_pct = _pct(pnl_eur, cost_eur)
        weight = _pct(mv_eur, total_eur)
        holdings.append({
            "symbol":        p.symbol,
            "description":   p.description,
            "sector":        p.sector or "Inconnu",
            "country":       p.country or "",
            "currency":      p.currency,
            "weight":        weight,
            "mv_eur":        round(mv_eur, 2),
            "cost_eur":      round(cost_eur, 2),
            "pnl_eur":       round(pnl_eur, 2),
            "pnl_pct":       pnl_pct,
            "pe_ratio":      p.pe_ratio,
            "ev_ebitda":     p.ev_ebitda,
            "profit_margin": p.profit_margin,
            "dividend_rate": p.dividend_rate,
            "current_price": p.current_price,
            "geo_exposure":  p.geo_exposure or "",
            "geo_weights":    p.geo_weights or {},
            "sector_weights": p.sector_weights or {},
            "asset_class":    p.asset_class,
        })

    holdings.sort(key=lambda h: h["weight"], reverse=True)

    # ── 2. Concentration analysis ────────────────────────────────────────
    top1_w  = holdings[0]["weight"] if holdings else 0
    top3_w  = sum(h["weight"] for h in holdings[:3])
    top5_w  = sum(h["weight"] for h in holdings[:5])
    n = len(holdings)

    # Herfindahl–Hirschman Index (0→diversified, 10000→one position)
    hhi = sum((h["weight"] ** 2) for h in holdings)
    # Effective number of positions = 1/HHI (normalised)
    effective_n = round(10000 / hhi, 1) if hhi else n

    # ── 3. Sector breakdown — look-through for ETFs + normalized to French ──
    sector_map: dict[str, float] = defaultdict(float)
    for h in holdings:
        if h.get("sector_weights"):
            total_pct = sum(h["sector_weights"].values())
            for sec, pct in h["sector_weights"].items():
                sector_map[normalize_sector(sec)] += h["weight"] * (pct / total_pct)
        else:
            sec = h["sector"] or ""
            if not sec or len(sec) > 40 or any(w in sec.lower() for w in ["asset management","partners","fund","gestion"]):
                sec = None if h.get("asset_class") == "ETF" else "Autre"
            if sec:
                sector_map[normalize_sector(sec)] += h["weight"]
    sector_breakdown = sorted(
        [{"sector": k, "weight": round(v, 1)} for k, v in sector_map.items()],
        key=lambda x: -x["weight"]
    )
    top_sector = sector_breakdown[0] if sector_breakdown else {"sector": "?", "weight": 0}

    # ── 4. Geography breakdown — commodities excluded, grouped into regions ──
    geo_map: dict[str, float] = defaultdict(float)
    for p in positions:
        if p.quantity <= 0:
            continue
        mv_eur = portfolio.to_eur(p.market_value, p.currency)
        region_weights = resolve_geo_region(p)
        if region_weights is None:
            continue  # commodity or unclassifiable
        total_pct = sum(region_weights.values()) or 1.0
        weight = _pct(mv_eur, total_eur)
        for region, pct in region_weights.items():
            geo_map[region] += weight * (pct / total_pct)
    geo_breakdown = sorted(
        [{"region": k, "weight": round(v, 1)} for k, v in geo_map.items()],
        key=lambda x: -x["weight"]
    )
    us_weight = geo_map.get("Amérique du Nord", 0)

    # ── 5. Currency exposure ─────────────────────────────────────────────
    fx_map: dict[str, float] = defaultdict(float)
    for h in holdings:
        fx_map[h["currency"]] += h["weight"]
    fx_breakdown = sorted(
        [{"currency": k, "weight": round(v, 1)} for k, v in fx_map.items()],
        key=lambda x: -x["weight"]
    )
    usd_weight = fx_map.get("USD", 0)

    # ── 6. Valuation metrics (weighted avg, ignoring None) ───────────────
    def weighted_avg(field: str) -> float | None:
        total_w = sum(h["weight"] for h in holdings if h[field] is not None)
        if not total_w:
            return None
        val = sum(h[field] * h["weight"] for h in holdings if h[field] is not None) / total_w
        return round(val, 1)

    avg_pe     = weighted_avg("pe_ratio")
    avg_evebitda = weighted_avg("ev_ebitda")

    # Expensive / cheap positions
    expensive = [h for h in holdings if h["pe_ratio"] and h["pe_ratio"] > 35]
    cheap     = [h for h in holdings if h["pe_ratio"] and h["pe_ratio"] < 15 and h["pe_ratio"] > 0]

    # ── 7. Performance attribution ───────────────────────────────────────
    best_performers  = sorted(holdings, key=lambda h: h["pnl_pct"], reverse=True)[:3]
    worst_performers = sorted(holdings, key=lambda h: h["pnl_pct"])[:3]

    total_pnl_eur = sum(h["pnl_eur"] for h in holdings)
    total_pnl_pct = _pct(total_pnl_eur, total_cost)

    # Attribution = contribution of each position to total portfolio P&L
    for h in holdings:
        h["pnl_contribution"] = round(h["pnl_eur"] / total_cost * 100, 2) if total_cost else 0

    # ── 8. Dividend yield ────────────────────────────────────────────────
    annual_div_eur = 0.0
    for p in positions:
        if p.dividend_rate and p.quantity > 0:
            rate = portfolio.fx_rates.get(p.currency.upper(), 1.0) if p.currency != "EUR" else 1.0
            annual_div_eur += p.dividend_rate * p.quantity * rate
    div_yield = round(annual_div_eur / total_eur * 100, 2) if total_eur else 0

    # ── 9. Trade-based stats ─────────────────────────────────────────────
    total_commissions = round(sum(abs(t.commission) for t in portfolio.trades), 2)
    fx_trades = {"EUR.USD", "EUR.CAD", "USD.CAD", "EUR.GBP"}
    stock_trades = [t for t in portfolio.trades if t.symbol not in fx_trades]
    buy_trades  = [t for t in stock_trades if t.quantity > 0]
    sell_trades = [t for t in stock_trades if t.quantity < 0]

    # ── 10. Score calculation ─────────────────────────────────────────────
    score = 100.0

    # Concentration penalty
    if top1_w > 30:   score -= 15
    elif top1_w > 20: score -= 8
    if top3_w > 60:   score -= 10
    elif top3_w > 50: score -= 5

    # Sector concentration penalty
    if top_sector["weight"] > 60: score -= 15
    elif top_sector["weight"] > 45: score -= 8

    # Geographic concentration penalty
    if us_weight > 85: score -= 10
    elif us_weight > 70: score -= 4

    # Number of positions
    if n < 5:   score -= 15
    elif n < 8: score -= 5

    # Performance bonus/penalty
    if total_pnl_pct > 15:  score += 5
    elif total_pnl_pct < -10: score -= 10

    # Diversification bonus
    if effective_n >= 8:  score += 5
    elif effective_n < 4: score -= 5

    score = max(0, min(100, round(score)))
    grade = _grade(score)

    # ── 11. Insights (analyst commentary) ────────────────────────────────
    insights = []

    # Concentration
    if top1_w > 25:
        insights.append({
            "type": "warning",
            "category": "Concentration",
            "title": f"{holdings[0]['symbol']} représente {top1_w}% du portefeuille",
            "detail": f"Une seule position domine le portefeuille. Une correction de {holdings[0]['symbol']} aurait un impact majeur. Envisagez de réduire à moins de 20%.",
        })
    if top3_w > 55:
        insights.append({
            "type": "warning",
            "category": "Concentration",
            "title": f"Top 3 positions = {top3_w:.0f}% du portefeuille",
            "detail": f"{', '.join(h['symbol'] for h in holdings[:3])} concentrent plus de la moitié du portefeuille. Diversification insuffisante.",
        })

    # Sector
    if top_sector["weight"] > 50:
        insights.append({
            "type": "warning",
            "category": "Secteur",
            "title": f"Surexposition {top_sector['sector']} ({top_sector['weight']:.0f}%)",
            "detail": f"Plus de la moitié du capital est dans le secteur {top_sector['sector']}. Une rotation sectorielle ou choc réglementaire pourrait amplifier les pertes.",
        })

    # Geography
    if us_weight > 80:
        insights.append({
            "type": "info",
            "category": "Géographie",
            "title": f"{us_weight:.0f}% exposé aux marchés américains",
            "detail": "Le portefeuille est fortement concentré sur les États-Unis. Envisager d'ajouter une exposition Europe/Asie émergente pour réduire le risque pays.",
        })

    # Currency
    if usd_weight > 75:
        insights.append({
            "type": "info",
            "category": "Devises",
            "title": f"{usd_weight:.0f}% en USD — risque de change EUR/USD",
            "detail": "Forte exposition au dollar américain. Une appréciation de l'euro réduirait mécaniquement la valeur du portefeuille en EUR. Aucune couverture identifiée.",
        })

    # Valuation
    if avg_pe and avg_pe > 30:
        insights.append({
            "type": "warning",
            "category": "Valorisation",
            "title": f"P/E moyen pondéré élevé : {avg_pe}x",
            "detail": "Le portefeuille se traite à une prime significative vs. S&P 500 (~21x). Cela reflète des attentes de croissance élevées — une déception pourrait entraîner des multiples de compression.",
        })
    if expensive:
        syms = ", ".join(h["symbol"] for h in expensive[:3])
        insights.append({
            "type": "info",
            "category": "Valorisation",
            "title": f"Positions chères (P/E > 35x) : {syms}",
            "detail": "Ces positions se tradent sur de multiples élevés. Justifiés si la croissance est au rendez-vous, mais sensibles à tout ralentissement.",
        })

    # Performance
    if worst_performers and worst_performers[0]["pnl_pct"] < -15:
        h = worst_performers[0]
        insights.append({
            "type": "warning" if h["pnl_pct"] < -25 else "info",
            "category": "Performance",
            "title": f"{h['symbol']} en baisse de {abs(h['pnl_pct']):.1f}%",
            "detail": f"Position en perte significative. Analyse fondamentale recommandée : la thèse d'investissement est-elle toujours valide ?",
        })

    if best_performers and best_performers[0]["pnl_pct"] > 40:
        h = best_performers[0]
        insights.append({
            "type": "success",
            "category": "Performance",
            "title": f"{h['symbol']} en hausse de {h['pnl_pct']:.1f}% — prise de profits ?",
            "detail": f"Position très performante qui a mécaniquement augmenté son poids dans le portefeuille ({h['weight']:.1f}%). Envisagez un allégement partiel pour sécuriser les gains.",
        })

    # Small portfolio
    if n < 7:
        insights.append({
            "type": "info",
            "category": "Diversification",
            "title": f"Portefeuille concentré ({n} positions)",
            "detail": f"Un portefeuille de {n} titres offre peu de diversification idiosyncratique. La théorie moderne recommande 15-25 titres décorrélés pour effacer le risque spécifique.",
        })
    else:
        insights.append({
            "type": "success",
            "category": "Diversification",
            "title": f"{n} positions — nombre équivalent effectif : {effective_n}",
            "detail": "Le portefeuille est correctement diversifié en nombre. L'indice HHI suggère une répartition équilibrée du capital.",
        })

    # Dividends
    if div_yield < 0.5:
        insights.append({
            "type": "info",
            "category": "Revenus",
            "title": f"Rendement dividende faible : {div_yield:.2f}%",
            "detail": "Portefeuille orienté croissance avec peu de revenus passifs. Cohérent avec un horizon long terme, mais peu de coussin en cas de marché baissier.",
        })
    else:
        insights.append({
            "type": "success",
            "category": "Revenus",
            "title": f"Rendement dividende : {div_yield:.2f}% (~{annual_div_eur:.0f} €/an)",
            "detail": "Le portefeuille génère un flux de revenus régulier via les dividendes.",
        })

    # Commissions
    if total_commissions > 0:
        cost_drag = round(total_commissions / total_cost * 100, 2) if total_cost else 0
        insights.append({
            "type": "info" if cost_drag < 0.5 else "warning",
            "category": "Coûts",
            "title": f"Commissions totales : {total_commissions:.2f} € ({cost_drag}% du coût)",
            "detail": f"{len(stock_trades)} transactions ({len(buy_trades)} achats, {len(sell_trades)} ventes). " +
                      ("Frais raisonnables." if cost_drag < 0.5 else "Frais élevés — le trading fréquent érode la performance."),
        })

    # Order insights: warnings first, then info, then success
    order = {"warning": 0, "info": 1, "success": 2}
    insights.sort(key=lambda x: order.get(x["type"], 3))

    return jsonify({
        "score":              score,
        "grade":              grade,
        "n_positions":        n,
        "effective_n":        effective_n,
        "hhi":                round(hhi, 0),
        "total_value_eur":    round(total_eur, 2),
        "total_cost_eur":     round(total_cost, 2),
        "total_pnl_eur":      round(total_pnl_eur, 2),
        "total_pnl_pct":      total_pnl_pct,
        "div_yield":          div_yield,
        "annual_div_eur":     round(annual_div_eur, 2),
        "total_commissions":  total_commissions,
        "avg_pe":             avg_pe,
        "avg_evebitda":       avg_evebitda,
        "top1_weight":        round(top1_w, 1),
        "top3_weight":        round(top3_w, 1),
        "top5_weight":        round(top5_w, 1),
        "us_weight":          round(us_weight, 1),
        "usd_weight":         round(usd_weight, 1),
        "holdings":           holdings,
        "sector_breakdown":   sector_breakdown,
        "geo_breakdown":      geo_breakdown,
        "fx_breakdown":       fx_breakdown,
        "best_performers":    best_performers,
        "worst_performers":   worst_performers,
        "insights":           insights,
    })
