"""
Geo classification helpers shared across routes.

Philosophy:
- Only show regions with real geographic meaning
- Commodity ETFs are excluded (no geographic relevance)
- Countries grouped into 4 clean regions
- MSCI World fallback for ETFs without look-through data
"""
from __future__ import annotations
from typing import Optional

# ── Country → Region mapping ────────────────────────────────────────────────
# Both French (from Morningstar) and English (from yfinance) names

COUNTRY_TO_REGION: dict[str, str] = {
    # Amérique du Nord
    "États-Unis": "Amérique du Nord",
    "United States": "Amérique du Nord",
    "Canada": "Amérique du Nord",

    # Europe
    "Royaume-Uni": "Europe",
    "United Kingdom": "Europe",
    "Allemagne": "Europe",
    "Germany": "Europe",
    "France": "Europe",
    "Suisse": "Europe",
    "Switzerland": "Europe",
    "Pays-Bas": "Europe",
    "Netherlands": "Europe",
    "Suède": "Europe",
    "Sweden": "Europe",
    "Danemark": "Europe",
    "Denmark": "Europe",
    "Espagne": "Europe",
    "Spain": "Europe",
    "Italie": "Europe",
    "Italy": "Europe",
    "Finlande": "Europe",
    "Finland": "Europe",
    "Belgique": "Europe",
    "Belgium": "Europe",
    "Autriche": "Europe",
    "Austria": "Europe",
    "Portugal": "Europe",
    "Irlande": "Europe",
    "Ireland": "Europe",
    "Luxembourg": "Europe",
    "Norvège": "Europe",
    "Norway": "Europe",
    "Lichtenstein": "Europe",
    "Chypre": "Europe",
    "Cyprus": "Europe",
    "Islande": "Europe",
    "Iceland": "Europe",
    "Malta": "Europe",
    "Malte": "Europe",

    # Asie-Pacifique (marchés développés)
    "Japon": "Asie-Pacifique",
    "Japan": "Asie-Pacifique",
    "Australie": "Asie-Pacifique",
    "Australia": "Asie-Pacifique",
    "Nouvelle-Zélande": "Asie-Pacifique",
    "New Zealand": "Asie-Pacifique",
    "Singapour": "Asie-Pacifique",
    "Singapore": "Asie-Pacifique",
    "Hong Kong": "Asie-Pacifique",
    "Corée du Sud": "Asie-Pacifique",
    "South Korea": "Asie-Pacifique",
    "Korea": "Asie-Pacifique",

    # Marchés émergents
    "Chine": "Marchés émergents",
    "China": "Marchés émergents",
    "Inde": "Marchés émergents",
    "India": "Marchés émergents",
    "Taïwan": "Marchés émergents",
    "Taiwan": "Marchés émergents",
    "Brésil": "Marchés émergents",
    "Brazil": "Marchés émergents",
    "Mexique": "Marchés émergents",
    "Mexico": "Marchés émergents",
    "Thaïlande": "Marchés émergents",
    "Thailand": "Marchés émergents",
    "Malaisie": "Marchés émergents",
    "Malaysia": "Marchés émergents",
    "Indonésie": "Marchés émergents",
    "Indonesia": "Marchés émergents",
    "Arabie Saoudite": "Marchés émergents",
    "Saudi Arabia": "Marchés émergents",
    "Afrique du Sud": "Marchés émergents",
    "South Africa": "Marchés émergents",
    "Émirats arabes unis": "Marchés émergents",
    "United Arab Emirates": "Marchés émergents",
    "Turquie": "Marchés émergents",
    "Turkey": "Marchés émergents",
    "Pologne": "Marchés émergents",
    "Poland": "Marchés émergents",
    "Qatar": "Marchés émergents",
    "Koweït": "Marchés émergents",
    "Kuwait": "Marchés émergents",
    "Philippines": "Marchés émergents",
    "Grèce": "Marchés émergents",
    "Greece": "Marchés émergents",
    "Israël": "Marchés émergents",
    "Israel": "Marchés émergents",
    "Chili": "Marchés émergents",
    "Chile": "Marchés émergents",
    "Colombie": "Marchés émergents",
    "Colombia": "Marchés émergents",
    "Pérou": "Marchés émergents",
    "Peru": "Marchés émergents",
    "Égypte": "Marchés émergents",
    "Egypt": "Marchés émergents",
    "Pakistan": "Marchés émergents",
    "Vietnam": "Marchés émergents",
    "Hongrie": "Marchés émergents",
    "Hungary": "Marchés émergents",
    "République tchèque": "Marchés émergents",
    "Czech Republic": "Marchés émergents",
    "Maroc": "Marchés émergents",
    "Morocco": "Marchés émergents",
    "Nigeria": "Marchés émergents",
    "Argentine": "Marchés émergents",
    "Argentina": "Marchés émergents",
    "Roumanie": "Marchés émergents",
    "Romania": "Marchés émergents",
}

# ── MSCI World fallback weights ─────────────────────────────────────────────
# Used when an ETF is classified as "world" but has no look-through data yet.
# Approximate MSCI World breakdown (ACWI weights as of 2024).
MSCI_WORLD_FALLBACK: dict[str, float] = {
    "Amérique du Nord": 73.5,
    "Europe":           16.5,
    "Asie-Pacifique":    6.5,
    "Marchés émergents": 3.5,
}

# Keywords that indicate a world/global ETF (no single region)
_WORLD_HINTS = ("world", "monde", "global", "acwi", "all country")

