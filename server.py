"""Local USD paper trading. Free quotes are indicative, not execution feeds."""
import asyncio
import json
import math
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).parent
DATA_FILE = BASE_DIR / 'data' / 'portfolio.json'
STARTING_CASH = 10000.0
_lock = threading.RLock()
_cache = {}
UA = {'User-Agent': 'Mozilla/5.0'}
CRYPTO_TICKERS = set('BTC ETH SOL DOGE XRP ADA DOT LTC BCH LINK AVAX UNI ATOM XLM NEAR APT ARB OP SUI AAVE FIL TRX HBAR ALGO COMP'.split())


def fresh():
    return dict(cash=STARTING_CASH, starting_cash=STARTING_CASH, positions={}, history=[],
                orders=[], watchlist=['SPY', 'AAPL', 'BTC'], snapshots=[], dividends=[],
                settings={'fee': 0.0, 'slippage_bps': 5.0}, created=int(time.time()))


def save_portfolio(pf):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(pf, indent=2, allow_nan=False), encoding='utf-8')
    tmp.replace(DATA_FILE)


def load_portfolio():
    if not DATA_FILE.exists():
        pf = fresh()
        save_portfolio(pf)
        return pf
    pf = json.loads(DATA_FILE.read_text(encoding='utf-8'))
    migrated = False
    for key, value in fresh().items():
        if key not in pf:
            pf[key] = value
            migrated = True
    if migrated:
        save_portfolio(pf)
    return pf


def symbol_key(symbol):
    symbol = symbol.strip().upper()
    if not re.fullmatch(r'[A-Z0-9.^=\-]{1,24}', symbol):
        raise HTTPException(400, 'Invalid symbol')
    return symbol


async def yahoo(symbol, period='1mo', interval='1d'):
    error = None
    async with httpx.AsyncClient(timeout=12) as client:
        for host in ('query1.finance.yahoo.com', 'query2.finance.yahoo.com'):
            try:
                r = await client.get(f'https://{host}/v8/finance/chart/{symbol}',
                                     params={'range': period, 'interval': interval, 'events': 'div'}, headers=UA)
                r.raise_for_status()
                result = r.json()['chart']['result'][0]
                if not result:
                    raise ValueError('Empty result')
                return result
            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                error = exc
    raise HTTPException(503, f'Market data unavailable for {symbol}; try later') from error


async def get_quote(symbol):
    symbol = symbol_key(symbol)
    cached = _cache.get(symbol)
    if cached and time.time() - cached['fetched_at'] < 8:
        return cached
    try:
        if symbol in CRYPTO_TICKERS:
            async with httpx.AsyncClient(timeout=12) as client:
                r = await client.get(f'https://api.coinbase.com/v2/prices/{symbol}-USD/spot')
                r.raise_for_status()
                price = float(r.json()['data']['amount'])
            q = dict(symbol=symbol, name=symbol + ' / USD', price=price, currency='USD',
                     type='cryptocurrency', market_time=int(time.time()), market_open=True,
                     source='Coinbase spot', prev_close=None)
        else:
            data = await yahoo(symbol, '1d', '1m')
            m = data['meta']
            session = m.get('currentTradingPeriod', {}).get('regular', {})
            now = time.time()
            q = dict(symbol=symbol, name=m.get('shortName', symbol), price=float(m['regularMarketPrice']),
                     currency=m.get('currency', 'USD'), type=m.get('instrumentType', '').lower(),
                     market_time=m.get('regularMarketTime', 0),
                     market_open=session.get('start', 0) <= now < session.get('end', 0),
                     source='Yahoo Finance (may be delayed)', prev_close=m.get('chartPreviousClose'))
        if not math.isfinite(q['price']) or q['price'] <= 0:
            raise ValueError('Invalid price')
        q.update(fetched_at=time.time(), stale=False)
        _cache[symbol] = q
        return q
    except (HTTPException, httpx.HTTPError, KeyError, ValueError, TypeError):
        # Optional independent provider. Never infer tradability from an unknown type.
        key = os.environ.get('TWELVE_DATA_API_KEY')
        if key and symbol not in CRYPTO_TICKERS:
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    response = await client.get('https://api.twelvedata.com/quote',
                                                params={'symbol': symbol, 'apikey': key})
                    response.raise_for_status()
                    data = response.json()
                price = float(data['close'])
                if not math.isfinite(price) or price <= 0:
                    raise ValueError('Invalid fallback price')
                q = dict(symbol=symbol, name=data.get('name', symbol), price=price,
                         currency=data.get('currency', 'UNKNOWN'), type=(cached or {}).get('type', 'research'),
                         market_time=int(data['timestamp']), market_open=data.get('is_market_open') is True,
                         source='Twelve Data fallback (plan-dependent delay)',
                         prev_close=float(data.get('previous_close') or price), fetched_at=time.time(), stale=False)
                _cache[symbol] = q
                return q
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                pass
        if cached:
            return {**cached, 'stale': True}
        # Crypto fallback uses Yahoo's USD pair, not a fabricated quote.
        if symbol in CRYPTO_TICKERS:
            q = await get_quote(symbol + '-USD')
            return {**q, 'symbol': symbol}
        raise HTTPException(503, f'No available quote for {symbol}')


