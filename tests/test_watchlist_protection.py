import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from engine import Candle, PaperEngine
from paper_accounts import PaperAccounts
from phone import PhoneBot, make_server
from scanner import BaselineWatchlist, MultiWatchlist, poll_watchlist, validate_watchlist

T=1735689600
def candle(t, price=100, volume=100, low=None, high=None):
    return Candle(t,price,high if high is not None else price*1.001,low if low is not None else price*.999,price,volume)

def feature_fixture(e):
    h=e.s["history"]
    if not h:return None,[],{}
    b=h[-1]
    return {"side":"LONG","price":b["close"],"atr":b["close"]*.01,"rsi":55,
            "ema9":b["close"],"ema21":b["close"]*.99,"volume_ratio":b["volume"]/100},[
            {"name":"fixture passes","long":True,"short":False}],{}

class ProtectionTests(unittest.TestCase):
    def test_ratio_and_floor_persist_independently(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"account.json"
            a=PaperAccounts(p,PaperEngine)
            a.engine.configure_risk(3,80)
            a.save()
            b=PaperAccounts(p,PaperEngine)
            self.assertEqual(b.engine.r.reward_risk,3)
            self.assertEqual(b.engine.r.equity_floor,80)
            other=b.create("Separate",500)
            b.select(other,"default")
            self.assertIsNone(b.engine.r.equity_floor)
            self.assertEqual(b.engine.r.reward_risk,2)
            b.select("default",other)
            self.assertEqual(b.engine.r.equity_floor,80)

    def test_floor_flat_latches_and_requires_manual_review(self):
        e=PaperEngine();e.configure_risk(3,80)
        e.s.update(balance=80,paused=False,pending={"side":"LONG","price":100,"atr":1,"time":T},last_time=T)
        e.process(candle(T+900))
        self.assertTrue(e.s["account_halted"]);self.assertTrue(e.s["paused"])
        self.assertIsNone(e.s["pending"]);self.assertIsNone(e.s["position"])
        e=PaperEngine(state=json.loads(json.dumps(e.s)))
        with self.assertRaises(ValueError):e.pause(False)
        with self.assertRaises(ValueError):e.configure_risk(2,70)
        with self.assertRaises(ValueError):e.configure_risk(2,80,True)
        e.configure_risk(2,70,True)
        self.assertFalse(e.s["account_halted"]);self.assertTrue(e.s["paused"])
        e.pause(False)

    def test_floor_gap_and_intrabar_for_both_directions(self):
        for direction in (1,-1):
            with self.subTest(direction=direction):
                e=PaperEngine();e.configure_risk(3,80)
                e.s.update(balance=81,paused=False,last_time=T,
                    position=dict(side="LONG" if direction==1 else "SHORT",direction=direction,entry=100,
                    stop=90 if direction==1 else 110,target=130 if direction==1 else 70,qty=1,
                    margin=50,entry_fee=.05,opened=T,risk=10))
                e.process(candle(T+900,100,low=98,high=102))
                self.assertTrue(e.s["account_halted"])
                self.assertIsNone(e.s["position"])
                self.assertAlmostEqual(e.s["balance"],80,places=7)
                self.assertEqual(e.s["trades"][-1]["reason"],"Account equity floor")
        e=PaperEngine();e.configure_risk(2,80)
        e.s.update(balance=81,paused=False,last_time=T,position=dict(side="LONG",direction=1,entry=100,stop=99,
                    target=103,qty=1,margin=50,entry_fee=.05,opened=T,risk=1))
        e.process(candle(T+900,70))
        self.assertTrue(e.s["account_halted"]);self.assertLess(e.s["balance"],80)

    def test_ratio_order_geometry_and_invalid_settings(self):
        e=PaperEngine();e.configure_risk(3,80)
        for ratio,floor in [(1,80),(True,80),(3,float("nan")),(3,False),(3,-5),(3,"80")]:
            with self.assertRaises(ValueError):e.configure_risk(ratio,floor)
        e.s.update(last_time=T,paused=False,pending={"side":"LONG","price":100,"atr":1,"time":T})
        e.process(candle(T+900))
        p=e.s["position"]
        self.assertAlmostEqual((p["target"]-p["entry"])/(p["entry"]-p["stop"]),3)
        with self.assertRaises(ValueError):e.configure_risk(2,80)

class ScannerTests(unittest.TestCase):
    def test_rank_and_only_trade_selected_symbol(self):
        e=BaselineWatchlist();e.configure_watchlist(["BTC_USDT","ETH_USDT"]);e.configure_risk(3,80)
        expected=T
        def fetch(sym,last,now):
            p=100 if sym=="BTC_USDT" else 10
            v=100 if sym=="BTC_USDT" else 300
            return [candle(expected,p,v)] if last<expected else []
        with patch.object(PaperEngine,"analyze",feature_fixture):
            poll_watchlist(e,fetch,T+900)
            self.assertIsNone(e.s["pending"])
            e.pause(False)
            expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertEqual(e.s["pending"]["symbol"],"ETH_USDT")
            expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertEqual(e.s["position"]["symbol"],"ETH_USDT")
            self.assertIsNone(e.s["pending"])
            self.assertEqual(e.s["trades"],[])
            self.assertEqual(e.s["focus_symbol"],"ETH_USDT")
            e=BaselineWatchlist(state=json.loads(json.dumps(e.s)))
            def failed(sym,last,now):
                if sym=="ETH_USDT":raise OSError("fixture unavailable")
                return [candle(expected+900,1000)]
            _,err=poll_watchlist(e,failed,expected+1800)
            self.assertIsNotNone(err)
            self.assertEqual(e.s["position"]["symbol"],"ETH_USDT")
            self.assertTrue(e.s["paused"])
            self.assertIsNone(e.s["pending"])
            self.assertLess(abs(e.equity()-100),1)

    def test_sequential_long_then_short_same_wallet(self):
        e=BaselineWatchlist();e.configure_watchlist(["BTC_USDT","ETH_USDT"])
        expected=T
        btc=100
        def fetch(sym,last,now):
            price=btc if sym=="BTC_USDT" else 10
            volume=400 if sym=="BTC_USDT" else 200
            return [candle(expected,price,volume)] if last<expected else []
        def analyze(analyzer):
            f,checks,meta=feature_fixture(analyzer)
            if f and f["price"]<50:
                f["side"]="SHORT"
                checks=[{"name":"fixture passes","long":False,"short":True}]
            return f,checks,meta
        with patch.object(PaperEngine,"analyze",analyze):
            poll_watchlist(e,fetch,expected+900);e.pause(False)
            expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertEqual(e.s["pending"]["symbol"],"BTC_USDT")
            expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertEqual(e.s["position"]["side"],"LONG")
            self.assertEqual(e.s["position"]["symbol"],"BTC_USDT")
            self.assertIsNone(e.s["pending"])
            # Other market is passing but still cannot open while BTC is held.
            self.assertEqual(e.status()["market_details"]["ETH_USDT"]["signal"],"SHORT")
            self.assertEqual(e.s["trades"],[])
            btc=105;expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertIsNone(e.s["position"])
            self.assertEqual(e.s["trades"][0]["symbol"],"BTC_USDT")
            self.assertGreater(e.s["balance"],100)
            self.assertEqual(e.s["pending"]["symbol"],"ETH_USDT")
            self.assertEqual(e.s["pending"]["side"],"SHORT")
            realized=e.s["balance"]
            expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertEqual(e.s["position"]["symbol"],"ETH_USDT")
            self.assertEqual(e.s["position"]["side"],"SHORT")
            self.assertIsNone(e.s["pending"])
            self.assertLess(e.s["balance"],realized) # same wallet, entry fee deducted
            self.assertGreater(e.s["balance"],100)
            self.assertEqual(len(e.s["trades"]),1)

    def test_handoff_requires_fresh_still_passing_signal(self):
        e=BaselineWatchlist();e.configure_watchlist(["BTC_USDT","ETH_USDT"])
        expected=T;btc=100;holding=False
        def fetch(sym,last,now):
            return [candle(expected,btc if sym=="BTC_USDT" else 10,400 if sym=="BTC_USDT" else 200)]
        def analyze(analyzer):
            f,checks,meta=feature_fixture(analyzer)
            if f and holding:f["side"]="HOLD"
            return f,checks,meta
        with patch.object(PaperEngine,"analyze",analyze):
            poll_watchlist(e,fetch,expected+900);e.pause(False)
            expected+=900;poll_watchlist(e,fetch,expected+900)
            expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertIsNotNone(e.s["position"])
            holding=True;btc=105;expected+=900;poll_watchlist(e,fetch,expected+900)
            self.assertIsNone(e.s["position"]);self.assertIsNone(e.s["pending"])
            self.assertEqual(len(e.s["trades"]),1)

    def test_skip_unavailable_and_stale_market(self):
        e=BaselineWatchlist();e.configure_watchlist(["BTC_USDT","INIT_USDT"])
        expected=T
        def fetch(sym,last,now):
            if sym=="INIT_USDT":return [candle(expected-900,10,1000)]
            return [candle(expected,100)] if last<expected else []
        with patch.object(PaperEngine,"analyze",feature_fixture):
            _,err=poll_watchlist(e,fetch,expected+900);self.assertIsNone(err)
            e.pause(False);expected+=900
            _,err=poll_watchlist(e,fetch,expected+900);self.assertIsNone(err)
            self.assertEqual(e.s["pending"]["symbol"],"BTC_USDT")
            self.assertEqual(e.s["scan_rows"][1]["signal"],"Unavailable")

    def test_catchup_not_opened_and_account_halt_global(self):
        e=BaselineWatchlist();e.configure_watchlist(["BTC_USDT","ETH_USDT"]);e.configure_risk(3,80)
        e.pause(False)
        with patch.object(PaperEngine,"analyze",feature_fixture):
            poll_watchlist(e,lambda *args:[candle(T),candle(T+900)],T+1800)
            self.assertIsNone(e.s["pending"])
            poll_watchlist(e,lambda *args:[candle(T+1800)],T+2700)
            self.assertIsNotNone(e.s["pending"])
            e.s["balance"]=80
            poll_watchlist(e,lambda *args:[candle(T+2700)],T+3600)
            self.assertTrue(e.s["account_halted"]);self.assertIsNone(e.s["position"])
            self.assertIsNone(e.s["pending"])
            poll_watchlist(e,lambda *args:[candle(T+3600)],T+4500)
            self.assertIsNone(e.s["pending"])

    def test_watchlist_validation_and_separate_persistence(self):
        for invalid in [[],["BTC_USDT"]*2,["../bad"],["A_USDT"],["BTCUSDT"],["C"+str(i)+"_USDT" for i in range(11)]]:
            with self.assertRaises(ValueError):validate_watchlist(invalid)
        with tempfile.TemporaryDirectory() as root:
            b=PhoneBot("coins",state_dir=root,scanner=True,strategy="multi")
            self.assertEqual(b.control("resume"),409)
            b.configure({"expected_id":"default","symbols":["BTC_USDT","ETH_USDT"]},True)
            b.configure({"expected_id":"default","reward_risk":3,"equity_floor":80,"acknowledge":False})
            b=PhoneBot("coins",state_dir=root,scanner=True,strategy="multi")
            self.assertEqual(b.status()["watchlist"],["BTC_USDT","ETH_USDT"])
            self.assertEqual(b.status()["rules"]["reward_risk"],3)
            self.assertEqual(b.status()["rules"]["equity_floor"],80)
            other=PhoneBot("coins",state_dir=root,strategy="multi")
            self.assertNotEqual(b.state,other.state)
            self.assertIsNone(other.engine.r.equity_floor)

    def test_multi_watchlist_uses_closed_five_minute_candles(self):
        e=MultiWatchlist();e.configure_watchlist(["BTC_USDT","ETH_USDT"])
        bars=[candle(T+i*300) for i in range(384)]
        n,err=poll_watchlist(e,lambda *args:bars,T+384*300)
        self.assertIsNone(err);self.assertEqual(n,768)
        self.assertEqual(e.status()["bar_seconds"],300)
        self.assertEqual(e.status()["analysis_log"][0]["timeframes"]["hour_bars"],32)
        self.assertIsNone(e.s["pending"])

class SettingsAPITests(unittest.TestCase):
    def test_phone_authenticated_settings_and_latch(self):
        import base64, http.client, threading
        with tempfile.TemporaryDirectory() as root:
            b=PhoneBot("coins",state_dir=root,scanner=True)
            server=make_server(b,"test-password-123456",0)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            auth={"Authorization":"Basic "+base64.b64encode(b"owner:test-password-123456").decode()}
            headers={**auth,"X-Bot-Action":"1","Content-Type":"application/json"}
            def post(path,data=None,h=None):
                conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                try:
                    conn.request("POST",path,json.dumps(data) if data is not None else None,h or {})
                    r=conn.getresponse();r.read();return r.status
                finally:conn.close()
            try:
                risk={"expected_id":"default","reward_risk":3,"equity_floor":80,"acknowledge":False}
                self.assertEqual(post("/api/paper/risk",risk),401)
                self.assertEqual(post("/api/paper/risk",risk,auth),403)
                self.assertEqual(post("/api/paper/risk",risk,{**headers,"Origin":"https://bad.invalid"}),403)
                self.assertEqual(post("/api/paper/risk",{**risk,"expected_id":"stale"},headers),409)
                self.assertEqual(post("/api/paper/risk",risk,headers),200)
                self.assertEqual(post("/api/paper/watchlist",{"expected_id":"default","symbols":["BTC_USDT","ETH_USDT"]},headers),200)
                b.engine.halt_account();b.error=None;b.save()
                self.assertEqual(post("/api/control/resume",h=headers),409)
                self.assertEqual(post("/api/control/live",h=headers),403)
            finally:server.shutdown();server.server_close();thread.join()

    def test_windows_authenticated_settings(self):
        import importlib,os,sys
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{"DASHBOARD_PASSWORD":"test-password-123456","BOT_STATE_DIR":root,"MARKET_FEED":"coins","BOT_STRATEGY":"multi","BOT_SCANNER":"1","AI_REVIEW":"off"}):
            previous=sys.modules.pop("app",None)
            try:
                module=importlib.import_module("app")
                client=TestClient(module.app) # no lifespan worker/network in this API test
                auth=("owner","test-password-123456"); headers={"X-Bot-Action":"1"}
                risk={"expected_id":"default","reward_risk":3,"equity_floor":80,"acknowledge":False}
                self.assertEqual(client.post("/api/paper/risk",json=risk).status_code,401)
                self.assertEqual(client.post("/api/paper/risk",json=risk,auth=auth).status_code,403)
                self.assertEqual(client.post("/api/paper/risk",json=risk,auth=auth,headers=headers).status_code,200)
                self.assertEqual(client.post("/api/paper/watchlist",json={"expected_id":"default","symbols":["BTC_USDT","ETH_USDT"]},auth=auth,headers=headers).status_code,200)
                self.assertEqual(client.get("/api/status",auth=auth).json()["watchlist"],["BTC_USDT","ETH_USDT"])
                module.error=None;module.engine.halt_account()
                self.assertEqual(client.post("/api/control/resume",auth=auth,headers=headers).status_code,409)
            finally:
                sys.modules.pop("app",None)
                if previous is not None:sys.modules["app"]=previous

