from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Dict, List
import json
from pathlib import Path

_DATA_ROOT = Path(__file__).parent.parent / "data"


def _portfolio_file(user_id=None) -> Path:
    """Return the portfolio.json path for a given user (or legacy global)."""
    if user_id is not None:
        d = _DATA_ROOT / "users" / str(user_id)
        d.mkdir(parents=True, exist_ok=True)
        return d / "portfolio.json"
    return _DATA_ROOT / "portfolio.json"  # legacy / dev fallback


# Keep for backward-compat (unused in new code but avoids import errors)
DATA_FILE = _DATA_ROOT / "portfolio.json"


# Known accounts
ACCOUNTS = {
    "IB":  {"label": "Interactive Brokers", "type": "CTO", "currency": "USD"},
    "BD":  {"label": "Bourse Direct",        "type": "PEA", "currency": "EUR"},
    "TR":  {"label": "Trade Republic",       "type": "CTO", "currency": "EUR"},
}


@dataclass
class Position:
    symbol: str
    description: str
    quantity: float
    avg_cost: float          # PRU (Prix de Revient Unitaire)
    currency: str = "USD"
    asset_class: str = "STK"
    sector: str = ""
    industry: str = ""
    account: str = "IB"      # broker/account identifier
    # Live data (populated by market_data service)
    current_price: float = 0.0
    market_value: float = 0.0
    unrealized_pnl: float = 0.0
    unrealized_pnl_pct: float = 0.0
    pe_ratio: Optional[float] = None
    ev_ebitda: Optional[float] = None
    profit_margin: Optional[float] = None
    next_earnings: Optional[str] = None
    ir_website: Optional[str] = None
    country: Optional[str] = None
    dividend_rate: Optional[float] = None   # annual dividend per share
    ex_dividend_date: Optional[str] = None  # next ex-div date
    # ETF-specific
    ter: Optional[float] = None             # Total Expense Ratio (%)
    aum: Optional[float] = None             # Assets Under Management (USD)
    ytd_return: Optional[float] = None      # YTD performance (%)
    etf_type: Optional[str] = None          # "Acc" | "Dist" | None
    geo_exposure: Optional[str] = None      # Underlying geographic exposure (overrides country for geo chart)
    geo_weights: Optional[dict] = None      # Look-through geo: {"États-Unis": 72.5, "Japon": 5.8, ...}
    sector_weights: Optional[dict] = None  # Look-through sector: {"Technologie": 32.1, "Finance": 14.9, ...}

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "description": self.description,
            "quantity": self.quantity,
            "avg_cost": self.avg_cost,
            "currency": self.currency,
            "asset_class": self.asset_class,
            "sector": self.sector,
            "industry": self.industry,
            "account": self.account,
            "current_price": self.current_price,
            "market_value": self.market_value,
            "unrealized_pnl": self.unrealized_pnl,
            "unrealized_pnl_pct": self.unrealized_pnl_pct,
            "pe_ratio": self.pe_ratio,
            "ev_ebitda": self.ev_ebitda,
            "profit_margin": self.profit_margin,
            "next_earnings": self.next_earnings,
            "ir_website": self.ir_website,
            "country": self.country,
            "dividend_rate": self.dividend_rate,
            "ex_dividend_date": self.ex_dividend_date,
            "ter": self.ter,
            "aum": self.aum,
            "ytd_return": self.ytd_return,
            "etf_type": self.etf_type,
            "geo_exposure": self.geo_exposure,
            "geo_weights": self.geo_weights,
            "sector_weights": self.sector_weights,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Position":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Trade:
    symbol: str
    date_time: str
    quantity: float
    price: float
    commission: float = 0.0
    proceeds: float = 0.0
    realized_pnl: float = 0.0
    currency: str = "USD"
    description: str = ""
    account: str = "IB"

    def to_dict(self) -> dict:
        return self.__dict__

    @classmethod
    def from_dict(cls, data: dict) -> "Trade":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Portfolio:
    positions: Dict[str, Position] = field(default_factory=dict)
    trades: List[Trade] = field(default_factory=list)
    last_import: str = ""
    base_currency: str = "EUR"
    fx_rates: Dict[str, float] = field(default_factory=dict)  # e.g. {"USD": 0.92, "CAD": 0.68}

    def to_eur(self, amount: float, currency: str) -> float:
        """Convert amount to EUR using stored FX rates."""
        if currency == "EUR":
            return amount
        rate = self.fx_rates.get(currency.upper(), 1.0)
        return amount * rate

    @property
    def total_market_value(self) -> float:
        return sum(self.to_eur(p.market_value, p.currency) for p in self.positions.values())

    @property
    def total_cost_basis(self) -> float:
        return sum(self.to_eur(p.avg_cost * p.quantity, p.currency) for p in self.positions.values())

    @property
    def total_unrealized_pnl(self) -> float:
        return sum(self.to_eur(p.unrealized_pnl, p.currency) for p in self.positions.values())

    @property
    def total_unrealized_pnl_pct(self) -> float:
        cost = self.total_cost_basis
        return (self.total_unrealized_pnl / cost * 100) if cost else 0.0

    def save(self, user_id=None):
        f = _portfolio_file(user_id)
        f.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "last_import": self.last_import,
            "base_currency": self.base_currency,
            "fx_rates": self.fx_rates,
            "positions": {sym: p.to_dict() for sym, p in self.positions.items()},
            "trades": [t.to_dict() for t in self.trades],
        }
        f.write_text(json.dumps(data, indent=2, default=str))

    @classmethod
    def load(cls, user_id=None) -> "Portfolio":
        f = _portfolio_file(user_id)
        if not f.exists():
            return cls()
        data = json.loads(f.read_text())
        portfolio = cls(
            last_import=data.get("last_import", ""),
            base_currency=data.get("base_currency", "EUR"),
            fx_rates=data.get("fx_rates", {}),
        )
        for sym, pos_data in data.get("positions", {}).items():
            portfolio.positions[sym] = Position.from_dict(pos_data)
        portfolio.trades = [Trade.from_dict(t) for t in data.get("trades", [])]
        return portfolio