def executable(q):
    if q['currency'] != 'USD' or q['type'] not in ('equity', 'etf', 'cryptocurrency'):
        raise HTTPException(400, 'Research-only instrument: trading supports USD stocks, ETFs and crypto. Derivatives require contract/margin models.')
    if q.get('stale') or time.time() - q['market_time'] > 300:
        raise HTTPException(409, 'Quote is stale or delayed beyond 5 minutes; no simulated fill')
    if not q['market_open']:
        raise HTTPException(409, 'Market is closed; use a limit order for the next open session')


class TradeRequest(BaseModel):
    action: str
    symbol: str
    qty: float = Field(gt=0, allow_inf_nan=False)
    order_type: str = 'market'
    limit_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    note: str = Field(default='', max_length=2000)


def fill(pf, order, q):
    executable(q)
    side, qty, symbol = order['action'], order['qty'], order['symbol']
    slip = pf['settings']['slippage_bps'] / 10000
    price = q['price'] * (1 + slip if side == 'buy' else 1 - slip)
    limit = order.get('limit_price')
    if limit is not None and ((side == 'buy' and price > limit) or (side == 'sell' and price < limit)):
        raise HTTPException(409, 'Limit not reached after simulated slippage')
    fee = pf['settings']['fee']
    pos = pf['positions'].get(symbol)
    if side == 'buy':
        total = qty * price + fee
        if total > pf['cash']:
            raise HTTPException(400, 'Insufficient cash (including fee/slippage)')
        old_qty = pos['qty'] if pos else 0
        old_cost = old_qty * pos['avg_cost'] if pos else 0
        pf['positions'][symbol] = dict(qty=old_qty + qty, avg_cost=(old_cost + total) / (old_qty + qty))
        pf['cash'] -= total
        realized = None
    else:
        if not pos or qty > pos['qty']:
            raise HTTPException(400, 'Insufficient shares; short selling is not supported')
        if qty * price < fee:
            raise HTTPException(400, 'Sale proceeds do not cover the fee')
        realized = qty * (price - pos['avg_cost']) - fee
        pf['cash'] += qty * price - fee
        pos['qty'] -= qty
        if pos['qty'] <= 1e-12:
            del pf['positions'][symbol]
    record = dict(time=int(time.time()), action=side, symbol=symbol, qty=qty, price=price,
                  total=qty * price, fee=fee, note=order.get('note', ''), realized_pnl=realized,
                  source=q['source'], order_id=order['id'])
    pf['history'].append(record)
    order.update(status='filled', filled_at=record['time'], message='Filled')
    return record


async def process_orders():
    with _lock:
        pending = [dict(o) for o in load_portfolio()['orders'] if o['status'] == 'pending']
    for item in pending:
        try:
            q = await get_quote(item['symbol'])
            with _lock:
                pf = load_portfolio()
                order = next(o for o in pf['orders'] if o['id'] == item['id'])
                if order['status'] != 'pending':
                    continue
                try:
                    fill(pf, order, q)
                except HTTPException as exc:
                    order['message'] = exc.detail
                save_portfolio(pf)
        except HTTPException:
            pass


def entitlement(pf, symbol, ex_time):
    # Trades strictly before ex-date determine synthetic entitlement.
    return max(0, sum(t['qty'] * (1 if t['action'] == 'buy' else -1)
                      for t in pf['history'] if t['symbol'] == symbol and t['time'] < ex_time))


async def process_dividends():
    with _lock:
        symbols = {t['symbol'] for t in load_portfolio()['history']}
    for symbol in symbols - CRYPTO_TICKERS:
        try:
            data = await yahoo(symbol, '1mo')
            if data['meta'].get('currency') != 'USD' or data['meta'].get('instrumentType') not in ('EQUITY', 'ETF'):
                continue
            with _lock:
                pf = load_portfolio()
                seen = {d['id'] for d in pf['dividends']}
                for event in data.get('events', {}).get('dividends', {}).values():
                    ex = event['date']
                    key = f'{symbol}:{ex}'
                    qty = entitlement(pf, symbol, ex)
                    if key not in seen and pf['created'] <= ex <= time.time() and qty > 0:
                        amount = qty * event['amount']
                        pf['cash'] += amount
                        pf['dividends'].append(dict(id=key, symbol=symbol, time=ex, amount=amount, qty=qty))
                        seen.add(key)
                save_portfolio(pf)
        except (HTTPException, KeyError, TypeError):
            continue


