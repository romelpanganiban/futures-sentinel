import unittest, json, hmac, hashlib
from engine import PaperEngine, Candle, Rules
from market import demo_candle, parse_candles
from mexc_adapter import build_order, signed_preview, LiveExecutionLocked

T=1735689600
def bar(i,o,h,l,c):return Candle(T+i*900,o,h,l,c,100)
def pending(e,side):
    e.s["pending"]={"side":side,"price":100,"atr":1,"time":T}
    e.s["last_time"]=T
    e.s["paused"]=False

class BotTests(unittest.TestCase):
    def test_long_stop_target_same_bar_chooses_stop(self):
        e=PaperEngine();pending(e,"LONG");e.process(bar(1,100,105,95,100))
        self.assertEqual(e.s["trades"][0]["reason"],"Stop loss")
        self.assertGreaterEqual(e.s["trades"][0]["pnl"],-1.0000001)
        self.assertLess(e.s["trades"][0]["pnl"],0)
    def test_short_take_profit(self):
        e=PaperEngine();pending(e,"SHORT");e.process(bar(1,100,100.1,95,96))
        self.assertEqual(e.s["trades"][0]["reason"],"Take profit")
        self.assertGreater(e.s["trades"][0]["pnl"],0)
    def test_pause_keeps_protection(self):
        e=PaperEngine();pending(e,"LONG");e.process(bar(1,100,100.3,99.8,100.1))
        self.assertIsNotNone(e.s["position"]);e.pause()
        e.process(bar(2,100,100.1,96,97))
        self.assertIsNone(e.s["position"]);self.assertEqual(e.s["trades"][0]["reason"],"Stop loss")
    def test_gap_not_capped(self):
        e=PaperEngine();pending(e,"LONG");e.process(bar(1,100,100.3,99.8,100.1))
        e.process(bar(2,90,92,89,91))
        self.assertEqual(e.s["trades"][0]["reason"],"Stop gap")
        self.assertLess(e.s["trades"][0]["pnl"],-1)
    def test_daily_loss_blocks(self):
        e=PaperEngine();pending(e,"LONG")
        e.s.update(day="2025-01-01",day_start=100,day_pnl=-3)
        e.process(bar(1,100,102,99,101));self.assertIsNone(e.s["position"])
    def test_stale_pending_blocked(self):
        e=PaperEngine();pending(e,"LONG");e.process(bar(3,100,102,99,101))
        self.assertIsNone(e.s["position"])
    def test_invalid_duplicate(self):
        e=PaperEngine();self.assertTrue(e.process(demo_candle(0)))
        self.assertFalse(e.process(demo_candle(0)))
        with self.assertRaises(ValueError):e.process(bar(2,100,99,98,100))
    def test_limits(self):
        with self.assertRaises(ValueError):Rules(leverage=10)
    def test_review_veto_and_demo_replay(self):
        e=PaperEngine();e.pause(False);calls=[]
        for i in range(500):
            e.process(demo_candle(i),lambda f: calls.append(f) or False)
        self.assertGreater(len(calls),0);self.assertEqual(e.s["trades"],[])
    def test_synthetic_demo_and_resume(self):
        e=PaperEngine();e.pause(False)
        for i in range(400):e.process(demo_candle(i))
        self.assertGreater(len(e.s["trades"]),0)
        reloaded=PaperEngine(state=json.loads(json.dumps(e.s)))
        self.assertEqual(reloaded.status(),e.status())
    def test_parse_closed_only(self):
        data={"time":[T,T+900],"open":[10,10],"high":[11,11],"low":[9,9],"close":[10,10],"vol":[5,5]}
        self.assertEqual(len(parse_candles(data,T+901)),1)
    def test_live_is_locked(self):
        with self.assertRaises(RuntimeError):LiveExecutionLocked().submit()
    def test_order_preview(self):
        contract={"symbol":"BTC_USDT","state":0,"apiAllowed":True,"settleCoin":"USDT","futureType":1,
            "positionOpenType":3,"minLeverage":1,"maxLeverage":10,"countryConfigContractMaxLeverage":2,
            "contractSize":.0001,"volUnit":1,"priceUnit":.1,"minVol":1,"maxVol":1000}
        p=build_order("BTC_USDT","LONG",.00029,100000,99000.01,102000.08,contract,"order_test")
        self.assertEqual(p["vol"],2)
        self.assertAlmostEqual(p["stopLossPrice"],99000.1)
        self.assertEqual(p["openType"],1)
        body,h=signed_preview(p,"fakekey","fakesecret",123)
        self.assertEqual(h["Signature"],hmac.new(b"fakesecret",("fakekey123"+body).encode(),hashlib.sha256).hexdigest())
        with self.assertRaises(ValueError):build_order("BTC_USDT","LONG",.00001,100000,99000,102000,contract,"tiny")
        contract["countryConfigContractMaxLeverage"]=0
        with self.assertRaises(ValueError):build_order("BTC_USDT","LONG",.00029,100000,99000,102000,contract,"order_test")
if __name__=="__main__":unittest.main()
