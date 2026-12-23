"""Public MEXC smart paper research: deterministic fixtures, never a real order."""
import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
from dataclasses import asdict
from decimal import Decimal
from urllib.error import HTTPError
from unittest.mock import patch

from engine import Candle, Rules
from mexc_smart import (Contract, MexcQuote, MexcMarket, MexcSmartEngine, MexcSmartRunner,
                        API_TAKER_ESTIMATE, CANDLE_BATCH, parse_catalog, parse_depth, parse_klines, probe_market)
from multi import MultiTimeframeEngine
from phone import PhoneBot

T = 1735689600
SPEC = Contract(.01, 1., 1., 10000.)
SYMS = [f"C{i:02d}_USDT" for i in range(50)]

def contract(symbol, **kw):
    return {"symbol":symbol,"state":0,"futureType":1,"quoteCoin":"USDT",
            "settleCoin":"USDT","contractSize":.01,"volUnit":1,"minVol":1,"maxVol":10000,
            "apiAllowed":True,**kw}

def ticker(symbol, now, **kw):
    return {"symbol":symbol,"timestamp":int(now*1000),"amount24":2_000_000,**kw}

def book(now, bid=100, ask=100.01, size=10000):
    return {"timestamp":int(now*1000),"bids":[[bid,size,1],[bid-.1,size,1]],
            "asks":[[ask,size,1],[ask+.1,size,1]]}

def signal(stamp, side="LONG"):
    return {"side":side,"price":100,"atr":1,"setup_time":stamp//900*900,
            "volume_ratio":2,"rsi":55,"ema9":99,"ema21":98}

def passing(self):
    return signal(self.s["history"][-1]["time"]),[{"name":"fixture","long":True,"short":False}],{}

def candles(symbol,last,now,interval="5m"):
    assert interval=="5m"
    end=now//300*300
    start=last+300 if last else end-720*300
    return [Candle(t,100,101,99,100,1000) for t in range(start,end,300)]

class FixtureMarket:
    def __init__(self,clock):
        self.clock=clock;self.candles=candles;self.next_book=None
        self.calls=[]
    def catalog(self):
        return parse_catalog([contract(s) for s in SYMS],[ticker(s,self.clock()) for s in SYMS],self.clock())
    def quote(self,symbol,spec):
        self.calls.append(symbol)
        return parse_depth(self.next_book or book(self.clock()),symbol,spec,self.clock())