class CatalogTests(unittest.TestCase):
    def test_coins_spot_list_filters(self):
        from market import parse_coins_catalog
        def row(base,quote="USDT",status="TRADING"):
            return {"baseAsset":base,"quoteAsset":quote,"status":status,"symbol":base+quote}
        self.assertEqual(parse_coins_catalog({"symbols":[row("BTC"),row("ETH"),row("BTC"),
            row("STRK","PHP"),row("INIT",status="BREAK"),row("../bad")]}),["BTC_USDT","ETH_USDT"])
        with self.assertRaises(ValueError):parse_coins_catalog({})

    def test_mexc_perpetual_list_filters(self):
        from market import parse_mexc_catalog
        def row(symbol,**extra):
            return dict({"symbol":symbol,"state":0,"futureType":1,"quoteCoin":"USDT","settleCoin":"USDT"},**extra)
        self.assertEqual(parse_mexc_catalog([row("STRK_USDT"),row("INIT_USDT"),row("ZEC_USDT",state=4),
            row("BTC_USDT",futureType=2),row("ETH_USDT",isHidden=True)]),["INIT_USDT","STRK_USDT"])

    def test_phone_listing_failure_does_not_pause_healthy_candles(self):
        with tempfile.TemporaryDirectory() as root:
            b=PhoneBot("coins",state_dir=root,scanner=True)
            end=T+900
            with patch("phone.time.time",return_value=end), patch("phone.coins_candles",return_value=[candle(T)]), patch("market.list_public_markets",side_effect=OSError("fixture")):
                b.tick()
            self.assertIsNone(b.error)
            self.assertFalse(b.status()["market_catalog"]["verified"])
            self.assertEqual(b.control("resume"),200)

    def test_catalog_cache_failure_is_not_candle_failure(self):
        from market import MarketCatalog
        c=MarketCatalog("coins")
        self.assertFalse(c.status()["verified"])
        with patch("market.list_public_markets",return_value=["BTC_USDT","ETH_USDT"]) as fetch:
            c.refresh(T);c.refresh(T+299)
            self.assertEqual(fetch.call_count,1)
        self.assertTrue(c.status()["verified"])
        with patch("market.list_public_markets",side_effect=OSError("fixture")):
            c.refresh(T+300)
        self.assertFalse(c.status()["verified"])
        self.assertEqual(c.status()["symbols"],["BTC_USDT","ETH_USDT"])
        self.assertIsNotNone(c.status()["error"])

if __name__=="__main__":unittest.main()
