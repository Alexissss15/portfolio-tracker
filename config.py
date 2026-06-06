import os
from pathlib import Path

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {"csv", "xlsx", "xls"}
MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB

# IB CSV column mappings — English + French Activity Statement
IB_POSITION_COLUMNS = {
    "symbol":        ["Symbol", "symbol", "Symbole"],
    "description":   ["Description", "description"],
    "quantity":      ["Quantity", "quantity", "Pos", "Quantité"],
    "cost_basis":    ["Cost Basis", "CostBasis", "costBasis", "Coût d'acquisition"],
    "market_value":  ["Market Value", "MarketValue", "marketValue", "Valeur"],
    "unrealized_pnl":["Unrealized P&L", "FifoPnlUnrealized", "fifoPnlUnrealized", "P/L non réalisé"],
    "currency":      ["Currency", "currency", "Devise"],
    "asset_class":   ["Asset Class", "AssetClass", "assetClass", "Catégorie d'actifs"],
    "avg_cost":      ["Average Cost", "AverageCost", "avgCost", "Coût"],
    "close_price":   ["Close Price", "ClosePrice", "closePrice", "Cours de clôture"],
}

IB_TRADE_COLUMNS = {
    "symbol":       ["Symbol", "symbol", "Symbole"],
    "date_time":    ["Date/Time", "DateTime", "dateTime", "TradeDate", "Date/Heure"],
    "quantity":     ["Quantity", "quantity", "Quantité"],
    "price":        ["T. Price", "TradePrice", "tradePrice", "Prix trans."],
    "commission":   ["Comm/Fee", "IBCommission", "ibCommission", "Comm/Tarif"],
    "proceeds":     ["Proceeds", "proceeds", "Produit"],
    "realized_pnl": ["Realized P&L", "FifoPnlRealized", "fifoPnlRealized", "P/L réalisé"],
    "currency":     ["Currency", "currency", "Devise"],
    "description":  ["Description", "description"],
}

# Section name aliases FR → canonical
IB_SECTION_ALIASES = {
    "Positions ouvertes": "Open Positions",
    "Transactions":       "Trades",
}