class DataTests(unittest.TestCase):
    def test_read_only_probe_reports_real_fields_without_claiming_profit(self):
        market=FixtureMarket(lambda:T+1)
        report=probe_market(market,SYMS[0],clock=lambda:T+1)
        self.assertEqual(report["active_perpetuals_discovered"],50)
        self.assertEqual(report["completed_5m_candles"],720)
        self.assertEqual(report["quote_age_seconds"],0)
        self.assertFalse(report["live_enabled"])
        self.assertFalse(report["funding_in_pnl"])
        self.assertEqual(market.calls,[SYMS[0]])

    def test_excludes_non_perps_invalid_metadata_and_stale_tickers(self):
        rows=[contract("BTC_USDT"),contract("STRK_USDT",contractSize=1),contract("OLD_USDT",state=3),
              contract("DEL_USDT",futureType=2),contract("COIN_USDT",settleCoin="USDC"),
              contract("THIN_USDT"),contract("STALE_USDT"),contract("BAD_USDT",minVol=0),
              contract("BLOCK_USDT",apiAllowed=False)]
        ts=[ticker(r["symbol"],T) for r in rows]
        ts[5]["amount24"]=100
        ts[6]["timestamp"]=(T-121)*1000
        volumes,specs=parse_catalog(rows,ts,T)
        self.assertEqual(set(volumes),{"BTC_USDT","STRK_USDT","THIN_USDT","STALE_USDT","BAD_USDT","BLOCK_USDT"})
        self.assertEqual(volumes["THIN_USDT"],100)
        for s in ("STALE_USDT","BAD_USDT","BLOCK_USDT"):self.assertIsNone(volumes[s])
        self.assertEqual(specs["STRK_USDT"].base_step,1)
        self.assertNotIn("BAD_USDT",specs)
    def test_book_converts_contract_quantity_and_refuses_stale_crossed(self):
        q=parse_depth(book(T,size=13),"BTC_USDT",SPEC,T)
        self.assertEqual(q.bid_size,.13);self.assertEqual(q.ask_size,.13)
        for data in (book(T-16),book(T+3),book(T,101,100),book(T,size=0),
                     {**book(T),"symbol":"ETH_USDT"}, {**book(T),"timestamp":str(T*1000)}):
            with self.assertRaises(ValueError):parse_depth(data,"BTC_USDT",SPEC,T)
    def test_kline_excludes_partial_and_rejects_bad_time(self):
        data={"time":[T-600,T-300,T],"open":[1]*3,"high":[2]*3,"low":[1]*3,"close":[1.5]*3,"vol":[100]*3}
        self.assertEqual([b.time for b in parse_klines(data,T+2)],[T-600,T-300])
        with self.assertRaises(ValueError):parse_klines({**data,"time":[T-600,T-301,T]},T+2)
        with self.assertRaises(ValueError):parse_klines({**data,"time":[T-300,T-300,T]},T+2)
    def test_transport_only_public_read_allowlist_and_rate_limit_gate(self):
        requests=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self,n):return json.dumps({"success":False,"code":510}).encode()
        class Opener:
            def open(self,request,timeout):requests.append(request);return Response()
        client=MexcMarket(opener=Opener())
        for _ in range(2):
            with self.assertRaises(HTTPError) as caught:client.candles("STRK_USDT",T-600,T)
            self.assertEqual(caught.exception.code,429)
        self.assertEqual(len(requests),1)
        req=requests[0];self.assertEqual(req.get_method(),"GET")
        self.assertIn("/api/v1/contract/kline/STRK_USDT?interval=Min5",req.full_url)
        self.assertNotIn("ApiKey",req.headers)
        for endpoint,symbol in (("orders",None),("depth","../../assets")):
            with self.assertRaises(ValueError):client._get(endpoint,symbol)