# Commodity geo_exposure labels to exclude
COMMODITY_GEO_LABELS = {"Matières premières", "Or", "Argent", "Cuivre", "Platine",
                        "Palladium", "Pétrole", "Gaz naturel", "Métaux", "Énergie",
                        "Agriculture"}


def is_commodity_position(p) -> bool:
    """Return True if this position has no geographic meaning (commodity ETF, etc.)."""
    if p.geo_exposure and p.geo_exposure in COMMODITY_GEO_LABELS:
        return True
    # Check sector_weights: if all sectors are commodity names
    if p.sector_weights and all(
        k in {"Or", "Argent", "Cuivre", "Platine", "Palladium", "Pétrole",
              "Gaz naturel", "Métaux", "Énergie", "Agriculture", "Matières premières"}
        for k in p.sector_weights
    ):
        return True
    return False


# ── Sector normalisation ────────────────────────────────────────────────────
# Maps both yfinance (English) and Morningstar (French abbrev) to canonical French labels.

# Case-insensitive lookup (key = lowercase English/yfinance name)
_SECTOR_NORMALIZE_LC: dict[str, str] = {
    "technology":             "Technologie",
    "financial services":     "Services financiers",
    "financials":             "Services financiers",
    "healthcare":             "Santé",
    "health care":            "Santé",
    "consumer cyclical":      "Conso. cyclique",
    "consumer discretionary": "Conso. cyclique",
    "consumer defensive":     "Conso. défensive",
    "consumer staples":       "Conso. défensive",
    "industrials":            "Industrie",
    "communication services": "Communication",
    "energy":                 "Énergie",
    "basic materials":        "Matériaux",
    "materials":              "Matériaux",
    "real estate":            "Immobilier",
    "utilities":              "Services aux collectivités",
}


def normalize_sector(sector: str) -> str:
    """Normalise an English or abbreviated sector name to canonical French."""
    return _SECTOR_NORMALIZE_LC.get(sector.lower(), sector)


def geo_weights_to_regions(geo_weights: dict) -> dict[str, float]:
    """
    Convert country-level geo_weights dict to region-level dict.
    Countries not in the mapping are grouped as 'Autres' (or dropped if < 0.5%).
    """
    regions: dict[str, float] = {}
    unmapped_total = 0.0
    total_pct = sum(geo_weights.values()) or 1.0

    for country, pct in geo_weights.items():
        pct_norm = pct / total_pct * 100  # normalise to 100
        region = COUNTRY_TO_REGION.get(country)
        if region:
            regions[region] = regions.get(region, 0.0) + pct_norm
        else:
            unmapped_total += pct_norm

    # Only add "Autres" if significant (> 1%)
    if unmapped_total > 1.0:
        regions["Autres"] = unmapped_total

    return regions


def resolve_geo_region(p, fallback_on_world: bool = True) -> Optional[dict[str, float]]:
    """
    Returns a dict of {region: weight_pct} for a position, or None if excluded.

    Rules:
    1. Commodity ETF → None (excluded from geo chart)
    2. Has geo_weights (Morningstar look-through) → aggregate to regions
    3. Has geo_exposure = known region label → single-region 100%
    4. Has geo_exposure = "Monde" + fallback_on_world → use MSCI World approximation
    5. Has p.country → map to region
    6. Currency heuristic as last resort (USD→Amérique du Nord, EUR→Europe, CAD→Amérique du Nord)
    7. Unknown → None (excluded)
    """
    # Rule 1: commodity
    if is_commodity_position(p):
        return None

    # Rule 2: look-through data from Morningstar
    if p.geo_weights:
        regions = geo_weights_to_regions(p.geo_weights)
        return regions if regions else None

    # Rule 3 + 4: geo_exposure label
    if p.geo_exposure:
        label = p.geo_exposure.strip()
        # Direct region match (new canonical names)
        if label in ("Amérique du Nord", "Europe", "Asie-Pacifique", "Marchés émergents"):
            return {label: 100.0}
        # Legacy short labels (stored in older portfolio.json entries)
        _LEGACY = {
            "États-Unis": "Amérique du Nord",
            "Asie":        "Asie-Pacifique",
            "Emergents":   "Marchés émergents",
            "Émergents":   "Marchés émergents",
        }
        if label in _LEGACY:
            return {_LEGACY[label]: 100.0}
        # Country label → map to region
        region = COUNTRY_TO_REGION.get(label)
        if region:
            return {region: 100.0}
        # World ETF → MSCI World approximation
        if fallback_on_world and any(h in label.lower() for h in _WORLD_HINTS):
            return dict(MSCI_WORLD_FALLBACK)
        # Unknown geo_exposure that's not a commodity → skip
        return None

    # Rule 5: yfinance country field
    if p.country:
        region = COUNTRY_TO_REGION.get(p.country)
        if region:
            return {region: 100.0}

    # Rule 6: currency heuristic (weak signal, use for stocks only)
    if p.asset_class not in ("ETF", "BOND", "FUND"):
        if p.currency == "USD":
            return {"Amérique du Nord": 100.0}
        if p.currency in ("EUR", "GBP", "CHF", "SEK", "DKK", "NOK"):
            return {"Europe": 100.0}
        if p.currency == "CAD":
            return {"Amérique du Nord": 100.0}
        if p.currency in ("JPY", "AUD", "SGD", "HKD", "NZD"):
            return {"Asie-Pacifique": 100.0}

    # Rule 7: unknown — exclude
    return None
