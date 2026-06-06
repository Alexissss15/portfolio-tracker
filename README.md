# Portfolio Tracker

> ⚠️ **Work in progress** — functional but actively developed. Feedback and suggestions welcome, open an [issue](https://github.com/Alexissss15/portfolio-tracker/issues) or reach out directly.

A self-hosted portfolio tracker supporting **Interactive Brokers**, **Bourse Direct**, and **Trade Republic**. Built with Flask + Plotly.js. Runs entirely on your machine — your data never leaves your computer.

![Dashboard preview](https://raw.githubusercontent.com/placeholder/preview.png)

## Features

- **Multi-broker** — IB (CTO/USD), Bourse Direct (PEA/EUR), Trade Republic (CTO/EUR)
- **Auto-import** — drag & drop CSV/Excel exports from your broker
- **Live prices** — real-time enrichment via yfinance
- **Portfolio evolution** — historical chart with 1M / 6M / 1Y / 2Y / 5Y periods
- **Sector & geography** — automatic breakdown with ETF look-through
- **Realized P&L** — closed positions tracking
- **Earnings calendar** — next earnings dates per position
- **Dividend tracker** — upcoming dividends from yfinance

## Supported brokers & export formats

| Broker | Format | How to export |
|---|---|---|
| Interactive Brokers | CSV (Flex Query / Activity Statement) | Reports → Activity → Export |
| Bourse Direct | Excel `.xls` | Mon Compte → Portefeuille → Exporter |
| Trade Republic | CSV (transaction history) | Profile → Documents → Export |

## Quick start

**Requirements:** Python 3.9+

```bash
# 1. Clone
git clone https://github.com/your-username/portfolio-tracker.git
cd portfolio-tracker

# 2. Create virtual environment
python3 -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run
flask run

# 5. Open
open http://127.0.0.1:5000
```

Then go to **Import** and upload your broker CSV/Excel file.

## Project structure

```
portfolio-tracker/
├── app.py                  # Flask entry point
├── config.py               # Column mappings per broker
├── models/
│   └── portfolio.py        # Position, Trade, Portfolio dataclasses
├── routes/
│   ├── dashboard.py        # Main dashboard + API
│   ├── upload.py           # CSV import API
│   ├── positions.py        # Position detail
│   ├── analysis.py         # Portfolio analysis
│   └── dividends.py        # Dividend tracker
├── services/
│   ├── market_data.py      # yfinance enrichment + history
│   ├── csv_importer.py     # Interactive Brokers parser
│   ├── csv_importer_bd.py  # Bourse Direct parser
│   ├── csv_importer_tr.py  # Trade Republic parser
│   ├── etf_enricher.py     # ETF metadata (TER, AUM, look-through)
│   └── geo_helpers.py      # Geography / sector normalization
├── templates/              # Jinja2 HTML templates
├── static/
│   ├── css/style.css       # Design system (Linear/Vercel dark)
│   └── img/brokers/        # Broker logos
└── data/                   # Local data (gitignored — stays on your machine)
    └── portfolio.json      # Your portfolio (auto-created on first import)
```

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.9 · Flask 3.1 |
| Data | pandas · yfinance |
| Frontend | Vanilla JS · Plotly.js |
| Styling | Custom CSS (Linear/Vercel design system) |
| Fonts | Geist · JetBrains Mono |
| Storage | Local JSON (no database) |

## Data & privacy

All data is stored **locally** in `data/portfolio.json`. No server, no cloud, no analytics. The only external requests are to Yahoo Finance (yfinance) to fetch live prices and historical data.

## Roadmap

- [ ] Multi-currency support (CAD, GBP)
- [ ] PDF portfolio report export
- [ ] Tax report (plus-values)
- [ ] DEGIRO / Saxo Bank support
- [ ] Docker image

## Contributing

This is a personal project shared openly — all feedback is welcome.

- **Bug ?** → open an [issue](https://github.com/Alexissss15/portfolio-tracker/issues)
- **Feature idea ?** → open an issue or start a discussion
- **Pull request ?** → go for it, describe what you changed and why
- **Different broker ?** → if you can share an anonymized CSV export, I can add support for it

## License

MIT
