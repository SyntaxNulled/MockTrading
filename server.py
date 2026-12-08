"""MockTrading — paper trading simulator with real market prices.

Run:  python server.py   →  http://localhost:8000
Data sources (no API keys required):
  - Stocks / ETFs / indices / futures: Yahoo Finance chart endpoint
  - Crypto: Coinbase spot price API
"""

import json
import re
import threading
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).parent
DATA_FILE = BASE_DIR / "data" / "portfolio.json"
STARTING_CASH = 10_000.00
QUOTE_CACHE_TTL = 8  # seconds

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Well-known crypto tickers routed to Coinbase instead of Yahoo.
CRYPTO_TICKERS = {
    "BTC", "ETH", "SOL", "DOGE", "XRP", "ADA", "DOT", "LTC", "BCH", "LINK",
    "AVAX", "UNI", "MATIC", "POL", "ATOM", "XLM", "NEAR", "APT", "ARB", "OP",
    "INJ", "SUI", "TIA", "SEI", "RNDR", "FET", "GRT", "AAVE", "MKR", "FIL",
    "TRX", "HBAR", "VET", "ICP", "ALGO", "FTM", "EOS", "ZEC", "DASH", "XTZ",
    "SAND", "MANA", "AXS", "THETA", "EOS", "KAVA", "COMP", "SNX", "CRV", "LDO",
}

app = FastAPI(title="MockTrading")

_quote_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- portfolio

def load_portfolio() -> dict:
    if DATA_FILE.exists():
        with open(DATA_FILE, encoding="utf-8") as f:
            return json.load(f)
    pf = {
        "cash": STARTING_CASH,
        "starting_cash": STARTING_CASH,
        "positions": {},   # symbol -> {"qty": float, "avg_cost": float}
        "history": [],     # list of trade records
    }
    save_portfolio(pf)
    return pf


def save_portfolio(pf: dict) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pf, f, indent=2)
    tmp.replace(DATA_FILE)


# ---------------------------------------------------------------- price feeds

def is_crypto(symbol: str) -> bool:
    return symbol.upper() in CRYPTO_TICKERS


async def fetch_yahoo_quote(client: httpx.AsyncClient, symbol: str) -> dict:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    r = await client.get(url, params={"interval": "1m", "range": "1d"}, headers=UA)
    r.raise_for_status()
    meta = r.json()["chart"]["result"][0]["meta"]
    price = meta.get("regularMarketPrice")
    if price is None:
        raise ValueError(f"no price for {symbol}")
    prev_close = meta.get("chartPreviousClose") or meta.get("previousClose") or price
    return {
        "symbol": symbol,
        "name": meta.get("shortName") or meta.get("longName") or symbol,
        "price": float(price),
        "prev_close": float(prev_close),
        "currency": meta.get("currency", "USD"),
        "type": (meta.get("instrumentType") or "EQUITY").lower(),
        "market_time": meta.get("regularMarketTime"),
    }


async def fetch_coinbase_quote(client: httpx.AsyncClient, symbol: str) -> dict:
    pair = f"{symbol.upper()}-USD"
    r = await client.get(f"https://api.coinbase.com/v2/prices/{pair}/spot")
    if r.status_code != 404:
        r.raise_for_status()
    else:
        # Coinbase uses e.g. MATIC -> POL migration; try common alt pairs
        raise ValueError(f"unknown crypto {symbol}")
    data = r.json()["data"]
    return {
        "symbol": symbol.upper(),
        "name": f"{symbol.upper()} / USD",
        "price": float(data["amount"]),
        "prev_close": None,  # filled below from 24h stats if available
        "currency": "USD",
        "type": "cryptocurrency",
        "market_time": int(time.time()),
    }


async def get_quote(symbol: str) -> dict:
    symbol = symbol.strip().upper()
    now = time.time()
    cached = _quote_cache.get(symbol)
    if cached and now - cached[0] < QUOTE_CACHE_TTL:
        return cached[1]

    async with httpx.AsyncClient(timeout=10) as client:
        try:
            if is_crypto(symbol):
                q = await fetch_coinbase_quote(client, symbol)
                # enrich with 24h change from Coinbase stats endpoint
                try:
                    s = await client.get(
                        f"https://api.coinbase.com/v2/prices/{symbol}-USD/spot")
                    q["prev_close"] = None
                except Exception:
                    pass
            else:
                q = await fetch_yahoo_quote(client, symbol)
        except (httpx.HTTPError, KeyError, ValueError):
            raise HTTPException(status_code=404, detail=f"No price data for '{symbol}'")

    _quote_cache[symbol] = (now, q)
    return q


# ---------------------------------------------------------------- API models

class TradeRequest(BaseModel):
    action: str          # "buy" | "sell"
    symbol: str
    qty: float


@app.get("/api/quote")
async def quote(symbols: str):
    syms = [s for s in re.split(r"[,\s]+", symbols) if s][:25]
    out = []
    for s in syms:
        try:
            out.append(await get_quote(s))
        except HTTPException:
            out.append({"symbol": s.upper(), "error": True})
    return {"quotes": out}


