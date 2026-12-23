"""Deterministic smart scanner / quote execution fixtures (no network/orders)."""
import os
import sys
import importlib
import json
import tempfile
import threading
import types
import unittest
from dataclasses import asdict
from urllib.error import HTTPError
from unittest.mock import patch

from engine import Candle, Rules
from phone import PhoneBot
from smart import SmartEngine, SmartRunner, Quote, parse_bbo, parse_universe, QUOTE_AGE
from multi import MultiTimeframeEngine
from paper_accounts import PaperAccounts, scope_path

T=1735689600 # 5m aligned
SYMS=[f"C{i:02d}" for i in range(20)]
def context():
    names=SYMS+["THIN","OLD","BAD-NAME","NOVOL"]
    return [{"universe":[{"name":s,"isDelisted":s=="OLD"} for s in names]},
            [{"dayNtlVlm":"1000" if s=="THIN" else "nan" if s=="NOVOL" else str(1_000_000+i)}
             for i,s in enumerate(names)]]
def candles(symbol,last,now,interval="5m"):
    assert interval=="5m"
    end=now//300*300
    start=last+300 if last else end-720*300
    return [Candle(t,100,101,99,100,1000) for t in range(start,end,300)]
def signal(stamp,side="LONG",volume=2):
    return {"side":side,"price":100,"atr":1,"setup_time":stamp//900*900,
            "volume_ratio":volume,"rsi":55,"ema9":99,"ema21":98}
def passing(self):
    h=self.s["history"];stamp=h[-1]["time"]
    return signal(stamp),[{"name":"fixture","long":True,"short":False}],{}
def q(sym,t,bid,ask=None,size=100):
    return Quote(sym,int(t*1000),bid,ask if ask is not None else bid+.01,size,size)

class SmartDataTests(unittest.TestCase):
    def test_public_catalog_and_quote_validation(self):
        u=parse_universe(context())
        self.assertEqual(len(u),22)
        self.assertNotIn("OLD_PERP",u);self.assertNotIn("BAD-NAME_PERP",u)
        self.assertIsNone(u["NOVOL_PERP"])
        data={"channel":"bbo","data":{"coin":"BTC","time":T*1000,
            "bbo":[{"px":"100","sz":"2"},{"px":"100.1","sz":"5"}]}}
        self.assertEqual(parse_bbo(data,T).bid,100)
        self.assertIsNone(parse_bbo(data,T+QUOTE_AGE+1))
        self.assertIsNone(parse_bbo(data,T-5))
        self.assertIsNone(parse_bbo({"channel":"trades"},T))
        data["data"]["bbo"][0]["px"]="nan"
        self.assertIsNone(parse_bbo(data,T))
        data["data"]["bbo"][0]=None
        self.assertIsNone(parse_bbo(data,T))

