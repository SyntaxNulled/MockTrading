# 📈 MockTrading

A local paper-trading simulator: practice investing with **$10,000 of fake money** and **real market prices**. Trade stocks, ETFs, indices, futures, and crypto — no real money, no API keys, no broker account.

## Features

- 💵 $10,000 starting virtual cash
- 📊 Real-time-ish prices (refresh every 10 seconds)
  - Stocks / ETFs / indices / futures via **Yahoo Finance**
  - Crypto via **Coinbase** spot prices
- 🔍 Symbol search with autocomplete
- 🧾 Positions table with live P&L (unrealized + realized)
- 🕘 Full trade history
- ✂️ Fractional shares supported
- 💾 Portfolio persisted to a local JSON file — survives restarts

## Quick start

```bash
pip install -r requirements.txt
python server.py
```

Then open **http://localhost:8000** in your browser.

## How to use

1. Type a symbol in the search box (e.g. `AAPL`, `VOO`, `BTC`) and pick it from the results.
2. Enter a quantity (fractions like `0.5` are fine).
3. Click **Buy** or **Sell**.
4. Watch your portfolio value and P&L update live.

Hit **↺ Reset** to start over with $10,000.

## Project structure

```
server.py          FastAPI backend: price feeds + portfolio engine
static/index.html  Dashboard UI
static/style.css   Dark theme styling
static/app.js      Frontend logic (search, trading, live refresh)
data/portfolio.json  Your portfolio state (auto-created, gitignored)
```

## API endpoints

| Method | Path            | Description                          |
|--------|-----------------|--------------------------------------|
| GET    | `/api/quote`    | `?symbols=AAPL,BTC` — current prices |
| GET    | `/api/search`   | `?q=apple` — symbol search           |
| GET    | `/api/portfolio`| Cash, positions, P&L                 |
| POST   | `/api/trade`    | `{action, symbol, qty}` buy/sell     |
| GET    | `/api/history`  | Trade history                        |
| POST   | `/api/reset`    | Reset to $10,000                     |

## Disclaimer

This is a learning tool with simulated trades. Prices may be delayed and are provided by third-party free APIs. **Not financial advice.**