class EngineTests(unittest.TestCase):
    def queued(self, side="LONG", spec=SPEC, floor=8, balance=10, reward=3):
        e=MexcSmartEngine(Rules(starting_balance=balance,equity_floor=floor,reward_risk=reward))
        e.pause(False)
        self.assertTrue(e.queue("STRK_USDT", signal(T-300,side), T-300, [], T+1))
        self.assertFalse(e.queue("BTC_USDT",signal(T-300),T-300,[],T+1))
        return e
    def test_lot_sizing_fee_and_exit_without_candle(self):
        e=self.queued()
        e.on_quote(parse_depth(book(T+2),"STRK_USDT",SPEC,T+2),T+2,True)
        p=e.s["position"];self.assertIsNotNone(p)
        self.assertEqual(e.r.fee,API_TAKER_ESTIMATE)
        self.assertEqual(Decimal(str(p["qty"]))%Decimal(".01"),0)
        self.assertLessEqual(p["qty"]*p["entry"],7)
        self.assertLessEqual(p["risk"],.1)
        self.assertAlmostEqual(p["entry_fee"],p["qty"]*p["entry"]*.0008)
        target=p["target"]+.1;stamp=e.s["last_time"]
        e.on_quote(parse_depth(book(T+4,target,target+.01),"STRK_USDT",SPEC,T+4),T+4,False)
        self.assertIsNone(e.s["position"])
        self.assertEqual(e.s["last_time"],stamp)
        trade=e.s["trades"][0]
        self.assertEqual(trade["closed"],T+4)
        self.assertGreater(trade["pnl"],0)
        self.assertAlmostEqual(trade["fees"],p["qty"]*(p["entry"]+trade["exit"])*.0008)
    def test_minimum_contracts_never_round_up(self):
        e=self.queued()
        spec=Contract(1,1,1,1000)
        e.on_quote(parse_depth(book(T+2),"STRK_USDT",spec,T+2),T+2,True)
        self.assertIsNone(e.s["position"])
    def test_short_stop_waits_for_book_liquidity_and_latches(self):
        e=self.queued("SHORT")
        e.on_quote(parse_depth(book(T+2),"STRK_USDT",SPEC,T+2),T+2,True)
        p=e.s["position"];self.assertIsNotNone(p)
        stop=p["stop"]+.2
        if p["qty"]<=.01:self.fail("Fixture too small for liquidity test")
        e.on_quote(parse_depth(book(T+4,stop-.01,stop,size=1),"STRK_USDT",SPEC,T+4),T+4,False)
        self.assertIsNotNone(e.s["position"]);self.assertTrue(e.s["paused"])
        self.assertEqual(e.s["position"]["exit_requested"],"Stop loss")
        # Even if the quote rebounds, the previously triggered exit remains requested.
        e.on_quote(parse_depth(book(T+6,100,100.01),"STRK_USDT",SPEC,T+6),T+6,False)
        self.assertIsNone(e.s["position"])
        self.assertIn("Stop loss",e.s["trades"][0]["reason"])
    def test_floor_gap_and_stale_wrong_duplicate_quotes(self):
        spec=Contract(.001,1,1,100000)
        e=self.queued(floor=9.9)
        self.assertFalse(e.on_quote(parse_depth(book(T+2),"BTC_USDT",spec,T+2),T+2,True))
        e.on_quote(parse_depth(book(T+2),"STRK_USDT",spec,T+2),T+2,True)
        self.assertIsNotNone(e.s["position"])
        self.assertFalse(e.on_quote(parse_depth(book(T+2),"STRK_USDT",spec,T+2),T+3,True))
        e.on_quote(parse_depth(book(T+4,80,80.01),"STRK_USDT",spec,T+4),T+4,False)
        self.assertTrue(e.s["account_halted"]);self.assertIsNone(e.s["position"])
        self.assertLessEqual(e.s["balance"],9.9)

