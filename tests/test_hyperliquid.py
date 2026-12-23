"""Public perpetual data fixtures and paper-only integrations."""
import json, tempfile, os, sys, importlib, unittest
from io import BytesIO
from unittest.mock import patch
from pathlib import Path
from engine import Candle
from market import (hyperliquid_info,parse_hyperliquid_candles,hyperliquid_candles,
    parse_hyperliquid_catalog,parse_hyperliquid_reference,HyperliquidReference,MarketCatalog)
from phone import PhoneBot
from scanner import validate_watchlist
T=1735689600
COINS=("STRK","INIT","ZEC")
def row(coin,t,interval="5m",price=100):
    sec={"5m":300,"15m":900}[interval]
    return {"s":coin,"i":interval,"t":t*1000,"T":(t+sec)*1000-1,
            "o":str(price),"h":str(price*1.01),"l":str(price*.99),"c":str(price),"v":"100"}
def meta():
    return {"universe":[{"name":x,"maxLeverage":5} for x in COINS]+[{"name":"kPEPE","maxLeverage":5},{"name":"OLD","isDelisted":True}]}
def contexts():
    return [meta(),[{"markPx":"100.1","oraclePx":"99.9","funding":"0.00001"} for _ in meta()["universe"]]]
def fake_info(payload):
    if payload["type"]=="meta":return meta()
    if payload["type"]=="metaAndAssetCtxs":return contexts()
    if payload["type"]=="candleSnapshot":
        r=payload["req"];sec={"5m":300,"15m":900}[r["interval"]]
        prices={"STRK":.05,"INIT":.25,"ZEC":500,"BTC":50000}
        return [row(r["coin"],t,r["interval"],prices.get(r["coin"],1)) for t in range(r["startTime"]//1000,(r["endTime"]+1)//1000,sec)]
    raise AssertionError("Unexpected query")

class PerpDataTests(unittest.TestCase):
    def test_perpetual_symbols_and_listing(self):
        self.assertEqual(parse_hyperliquid_catalog(meta()),["INIT_PERP","STRK_PERP","ZEC_PERP","kPEPE_PERP"])
        self.assertEqual(validate_watchlist(["kPEPE_PERP","STRK_PERP"],"hyperliquid"),["kPEPE_PERP","STRK_PERP"])
        with self.assertRaises(ValueError):validate_watchlist(["STRK_USDT"],"hyperliquid")
        with self.assertRaises(ValueError):validate_watchlist(["STRK_PERP"],"coins")
        with patch("market.hyperliquid_info",return_value=meta()):
            catalog=MarketCatalog("hyperliquid");catalog.refresh()
            self.assertTrue(catalog.status()["verified"])
            self.assertIn("STRK_PERP",catalog.status()["symbols"])

    def test_closed_candles_and_wrong_symbol(self):
        data=[row("STRK",T),row("STRK",T+300)]
        self.assertEqual(len(parse_hyperliquid_candles(data,"STRK",T+301,"5m")),1)
        for bad in [{**data[0],"s":"INIT"},{**data[0],"i":"15m"},{**data[0],"T":0},{**data[0],"c":"NaN"},{**data[0],"l":"200"}]:
            with self.assertRaises(ValueError):parse_hyperliquid_candles([bad],"STRK",T+300,"5m")
        with self.assertRaises(ValueError):parse_hyperliquid_candles([data[0],data[0]],"STRK",T+300,"5m")

    def test_public_read_only_request_and_interval(self):
        with patch("market.urlopen") as access:
            access.return_value.__enter__.return_value=BytesIO(json.dumps(meta()).encode())
            self.assertEqual(hyperliquid_info({"type":"meta"}),meta())
            req=access.call_args.args[0]
            self.assertEqual(req.full_url,"https://api.hyperliquid.xyz/info")
            self.assertEqual(req.get_method(),"POST")
            self.assertEqual(json.loads(req.data),{"type":"meta"})
        with self.assertRaises(ValueError):hyperliquid_info({"type":"order"})
        with patch("market.hyperliquid_info",side_effect=fake_info) as info:
            bars=hyperliquid_candles("STRK_PERP",now=T+300,interval="5m")
            self.assertEqual(len(bars),720)
            self.assertEqual(bars[-1].time,T)
            self.assertEqual(info.call_args.args[0]["req"]["coin"],"STRK")
            self.assertEqual(info.call_args.args[0]["req"]["endTime"],(T+300)*1000-1)
            self.assertEqual(hyperliquid_candles("STRK_PERP",last=T,now=T+300,interval="5m"),[])
            self.assertEqual(len(hyperliquid_candles("INIT_PERP",now=T+900)),85)
            with self.assertRaises(ValueError):hyperliquid_candles("STRK_USDT")
        with patch("market.hyperliquid_info",return_value=[]):
            with self.assertRaises(RuntimeError):hyperliquid_candles("ZEC_PERP",now=T+300,interval="5m")
        with self.assertRaises(RuntimeError):hyperliquid_candles("ZEC_PERP",last=T,now=T+300*982,interval="5m")

    def test_reference_is_display_only_and_fails_stale(self):
        data=parse_hyperliquid_reference(contexts())
        self.assertEqual(data["STRK_PERP"]["funding"],.00001)
        self.assertNotIn("OLD_PERP",data)
        with self.assertRaises(ValueError):parse_hyperliquid_reference([meta(),[]])
        ref=HyperliquidReference()
        with patch("market.hyperliquid_info",return_value=contexts()),patch("market.time.time",return_value=T):
            ref.refresh();out=ref.status(["STRK_PERP"])
            self.assertTrue(out["fresh"]);self.assertEqual(out["markets"]["STRK_PERP"]["mark"],100.1)
            self.assertFalse(out["funding_in_pnl"]);self.assertFalse(out["mark_triggers_stops"])
        with patch("market.time.time",return_value=T+121):self.assertFalse(ref.status(["STRK_PERP"])["fresh"])
        with patch("market.hyperliquid_info",side_effect=OSError("fixture")),patch("market.time.time",return_value=T+180):
            ref.refresh();out=ref.status(["STRK_PERP"])
            self.assertFalse(out["fresh"]);self.assertEqual(out["markets"],{})

class PerpRunnerTests(unittest.TestCase):
    def test_phone_scanner_futures_only_and_separate_wallet(self):
        with tempfile.TemporaryDirectory() as root:
            prior=PhoneBot("coins",state_dir=root,strategy="multi",scanner=True)
            prior.configure({"expected_id":"default","reward_risk":3,"equity_floor":80,"acknowledge":False})
            bot=PhoneBot("hyperliquid",state_dir=root,strategy="multi",scanner=True)
            self.assertNotEqual(bot.state,prior.state)
            self.assertEqual(bot.status()["watchlist"],["STRK_PERP","INIT_PERP","ZEC_PERP"])
            self.assertEqual(bot.status()["wallet_currency"],"USDC")
            self.assertEqual(bot.control("resume"),409)
            with patch("market.hyperliquid_info",side_effect=fake_info),patch("phone.time.time",return_value=T+720*300),patch("phone.coins_candles",side_effect=AssertionError("spot fallback forbidden")),patch("phone.mexc_candles",side_effect=AssertionError("wrong feed")):
                bot.tick()
                state=bot.status()
            self.assertIsNone(state["error"])
            self.assertEqual(len(state["scan_rows"]),3)
            self.assertEqual(state["activity"]["successes"],1)
            self.assertEqual(state["market_details"]["STRK_PERP"]["candle"]["close"],.05)
            self.assertEqual(state["market_details"]["INIT_PERP"]["candle"]["close"],.25)
            self.assertEqual(state["market_details"]["ZEC_PERP"]["candle"]["close"],500)
            self.assertTrue(state["perpetual_reference"]["fresh"])
            self.assertEqual(state["equity"],100)
            self.assertEqual(state["trade_count"],0)
            self.assertIsNone(state["rules"]["equity_floor"])
            self.assertEqual(prior.status()["rules"]["equity_floor"],80)
            self.assertEqual(bot.control("resume"),200)
            self.assertEqual(bot.control("live"),403)
            reloaded=PhoneBot("hyperliquid",state_dir=root,strategy="multi",scanner=True)
            self.assertTrue(reloaded.status()["paused"])
            self.assertEqual(reloaded.status()["watchlist"],state["watchlist"])
            self.assertEqual(reloaded.status()["wallet_currency"],"USDC")

    def test_single_mode_no_spot_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("hyperliquid","STRK_PERP",state_dir=root)
            with patch("market.hyperliquid_info",side_effect=fake_info),patch("phone.time.time",return_value=T+900),patch("phone.coins_candles",side_effect=AssertionError("spot fallback forbidden")):
                bot.tick()
            self.assertIsNone(bot.error)
            self.assertEqual(bot.status()["symbol"],"STRK_PERP")
            self.assertEqual(bot.status()["history"][-1]["close"],.05)
            self.assertEqual(bot.status()["bar_seconds"],900)

    def test_windows_hyperliquid_scanner(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{"DASHBOARD_PASSWORD":"test-password-123456","BOT_STATE_DIR":root,"MARKET_FEED":"hyperliquid","BOT_STRATEGY":"multi","BOT_SCANNER":"1","AI_REVIEW":"off"}):
            previous=sys.modules.pop("app",None)
            try:
                app=importlib.import_module("app")
                with patch("market.hyperliquid_info",side_effect=fake_info),patch("app.time.time",return_value=T+720*300),patch("app.coins_candles",side_effect=AssertionError("spot fallback forbidden")):
                    self.assertIsNone(app.tick())
                    client=TestClient(app.app)
                    state=client.get("/api/status",auth=("owner","test-password-123456")).json()
                self.assertEqual(state["feed"],"hyperliquid");self.assertEqual(state["wallet_currency"],"USDC")
                self.assertEqual(len(state["scan_rows"]),3)
                self.assertFalse(state["live_enabled"])
            finally:
                sys.modules.pop("app",None)
                if previous is not None:sys.modules["app"]=previous

if __name__=="__main__":unittest.main()