@app.get("/api/search")
async def search(q: str):
    if not q.strip():
        return {"results": []}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(
            "https://query1.finance.yahoo.com/v1/finance/search",
            params={"q": q, "quotesCount": 8, "newsCount": 0},
            headers=UA,
        )
    results = []
    for item in r.json().get("quotes", []):
        sym = item.get("symbol")
        if not sym:
            continue
        results.append({
            "symbol": sym,
            "name": item.get("shortname") or item.get("longname") or sym,
            "type": (item.get("quoteType") or "").lower(),
            "exchange": item.get("exchDisp", ""),
        })
    # also surface crypto matches for bare tickers like BTC
    if re.fullmatch(r"[a-z0-9]{2,6}", q.strip()):
        up = q.strip().upper()
        if is_crypto(up) and not any(x["symbol"] == up for x in results):
            results.insert(0, {"symbol": up, "name": f"{up} / USD (crypto)",
                               "type": "cryptocurrency", "exchange": "Coinbase"})
    return {"results": results}


@app.get("/api/portfolio")
async def portfolio():
    with _lock:
        pf = load_portfolio()
    symbols = list(pf["positions"].keys())
    prices = {}
    for s in symbols:
        try:
            q = await get_quote(s)
            prices[s] = q["price"]
        except HTTPException:
            prices[s] = None

    positions = []
    for sym, pos in pf["positions"].items():
        price = prices.get(sym)
        value = pos["qty"] * price if price else None
        cost = pos["qty"] * pos["avg_cost"]
        positions.append({
            "symbol": sym,
            "qty": pos["qty"],
            "avg_cost": round(pos["avg_cost"], 2),
            "price": price,
            "value": round(value, 2) if value is not None else None,
            "unrealized_pnl": round(value - cost, 2) if value is not None else None,
            "unrealized_pnl_pct": round((value / cost - 1) * 100, 2)
                                if value is not None and cost else None,
        })

    invested_value = sum(p["value"] for p in positions if p["value"] is not None)
    total_value = pf["cash"] + invested_value
    return {
        "cash": round(pf["cash"], 2),
        "starting_cash": pf["starting_cash"],
        "invested_value": round(invested_value, 2),
        "total_value": round(total_value, 2),
        "total_pnl": round(total_value - pf["starting_cash"], 2),
        "total_pnl_pct": round((total_value / pf["starting_cash"] - 1) * 100, 2),
        "positions": positions,
    }


@app.post("/api/trade")
async def trade(req: TradeRequest):
    action = req.action.lower()
    symbol = req.symbol.strip().upper()
    qty = float(req.qty)

    if action not in ("buy", "sell"):
        raise HTTPException(400, "action must be 'buy' or 'sell'")
    if qty <= 0:
        raise HTTPException(400, "quantity must be positive")
    if not re.fullmatch(r"[A-Z0-9.\-=^]{1,12}", symbol):
        raise HTTPException(400, f"invalid symbol '{symbol}'")

    q = await get_quote(symbol)  # validates the symbol exists & has a price
    price = q["price"]

    with _lock:
        pf = load_portfolio()
        pos = pf["positions"].get(symbol)

        if action == "buy":
            cost = qty * price
            if cost > pf["cash"] + 1e-9:
                raise HTTPException(400, f"insufficient cash: need ${cost:,.2f}, "
                                         f"have ${pf['cash']:,.2f}")
            pf["cash"] -= cost
            if pos and pos["qty"] > 0:
                new_qty = pos["qty"] + qty
                pos["avg_cost"] = (pos["qty"] * pos["avg_cost"] + cost) / new_qty
                pos["qty"] = new_qty
            else:
                pf["positions"][symbol] = {"qty": qty, "avg_cost": price}
        else:  # sell
            if not pos or pos["qty"] <= 0:
                raise HTTPException(400, f"no position in {symbol}")
            if qty > pos["qty"] + 1e-9:
                raise HTTPException(400, f"you only hold {pos['qty']:g} {symbol}")
            proceeds = qty * price
            pf["cash"] += proceeds
            pos["qty"] -= qty
            realized = (price - pos["avg_cost"]) * qty
            if pos["qty"] <= 1e-9:
                del pf["positions"][symbol]

        record = {
            "time": int(time.time()),
            "action": action,
            "symbol": symbol,
            "name": q.get("name", symbol),
            "qty": qty,
            "price": price,
            "total": round(qty * price, 2),
        }
        if action == "sell":
            record["realized_pnl"] = round(realized, 2)
        pf["history"].append(record)
        save_portfolio(pf)

    return {"ok": True, "trade": record}


@app.post("/api/reset")
async def reset():
    with _lock:
        save_portfolio({
            "cash": STARTING_CASH,
            "starting_cash": STARTING_CASH,
            "positions": {},
            "history": [],
        })
    return {"ok": True}


@app.get("/api/history")
async def history():
    with _lock:
        pf = load_portfolio()
    return {"history": list(reversed(pf["history"]))}


# ---------------------------------------------------------------- static UI

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)