class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.t=T+1
        self.e=MexcSmartEngine()
        self.market=FixtureMarket(lambda:self.t)
        self.saved=0
        self.r=MexcSmartRunner(threading.RLock(),lambda:self.e,self.save,market=self.market,clock=lambda:self.t)
    def save(self):self.saved+=1
    def warm(self):
        self.r.scan();self.r._poll_once();self.t+=15;self.r.scan();self.r._poll_once()
    def test_rotation_and_single_wallet_handoff(self):
        with patch.object(MultiTimeframeEngine,"analyze",passing):
            self.warm()
            self.assertEqual(self.r.status()["smart_scan"]["checked"],len(SYMS))
            self.assertLessEqual(self.r.last_batch,CANDLE_BATCH)
            self.assertIsNone(self.e.s["pending"])
            self.e.pause(False);self.t=T+305
            self.r._poll_once();self.r.scan()
            first=self.e.s["pending"]["symbol"];self.t+=2;self.r._poll_once()
            self.assertEqual(self.e.s["position"]["symbol"],first)
            self.r.scan();self.assertIsNone(self.e.s["pending"])
            self.t+=2;v=self.e.s["position"]["target"]+.2
            self.market.next_book=book(self.t,v,v+.01)
            self.r._poll_once();self.assertEqual(len(self.e.s["trades"]),1)
            bal=self.e.s["balance"];self.market.next_book=None;self.r.scan()
            self.assertNotEqual(self.e.s["pending"]["symbol"],first)
            self.t+=2;self.r._poll_once();self.assertLess(self.e.s["balance"],bal)
            self.assertEqual(len(self.e.s["trades"]),1)
    def test_quote_rate_limit_pauses_and_recovers_held_position(self):
        self.warm();self.e.pause(False)
        self.e.queue(SYMS[0],signal(T-300),T-300,[],self.t)
        self.t+=2;self.r._poll_once();p=self.e.s["position"];self.assertIsNotNone(p)
        quote=self.market.quote
        self.market.quote=lambda *a:(_ for _ in ()).throw(HTTPError("https://api.mexc.com",429,"limit",{},None))
        self.assertEqual(self.r._poll_once(),60)
        self.assertTrue(self.e.s["paused"]);self.assertIsNotNone(self.e.s["position"])
        self.assertFalse(self.r.connected)
        self.t+=61;self.market.quote=quote
        self.market.next_book=book(self.t,p["stop"]-.2,p["stop"]-.19)
        self.r._poll_once()
        self.assertIsNone(self.e.s["position"]);self.assertTrue(self.e.s["paused"])
    def test_quote_exit_while_scan_waits_on_network(self):
        self.warm();self.e.pause(False)
        self.e.queue(SYMS[0],signal(T-300),T-300,[],self.t);self.t+=2;self.r._poll_once()
        p=self.e.s["position"]
        started=threading.Event();release=threading.Event()
        def slow(*a,**kw):
            started.set();release.wait(4);return candles(*a,**kw)
        self.r.fetch=slow;self.t=T+305
        worker=threading.Thread(target=self.r.scan);worker.start()
        try:
            self.assertTrue(started.wait(2))
            self.t+=2;self.market.next_book=book(self.t,p["stop"]-.2,p["stop"]-.19)
            self.r._poll_once()
            self.assertIsNone(self.e.s["position"]);self.assertFalse(release.is_set())
        finally:
            release.set();worker.join(5)
        self.assertFalse(worker.is_alive())

class IntegrationTests(unittest.TestCase):
    def test_phone_separate_wallet_and_live_locked(self):
        with tempfile.TemporaryDirectory() as root:
            hl=PhoneBot("hyperliquid",state_dir=root,strategy="multi",scanner=True,smart=True)
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            self.assertNotEqual(hl.state,bot.state);self.assertEqual(bot.engine.wallet_currency,"USDT")
            self.assertEqual(bot.control("resume"),409);self.assertEqual(bot.control("live"),403)
            bot.runner.clock=lambda:T+1;bot.runner.market=FixtureMarket(bot.runner.clock)
            bot.runner.fetch=bot.runner.market.candles
            bot.tick();bot.runner._poll_once()
            status=bot.status()
            self.assertEqual(bot.control("resume"),200)
            self.assertFalse(status["live_enabled"])
            self.assertEqual(status["smart_scan"]["quote_interval_seconds"],2)
            self.assertFalse(status["smart_scan"]["funding_in_pnl"])
    def test_fastapi_mexc_config_without_websocket_dependency(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{"DASHBOARD_PASSWORD":"test-password-123456",
                "BOT_STATE_DIR":root,"MARKET_FEED":"mexc","BOT_STRATEGY":"multi","BOT_SCANNER":"1","BOT_SMART":"1","AI_REVIEW":"off"}),patch.dict(sys.modules,{"websocket":None}):
            prev=sys.modules.pop("app",None)
            try:
                app=importlib.import_module("app")
                app.runner.clock=lambda:T+1;app.runner.market=FixtureMarket(app.runner.clock);app.runner.fetch=app.runner.market.candles
                app.tick();app.runner._poll_once()
                client=TestClient(app.app)
                status=client.get("/api/status",auth=("owner","test-password-123456")).json()
                self.assertEqual(status["wallet_currency"],"USDT")
                self.assertFalse(status["live_enabled"])
                self.assertTrue(status["smart_scan"]["connected"])
            finally:
                sys.modules.pop("app",None)
                if prev is not None:sys.modules["app"]=prev

if __name__=="__main__":unittest.main()
