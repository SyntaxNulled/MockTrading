# MockTrading

A local investment lab with **$10,000 virtual USD**, indicative market prices, and a private, persistent portfolio. No broker account or real money is involved.

## What’s included

- **Market explorer:** search, line/candlestick charts (1 day to 5 years), quote source/time/session labels, keyboard chart inspection, and accessible OHLC tables.
- **Portfolio performance:** daily UTC observations, portfolio return vs. SPY price return, observed drawdown, best/worst observed days, and raw data tables.
- **Watchlist:** up to 25 instruments, with daily percentage change where the provider supplies a previous close.
- **Market and limit orders:** fractional USD stocks, ETFs and crypto; persistent good-until-cancelled limits; cancellation and pending-status explanations.
- **Execution realism:** configurable flat fees and adverse slippage, closed-market protection, stale-quote rejection, and fee-inclusive cost basis/realized P&L.
- **Learning tools:** per-trade reasoning notes, trade-day counts/streaks, and milestones. Streaks are informational—not a recommendation to trade daily.
- **Synthetic dividends:** eligible holdings receive simulated cash for recorded ex-dividend events.
- **Feed resilience:** alternate Yahoo host, Coinbase-to-Yahoo crypto fallback, stale cached valuations with warnings, and optional independent Twelve Data quotes.
- **Responsive local dashboard:** mobile layout, no chart-library/CDN dependency, and no external account required for default feeds.

## Quick start

Requires Python 3.10+ and internet access for market data.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python server.py
```

Open **http://localhost:8000**. Keep the server running for limit checks, dividend checks and performance observations. Run **one server process**; storage is designed for a single local user, not multiple workers or public hosting.

1. Search for `AAPL`, `SPY`, `BTC`, or another ticker and choose a result.
2. Inspect the chart and quote timestamp. Research-only assets can be viewed but not traded.
3. Choose buy/sell, quantity, market/limit, and optionally record your reasoning.
4. Review the indicative cost and confirm the simulated order.
5. Review pending orders, journal and performance as observations accumulate.

**Reset portfolio** deletes the local portfolio, history, notes, settings, orders and snapshots and starts again at $10,000. Back up `data/portfolio.json` while the server is stopped if you want to keep an experiment.

## Simulation rules and limitations

### Instruments and quotes

Trading supports **USD-denominated equities, ETFs and crypto only**, with no shorting, leverage or margin. Indices, futures, options and non-USD products are **research-only**, where provider data is available. Bonds and other products without supported feeds are not simulated. A futures contract must not be treated as one ordinary share.

Yahoo Finance and Coinbase are free, unofficial/third-party feeds with no availability guarantee. A 10-second UI refresh does **not** guarantee real-time prices. Charts use Yahoo data, including for crypto, so they can differ from Coinbase spot quotes. Watchlist percentage change is omitted when unavailable, not fabricated.

Market fills require an open session and a quote timestamp within **5 minutes**. A delayed free feed can therefore block execution even during trading hours. Failed-fetch cached quotes are explicitly stale and cannot fill. Missing position prices make portfolio totals unavailable rather than valuing an investment at zero.

### Orders and accounting

- Default slippage is **5 basis points (0.05%)** and default flat fee is zero. Slippage increases buy prices and decreases sell prices.
- Buy fees are included in average cost; sell fees reduce proceeds and realized profit.
- Limit orders are checked approximately every **10 seconds** while the server runs. Limits apply to the simulated price **after slippage**, excluding the separate fee.
- No cash/shares are reserved. Insufficient resources leave a limit pending with a reason. Orders compete in submission order. Settings changes affect pending orders too.
- There are no partial fills, exchange routing, bid/ask book, liquidity/volume constraints, expiry, splits, taxes, FX or corporate-action adjustments. This is not a broker-grade backtester.

### Performance and learning

Portfolio snapshots update about once a minute, retaining the latest observation per UTC day. There is **no invented historical portfolio history** and no backfill for days the app was off. SPY availability and complete portfolio valuations are required to record a snapshot.

Portfolio percentage return uses the initial $10,000. SPY is rebased at the first valid observation and is **price return, not dividend-reinvested total return**. After upgrading an existing portfolio, its earlier gains may predate the benchmark, so comparisons are not perfectly aligned. Best/worst days and drawdown use recorded observations only; missing days can mean multi-day changes, and intraday drawdowns are not captured.

Milestones include a first trade, journal note, three holdings, first dividend, and seven observations. Three holdings do **not** necessarily imply sector diversification. No sector classification or investment recommendation is inferred.

### Synthetic dividends

The app checks Yahoo events on startup and about hourly, looking back **one month**. It reconstructs shares held strictly before the reported ex-date from the trade journal, credits only events since portfolio tracking began, and records event IDs to prevent duplicate credits.

Credits occur on the **ex-date**, not the actual payment date. They are explicitly synthetic: no taxes, reinvestment, split adjustments or guaranteed completeness. Events missed beyond the lookback are not recovered. Existing portfolios start dividend tracking at upgrade time. The app must be running to check events.

## Optional independent quote provider

An independent equities fallback requires your own [Twelve Data](https://twelvedata.com/) key. In PowerShell, before starting the server:

```powershell
$env:TWELVE_DATA_API_KEY = "your-key"
python server.py
```

Keep the key outside the repository. Feed coverage, delay and rate limits depend on your provider plan. Unknown currency/type is never assumed tradable: a cold fallback quote is research-only unless a known classification was already cached. Historical charts and search still depend on Yahoo. Without a key, Yahoo alternate hosts are not a truly independent stock feed.

## Privacy and persistence

`data/portfolio.json` stores portfolio state and journal notes locally and is gitignored. Older portfolios retain their existing cash, holdings and trades; new fields receive persisted defaults. Unsupported legacy positions are marked research-only and cannot be traded; their old simplified accounting is retained, not repaired retroactively. Back up an old experiment before resetting if you want a clean supported-instrument comparison. Local screenshots, runtime logs and secrets are ignored. The app binds to `127.0.0.1`; do not expose this unauthenticated development server to the internet.

## Verification

```bash
python -m unittest discover -s tests -v
python -m py_compile server.py
node --check static/app.js  # optional Node.js syntax check
```

The tests use temporary files and mocked providers, not your personal portfolio or live trading feeds. They cover order accounting/safety, pending-order idempotence/cancellation, quote outages/fallback, invalid input, watchlists, snapshot consistency, benchmark anchoring, dividend entitlement/idempotence, and migration/reset.

## API

Interactive request schemas are available at **http://localhost:8000/docs**.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/quote?symbols=AAPL,BTC` | Up to 25 quotes |
| GET | `/api/search?q=apple` | Search instruments |
| GET | `/api/chart?symbol=AAPL&period=1mo` | OHLC history |
| GET | `/api/portfolio` | Valuation and holdings |
| POST | `/api/trade` | `{action, symbol, qty, order_type, limit_price?, note?}` |
| POST | `/api/orders/{id}/cancel` | Cancel a pending order |
| GET | `/api/activity` | Orders, journal, dividends, settings, watchlist |
| GET | `/api/history` | Newest trades first |
| GET | `/api/performance` | Daily observations and learning metrics |
| POST | `/api/watchlist` | `{symbol, remove?}` |
| POST | `/api/settings` | `{fee, slippage_bps}` |
| POST | `/api/reset` | Destructive restart at $10,000 |

**For education only. Not financial advice. Simulated fills and returns are not evidence of achievable real-world investment performance.**