class SmartEngineTests(unittest.TestCase):
    def queued(self,side="LONG",rules=None,now=T+1):
        e=SmartEngine(rules);e.pause(False)
        stamp=int(now)//300*300-300
        self.assertTrue(e.queue("BTC_PERP",signal(stamp,side),stamp,[asdict(Candle(stamp,100,101,99,100,100))],now))
        return e
    def test_live_entry_and_long_target_without_new_candle(self):
        e=self.queued(rules=Rules(reward_risk=3))
        self.assertTrue(e.on_quote(q("BTC_PERP",T+2,100,100.01),T+2,True))
        p=e.s["position"];self.assertEqual(p["symbol"],"BTC_PERP")
        self.assertAlmostEqual((p["target"]-p["entry"])/(p["entry"]-p["stop"]),3)
        before=e.s["last_time"]
        target=p["target"]+.1
        e.on_quote(q("BTC_PERP",T+3,target),T+3,True)
        self.assertIsNone(e.s["position"]);self.assertEqual(e.s["last_time"],before)
        trade=e.s["trades"][0]
        self.assertEqual(trade["closed"],T+3);self.assertIn("Take profit",trade["reason"])
        self.assertGreater(trade["pnl"],0)
        self.assertAlmostEqual(trade["exit"],target*(1-e.r.slippage))
        self.assertFalse(e.on_quote(q("BTC_PERP",T+4,target),T+4,True))
        self.assertEqual(len(e.s["trades"]),1)
    def test_short_stop_and_wrong_symbol_stale_duplicate(self):
        e=self.queued("SHORT")
        self.assertFalse(e.on_quote(q("ETH_PERP",T+2,100),T+2,True))
        self.assertFalse(e.on_quote(q("BTC_PERP",T-20,100),T+2,True))
        self.assertTrue(e.on_quote(q("BTC_PERP",T+2,100),T+2,True))
        p=e.s["position"];stop=p["stop"]+.5
        self.assertFalse(e.on_quote(q("BTC_PERP",T+2,stop),T+2,True))
        e.pause(True)
        e.on_quote(q("BTC_PERP",T+3,stop-.01,stop),T+3,False)
        self.assertIsNone(e.s["position"])
        trade=e.s["trades"][0]
        self.assertIn("Stop loss",trade["reason"])
        self.assertAlmostEqual(trade["exit"],stop*(1+e.r.slippage))
        self.assertLess(trade["pnl"],0)
    def test_floor_latches_on_live_gap(self):
        e=self.queued(rules=Rules(equity_floor=99.9))
        e.on_quote(q("BTC_PERP",T+2,100,100.01),T+2,True)
        self.assertIsNotNone(e.s["position"])
        e.on_quote(q("BTC_PERP",T+3,97.0,97.01),T+3,False)
        self.assertTrue(e.s["account_halted"]);self.assertTrue(e.s["paused"])
        self.assertIsNone(e.s["position"]);self.assertLessEqual(e.s["balance"],99.9)
        self.assertIn("Account equity floor",e.s["trades"][0]["reason"])
    def test_entry_expiry_spread_and_size(self):
        for quote,now,ready in [(q("BTC_PERP",T+2,99,101),T+2,True),
                               (q("BTC_PERP",T+30,100),T+30,True),
                               (q("BTC_PERP",T+2,100),T+2,False)]:
            e=self.queued();e.on_quote(quote,now,ready)
            self.assertIsNone(e.s["position"]);self.assertIsNone(e.s["pending"])
        e=self.queued();e.on_quote(q("BTC_PERP",T+2,100,100.01,.1),T+2,True)
        self.assertLessEqual(e.s["position"]["qty"],.1)