async def portfolio_data():
    with _lock:
        pf = load_portfolio()
    positions = []
    missing = []
    for symbol, pos in pf['positions'].items():
        try:
            q = await get_quote(symbol)
            price = q['price']
            stale = q['stale']
            tradable = q['currency'] == 'USD' and q['type'] in ('equity', 'etf', 'cryptocurrency')
        except HTTPException:
            price, stale, tradable = None, True, False
            missing.append(symbol)
        cost = pos['qty'] * pos['avg_cost']
        value = pos['qty'] * price if price is not None else None
        positions.append(dict(symbol=symbol, **pos, price=price, value=value, stale=stale, tradable=tradable,
                              unrealized_pnl=value-cost if value is not None else None))
    complete = not missing and not any(p['stale'] for p in positions)
    invested = sum(p['value'] for p in positions if p['value'] is not None)
    total = pf['cash'] + invested if not missing else None
    return dict(cash=pf['cash'], starting_cash=pf['starting_cash'], positions=positions,
                invested_value=invested if not missing else None, total_value=total,
                total_pnl=total-pf['starting_cash'] if total is not None else None,
                complete=complete, missing=missing)


async def snapshot():
    with _lock:
        before = load_portfolio()
        state = (before['cash'], before['positions'], len(before['history']), before['created'])
    data = await portfolio_data()
    if not data['complete']:
        return
    try:
        spy = await get_quote('SPY')
        if spy['stale']:
            return
    except HTTPException:
        return
    day = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    with _lock:
        pf = load_portfolio()
        if state != (pf['cash'], pf['positions'], len(pf['history']), pf['created']):
            return  # A trade/reset/dividend changed holdings during network requests.
        points = pf['snapshots']
        pf.setdefault('benchmark_start', spy['price'])
        point = dict(day=day, time=int(time.time()), value=data['total_value'], spy=spy['price'])
        if points and points[-1]['day'] == day:
            points[-1] = point
        else:
            points.append(point)
        save_portfolio(pf)


async def worker():
    count = 0
    while True:
        try:
            await process_orders()
            if count % 6 == 0:
                await snapshot()
            if count % 360 == 0:
                await process_dividends()
        except Exception:
            import logging
            logging.exception('Background update failed')
        count += 1
        await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(worker())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title='MockTrading', lifespan=lifespan)


@app.get('/api/quote')
async def quotes(symbols: str):
    async def one(s):
        try:
            return await get_quote(s)
        except HTTPException as exc:
            return dict(symbol=s, error=exc.detail)
    return {'quotes': await asyncio.gather(*(one(s) for s in symbols.split(',')[:25] if s))}


@app.get('/api/search')
async def search(q: str):
    if not q.strip():
        return {'results': []}
    results = []
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get('https://query1.finance.yahoo.com/v1/finance/search',
                                 params={'q': q[:100], 'quotesCount': 8, 'newsCount': 0}, headers=UA)
            r.raise_for_status()
            results = [dict(symbol=x['symbol'], name=x.get('shortname', x['symbol']), type=x.get('quoteType', ''))
                       for x in r.json().get('quotes', []) if x.get('symbol')]
    except (httpx.HTTPError, ValueError):
        pass
    key = q.strip().upper()
    if key in CRYPTO_TICKERS:
        results.insert(0, dict(symbol=key, name=key + ' / USD', type='crypto'))
    if not results and re.fullmatch(r'[A-Z0-9.^=\-]{1,24}', key):
        results.append(dict(symbol=key, name='Try exact ticker (search unavailable)', type=''))
    return {'results': results}


@app.get('/api/chart')
async def chart(symbol: str, period: str = '1mo'):
    if period not in ('1d', '1mo', '3mo', '1y', '5y'):
        raise HTTPException(400, 'Unsupported range')
    symbol = symbol_key(symbol)
    data = await yahoo(symbol + '-USD' if symbol in CRYPTO_TICKERS else symbol,
                       period, '5m' if period == '1d' else '1d')
    indicators = data.get('indicators', {}).get('quote', [{}])[0]
    points = []
    for i, ts in enumerate(data.get('timestamp', [])):
        row = {k: indicators.get(k, [])[i] if i < len(indicators.get(k, [])) else None
               for k in ('open', 'high', 'low', 'close')}
        if all(v is not None and math.isfinite(v) for v in row.values()):
            points.append(dict(time=ts, **row))
    return dict(points=points, currency=data['meta'].get('currency', 'USD'))


@app.get('/api/portfolio')
async def portfolio():
    return await portfolio_data()


