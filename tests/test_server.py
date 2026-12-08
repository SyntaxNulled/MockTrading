"""Deterministic tests: no live network or personal portfolio mutations."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
import server as s


def quote(symbol='AAPL', **kw):
    return dict(symbol=symbol, price=100., currency='USD', type='equity',
                market_time=time.time(), market_open=True, stale=False, source='test', **kw)


def order(**kw):
    return dict(id='test', action='buy', symbol='AAPL', qty=2., limit_price=None, note='Thesis', **kw)


class TradingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(s, 'DATA_FILE', Path(self.tmp.name)/'portfolio.json')
        self.patch.start()
        self.client = TestClient(s.app)

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_fee_slippage_and_sale(self):
        pf = s.fresh()
        pf['settings'] = dict(fee=1., slippage_bps=10.)
        buy = order()
        t = s.fill(pf, buy, quote())
        self.assertAlmostEqual(pf['cash'], 9798.8)
        self.assertAlmostEqual(t['price'], 100.1)
        sell = order(); sell['action'] = 'sell'
        t = s.fill(pf, sell, quote())
        self.assertAlmostEqual(t['realized_pnl'], -2.4)
        self.assertAlmostEqual(pf['cash'], 9997.6)
        self.assertFalse(pf['positions'])

    def test_unsafe_quotes_rejected(self):
        for change in ({'market_open':False}, {'stale':True}, {'currency':'AUD'},
                       {'type':'future'}, {'market_time':time.time()-301}):
            pf=s.fresh();q=quote();q.update(change)
            with self.assertRaises(HTTPException): s.fill(pf,order(),q)
            self.assertEqual(pf['cash'],10000)
            self.assertFalse(pf['history'])

    def test_no_overspend_or_short(self):
        for side,qty in [('buy',1000),('sell',1)]:
            o=order();o.update(action=side,qty=qty)
            with self.assertRaises(HTTPException): s.fill(s.fresh(),o,quote())

    def test_limit_slippage_not_violated(self):
        o=order();o['limit_price']=100
        with self.assertRaises(HTTPException): s.fill(s.fresh(),o,quote())

    def test_pending_order_persists_and_fills_once(self):
        async def fake(symbol): return quote(symbol)
        with patch.object(s,'get_quote',fake):
            r=self.client.post('/api/trade',json=dict(action='buy',symbol='AAPL',qty=2,order_type='limit',limit_price=101))
            self.assertEqual(r.status_code,200)
            self.assertEqual(s.load_portfolio()['orders'][0]['status'],'pending')
            asyncio.run(s.process_orders());asyncio.run(s.process_orders())
        pf=s.load_portfolio()
        self.assertEqual(len(pf['history']),1)
        self.assertEqual(pf['positions']['AAPL']['qty'],2)

    def test_cancel_order(self):
        pf=s.fresh();o=order();o.update(status='pending');pf['orders']=[o];s.save_portfolio(pf)
        self.assertEqual(self.client.post('/api/orders/test/cancel').status_code,200)
        self.assertEqual(s.load_portfolio()['orders'][0]['status'],'cancelled')
        self.assertEqual(self.client.post('/api/orders/test/cancel').status_code,409)

    def test_invalid_quantities(self):
        for qty in [0,-1,'NaN','Infinity']:
            r=self.client.post('/api/trade',json=dict(action='buy',symbol='AAPL',qty=qty))
            self.assertEqual(r.status_code,422)

    def test_watchlist_and_settings(self):
        self.client.post('/api/watchlist',json=dict(symbol='MSFT'))
        self.client.post('/api/watchlist',json=dict(symbol='MSFT'))
        self.assertEqual(s.load_portfolio()['watchlist'].count('MSFT'),1)
        self.client.post('/api/watchlist',json=dict(symbol='MSFT',remove=True))
        self.assertNotIn('MSFT',s.load_portfolio()['watchlist'])
        self.assertEqual(self.client.post('/api/settings',json=dict(fee=-1,slippage_bps=5)).status_code,422)

    def test_missing_quote_not_zero_valuation(self):
        pf=s.fresh();pf['positions']={'AAPL':dict(qty=1,avg_cost=100)};s.save_portfolio(pf)
        async def fail(symbol): raise HTTPException(503,'offline')
        with patch.object(s,'get_quote',fail): data=asyncio.run(s.portfolio_data())
        self.assertIsNone(data['total_value'])
        self.assertFalse(data['complete'])

    def test_snapshot_and_benchmark_baseline(self):
        async def fake(symbol): return quote(symbol)
        with patch.object(s,'get_quote',fake):
            asyncio.run(s.snapshot());asyncio.run(s.snapshot())
        pf=s.load_portfolio();self.assertEqual(len(pf['snapshots']),1)
        self.assertEqual(pf['benchmark_start'],100)
        self.assertEqual(asyncio.run(s.performance())['max_drawdown'],0)

    def test_dividends_idempotent_and_entitlement(self):
        pf=s.fresh();ex=int(time.time())-60;pf['created']=ex-100
        pf['history']=[dict(symbol='AAPL',action='buy',qty=3,time=ex-10),
                       dict(symbol='AAPL',action='sell',qty=1,time=ex+10)]
        s.save_portfolio(pf)
        async def data(*args):
            return dict(meta=dict(currency='USD',instrumentType='EQUITY'),events={'dividends':{'x':dict(date=ex,amount=.5)}})
        with patch.object(s,'yahoo',data):
            asyncio.run(s.process_dividends());asyncio.run(s.process_dividends())
        pf=s.load_portfolio();self.assertEqual(pf['cash'],10001.5)
        self.assertEqual(len(pf['dividends']),1)

    def test_independent_quote_fallback(self):
        response = MagicMock()
        response.json.return_value = dict(close='123.45', currency='USD', timestamp=int(time.time()),
                                         is_market_open=True, previous_close='120')
        client = AsyncMock()
        client.get.return_value = response
        client.__aenter__.return_value = client
        async def fail(*args): raise HTTPException(503, 'Yahoo down')
        with patch.dict(s.os.environ, {'TWELVE_DATA_API_KEY':'test-key'}), \
             patch.object(s, '_cache', {}), patch.object(s, 'yahoo', fail), \
             patch.object(s.httpx, 'AsyncClient', return_value=client):
            q = asyncio.run(s.get_quote('AAPL'))
        self.assertEqual(q['price'], 123.45)
        self.assertEqual(q['type'], 'research')  # Never guess a contract classification.
        self.assertIn('Twelve Data', q['source'])
        with self.assertRaises(HTTPException): s.executable(q)

    def test_snapshot_skips_concurrent_portfolio_change(self):
        s.save_portfolio(s.fresh())
        async def changing(symbol):
            if symbol == 'SPY':
                pf=s.load_portfolio();pf['cash']-=10;s.save_portfolio(pf)
            return quote(symbol)
        with patch.object(s,'get_quote',changing): asyncio.run(s.snapshot())
        self.assertEqual(s.load_portfolio()['snapshots'], [])

    def test_cached_quote_is_marked_stale_on_outage(self):
        cached=quote();cached['fetched_at']=0
        async def fail(*args): raise HTTPException(503,'offline')
        with patch.dict(s.os.environ, {'TWELVE_DATA_API_KEY':''}), \
             patch.object(s,'_cache',{'AAPL':cached}), patch.object(s,'yahoo',fail):
            q=asyncio.run(s.get_quote('AAPL'))
        self.assertTrue(q['stale'])
        with self.assertRaises(HTTPException): s.executable(q)

    def test_legacy_migration_and_reset(self):
        s.save_portfolio(dict(cash=9000,starting_cash=10000,positions={},history=[]))
        self.assertIn('orders',s.load_portfolio())
        persisted = s.json.loads(s.DATA_FILE.read_text())
        self.assertIn('created',persisted)
        self.assertIn('snapshots',persisted)
        self.assertEqual(s.load_portfolio()['cash'],9000)
        self.client.post('/api/reset')
        self.assertEqual(s.load_portfolio()['cash'],10000)


if __name__=='__main__': unittest.main()