class SmartScanTests(unittest.TestCase):
    def setUp(self):
        self.t=T+10;self.engine=SmartEngine();self.saves=0
        self.lock=threading.RLock()
        self.runner=SmartRunner(self.lock,lambda:self.engine,self.save,info=lambda _:context(),fetch=candles,clock=lambda:self.t)
        self.runner.connected=True
    def save(self):self.saves+=1
    def scan(self):
        v=self.runner.scan();self.t+=15;return v
    def warm(self):
        for i in range(6):self.scan()
    def test_rotation_eligible_universe_and_fresh_handoff(self):
        with patch.object(MultiTimeframeEngine,"analyze",passing):
            self.warm()
            s=self.runner.status()["smart_scan"]
            self.assertEqual(s["discovered"],22);self.assertEqual(s["eligible"],20)
            self.assertEqual(s["checked"],20);self.assertEqual(s["warmed"],20)
            self.assertIsNone(self.engine.s["pending"]) # warmup never enters
            self.engine.pause(False)
            self.t=T+305
            self.scan()
            a=self.engine.s["pending"];self.assertIsNotNone(a)
            first=a["symbol"]
            self.assertTrue(self.runner.on_quote(q(first,self.t,100)))
            self.assertIsNotNone(self.engine.s["position"])
            for i in range(2):self.scan()
            self.assertEqual(len(self.engine.s["trades"]),0)
            self.assertIsNone(self.engine.s["pending"])
            self.runner.on_quote(q(first,self.t,self.engine.s["position"]["target"]+.1))
            self.assertEqual(len(self.engine.s["trades"]),1)
            balance=self.engine.s["balance"]
            self.scan()
            second=self.engine.s["pending"]
            self.assertIsNotNone(second);self.assertNotEqual(second["symbol"],first)
            self.runner.on_quote(q(second["symbol"],self.t,100))
            self.assertEqual(self.engine.s["position"]["symbol"],second["symbol"])
            self.assertLess(self.engine.s["balance"],balance) # same wallet, next entry fee
    def test_backoff_and_reconnect_never_replay(self):
        self.warm();self.t=T+305;self.engine.pause(False)
        self.runner.fetch=lambda *a,**k:(_ for _ in ()).throw(HTTPError("https://api.hyperliquid.xyz/info",429,"limit",{},None))
        _,err=self.runner.scan();self.assertIn("rate limit",err.lower())
        self.assertTrue(self.engine.s["paused"]);self.assertIsNone(self.engine.s["pending"])
        self.assertGreater(self.runner.backoff_until,self.t)
        self.runner._connection(False,"Offline")
        self.assertIn("Offline",self.runner.error())
    def test_slow_candle_fetch_does_not_block_quote_exit(self):
        self.warm();self.t=T+305;self.scan()
        self.engine.pause(False)
        stamp=T
        self.assertTrue(self.engine.queue("BTC_PERP",signal(stamp),stamp,[],self.t))
        self.runner.on_quote(q("BTC_PERP",self.t,100))
        self.assertIsNotNone(self.engine.s["position"])
        started=threading.Event();release=threading.Event()
        def slow(*a,**kw):
            started.set();release.wait(3);return candles(*a,**kw)
        self.runner.fetch=slow
        thread=threading.Thread(target=self.runner.scan);thread.start()
        try:
            self.assertTrue(started.wait(1))
            self.t+=1
            self.runner.on_quote(q("BTC_PERP",self.t,self.engine.s["position"]["stop"]-.1))
            self.assertIsNone(self.engine.s["position"])
            self.assertFalse(release.is_set())
        finally:release.set();thread.join(5)
        self.assertFalse(thread.is_alive())
    def test_stale_quote_pauses_but_resumed_quote_exits(self):
        self.warm();self.t=T+305;self.scan();self.engine.pause(False)
        self.assertTrue(self.engine.queue("BTC_PERP",signal(T),T,[],self.t))
        self.runner.on_quote(q("BTC_PERP",self.t,100))
        stop=self.engine.s["position"]["stop"]
        self.t+=QUOTE_AGE+1
        with self.lock:self.runner._check_stale(self.t)
        self.assertTrue(self.engine.s["paused"])
        self.assertIsNotNone(self.engine.s["position"])
        self.assertFalse(self.runner.status()["smart_scan"]["quote_fresh"])
        self.runner.on_quote(q("BTC_PERP",self.t,stop-.2))
        self.assertIsNone(self.engine.s["position"])
        self.assertTrue(self.engine.s["paused"])

    def test_websocket_protocol_public_bbo_and_heartbeat_disconnect(self):
        self.warm();self.t=T+305;self.scan();self.engine.pause(False)
        self.assertTrue(self.engine.queue("BTC_PERP",signal(T),T,[],self.t))
        stop=threading.Event();sent=[]
        runner=self.runner
        test=self
        class Socket:
            def settimeout(self,t):pass
            def send(self,payload):sent.append(json.loads(payload))
            def recv(self):
                test.t+=1
                stop.set()
                return json.dumps({"channel":"bbo","data":{"coin":"BTC","time":test.t*1000,
                    "bbo":[{"px":"100","sz":"10"},{"px":"100.01","sz":"10"}]}})
            def close(self):pass
        module=types.SimpleNamespace(create_connection=lambda url,timeout:Socket(),
                                     WebSocketTimeoutException=TimeoutError)
        with patch.dict(sys.modules,{"websocket":module}):runner.quote_loop(stop)
        self.assertEqual(sent[0],{"method":"subscribe","subscription":{"type":"bbo","coin":"BTC"}})
        self.assertIsNotNone(self.engine.s["position"])
        self.assertTrue(self.engine.s["paused"])
        self.assertFalse(runner.connected)