@app.post('/api/trade')
async def trade(req: TradeRequest):
    if req.action not in ('buy', 'sell') or req.order_type not in ('market', 'limit'):
        raise HTTPException(400, 'Invalid order action/type')
    if req.order_type == 'limit' and req.limit_price is None:
        raise HTTPException(400, 'Limit price required')
    symbol = symbol_key(req.symbol)
    q = await get_quote(symbol)
    if q['currency'] != 'USD' or q['type'] not in ('equity', 'etf', 'cryptocurrency'):
        raise HTTPException(400, 'Only USD stocks, ETFs and crypto are tradable; this instrument is research-only')
    order = dict(req.model_dump(), symbol=symbol, id=uuid.uuid4().hex, status='pending',
                 time=int(time.time()), message='Waiting for eligible quote')
    with _lock:
        pf = load_portfolio()
        if req.order_type == 'market':
            order['limit_price'] = None
            record = fill(pf, order, q)
        else:
            record = None
        pf['orders'].append(order)
        save_portfolio(pf)
    return dict(ok=True, order=order, trade=record)


@app.get('/api/activity')
async def activity():
    with _lock:
        pf = load_portfolio()
    return {k: pf[k] for k in ('history', 'orders', 'dividends', 'settings', 'watchlist')}


@app.get('/api/history')
async def history():
    with _lock:
        return {'history': list(reversed(load_portfolio()['history']))}


@app.post('/api/orders/{order_id}/cancel')
async def cancel(order_id: str):
    with _lock:
        pf = load_portfolio()
        order = next((o for o in pf['orders'] if o['id'] == order_id), None)
        if not order or order['status'] != 'pending':
            raise HTTPException(409, 'Order is not pending')
        order['status'] = 'cancelled'
        save_portfolio(pf)
    return {'ok': True}


class WatchRequest(BaseModel):
    symbol: str
    remove: bool = False


@app.post('/api/watchlist')
async def watch(req: WatchRequest):
    symbol = symbol_key(req.symbol)
    with _lock:
        pf = load_portfolio()
        if req.remove:
            pf['watchlist'] = [s for s in pf['watchlist'] if s != symbol]
        elif symbol not in pf['watchlist']:
            if len(pf['watchlist']) >= 25:
                raise HTTPException(400, 'Watchlist limit is 25')
            pf['watchlist'].append(symbol)
        save_portfolio(pf)
    return {'ok': True}


class Settings(BaseModel):
    fee: float = Field(ge=0, le=100, allow_inf_nan=False)
    slippage_bps: float = Field(ge=0, le=500, allow_inf_nan=False)


@app.post('/api/settings')
async def settings(req: Settings):
    with _lock:
        pf = load_portfolio()
        pf['settings'] = req.model_dump()
        save_portfolio(pf)
    return {'ok': True}


@app.get('/api/performance')
async def performance():
    with _lock:
        pf = load_portfolio()
    points = pf['snapshots']
    peak = pf['starting_cash']
    drawdown = 0
    changes = []
    previous = pf['starting_cash']
    chart_points = []
    for point in points:
        peak = max(peak, point['value'])
        drawdown = min(drawdown, (point['value']/peak-1)*100)
        changes.append((point['value']/previous-1)*100)
        previous = point['value']
        chart_points.append({**point, 'portfolio_pct': (point['value']/pf['starting_cash']-1)*100,
                             'spy_pct': (point['spy']/pf.get('benchmark_start', points[0]['spy'])-1)*100})
    days = sorted({datetime.fromtimestamp(t['time'], timezone.utc).date() for t in pf['history']}, reverse=True)
    streak = 0
    today = datetime.now(timezone.utc).date()
    for day in days:
        if (today-day).days == streak:
            streak += 1
        else:
            break
    milestones = []
    if pf['history']: milestones.append('First trade')
    if any(t.get('note', '').strip() for t in pf['history']): milestones.append('Thoughtful investor: first journal entry')
    if len(pf['positions']) >= 3: milestones.append('Three holdings (not necessarily diversified)')
    if pf['dividends']: milestones.append('First simulated dividend')
    if len(points) >= 7: milestones.append('One week of observations')
    return dict(points=chart_points, max_drawdown=drawdown, best_day=max(changes) if changes else None,
                worst_day=min(changes) if changes else None, journal_days=len(days), streak=streak,
                milestones=milestones)


@app.post('/api/reset')
async def reset():
    with _lock:
        save_portfolio(fresh())
    return {'ok': True}


app.mount('/static', StaticFiles(directory=BASE_DIR / 'static'), name='static')


@app.get('/')
async def index():
    return FileResponse(BASE_DIR / 'static' / 'index.html')


if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=8000)