class SmartIntegrations(unittest.TestCase):
    def test_phone_scope_custom_preserved_and_live_status(self):
        with tempfile.TemporaryDirectory() as root:
            old=PhoneBot("hyperliquid",state_dir=root,strategy="multi",scanner=True)
            old.configure({"expected_id":"default","reward_risk":3,"equity_floor":80,"acknowledge":False})
            bot=PhoneBot("hyperliquid",state_dir=root,strategy="multi",scanner=True,smart=True)
            self.assertNotEqual(old.state,bot.state)
            self.assertEqual(old.status()["rules"]["equity_floor"],80)
            self.assertIsNone(bot.status()["rules"]["equity_floor"])
            self.assertEqual(bot.control("resume"),409)
            bot.runner.clock=lambda:T+1
            bot.runner.info=lambda _:context()
            bot.runner.fetch=candles
            bot.runner.connected=True
            bot.tick()
            status=bot.status()
            self.assertTrue(status["smart_enabled"]);self.assertEqual(status["smart_scan"]["eligible"],20)
            self.assertFalse(status["live_enabled"]);self.assertEqual(bot.control("resume"),200)
            self.assertEqual(bot.control("live"),403)
            bot.control("pause")
            bot.configure({"expected_id":"default","reward_risk":3,"equity_floor":80,"acknowledge":False})
            bot.control("resume")
            e=bot.engine;stamp=T-300
            self.assertTrue(e.queue("BTC_PERP",signal(stamp),stamp,[],T+1))
            bot.runner.clock=lambda:T+2
            bot.runner.on_quote(q("BTC_PERP",T+2,100))
            self.assertIsNotNone(bot.status()["position"])
            reloaded=PhoneBot("hyperliquid",state_dir=root,strategy="multi",scanner=True,smart=True)
            self.assertTrue(reloaded.engine.s["paused"]);self.assertEqual(reloaded.engine.r.equity_floor,80)
            self.assertEqual(reloaded.engine.s["position"]["symbol"],"BTC_PERP")
            self.assertFalse(reloaded.status()["smart_scan"]["quote_fresh"])
    def test_windows_smart_status(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{"DASHBOARD_PASSWORD":"test-password-123456","BOT_STATE_DIR":root,"MARKET_FEED":"hyperliquid","BOT_STRATEGY":"multi","BOT_SCANNER":"1","BOT_SMART":"1","AI_REVIEW":"off"}),patch.dict(sys.modules,{"websocket":types.ModuleType("websocket")}):
            prev=sys.modules.pop("app",None)
            try:
                app=importlib.import_module("app")
                app.runner.clock=lambda:T+1;app.runner.info=lambda _:context();app.runner.fetch=candles;app.runner.connected=True
                app.tick()
                client=TestClient(app.app);auth=("owner","test-password-123456")
                s=client.get("/api/status",auth=auth).json()
                self.assertTrue(s["smart_enabled"]);self.assertEqual(s["smart_scan"]["eligible"],20);self.assertFalse(s["live_enabled"])
                self.assertEqual(client.post("/api/control/live",auth=auth,headers={"X-Bot-Action":"1"}).status_code,403)
            finally:
                sys.modules.pop("app",None)
                if prev is not None:sys.modules["app"]=prev

if __name__=="__main__":unittest.main()
