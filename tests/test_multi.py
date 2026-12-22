from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch
import time, unittest, json
from random import Random

from engine import Candle, PaperEngine
from market import demo_candle, DEMO_START, parse_coins_candles, coins_candles
from multi import MultiTimeframeEngine, aggregate
from phone import PhoneBot

def five(i):
    return replace(demo_candle(i),time=DEMO_START+300*i)

class MultiTests(unittest.TestCase):
    def test_aggregate_complete_only(self):
        from dataclasses import asdict
        bars=[asdict(five(i)) for i in range(12)]
        self.assertEqual(len(aggregate(bars[:2],900)),0)
        self.assertEqual(len(aggregate(bars[:3],900)),1)
        self.assertEqual(len(aggregate(bars[:11],3600)),0)
        self.assertEqual(len(aggregate(bars,3600)),1)
        block=aggregate(bars,3600)[0]
        self.assertEqual(block['open'],bars[0]['open'])
        self.assertEqual(block['close'],bars[-1]['close'])
        self.assertEqual(block['volume'],sum(b['volume'] for b in bars))
        self.assertEqual(aggregate(bars[:6]+bars[7:],3600),[])
    def test_warmup_and_candle_alignment(self):
        m=MultiTimeframeEngine();m.pause(False)
        for i in range(383):m.process(five(i),allow_entries=False)
        self.assertIsNone(m.s['analysis_log'][-1]['indicators'])
        m.process(five(383),allow_entries=False)
        a=m.s['analysis_log'][-1]
        self.assertIsNotNone(a['indicators'])
        self.assertEqual(a['timeframes']['hour']['time']+3600,five(383).time+300)
        self.assertEqual(a['timeframes']['setup']['time']+900,five(383).time+300)
    def test_separate_balance_and_warmup_fetch(self):
        with TemporaryDirectory() as root:
            base=PhoneBot("coins",state_dir=root)
            multi=PhoneBot("coins",state_dir=root,strategy="multi")
            self.assertNotEqual(base.state,multi.state)
            self.assertEqual(multi.status()["bar_seconds"],300)
            now=int(time.time())
            end=now//300*300
            bars=[replace(five(i),time=end-(720-i)*300) for i in range(720)]
            with patch("phone.coins_candles",return_value=bars) as fetch:
                multi.tick()
            fetch.assert_called_once_with("BTC_USDT",0,interval="5m")
            self.assertEqual(multi.status()["trade_count"],0)
            self.assertEqual(multi.status()["equity"],100)
            self.assertTrue(multi.status()["paused"])
            self.assertIsNone(multi.status()["error"])
            self.assertEqual(multi.status()['activity']['successes'],1)
            self.assertEqual(base.status()["history"],[])
    def test_next_five_minute_bar_and_protection(self):
        m=MultiTimeframeEngine();m.s.update(last_time=DEMO_START,paused=False,pending={"side":"LONG","price":100,"atr":1,"time":DEMO_START})
        m.process(Candle(DEMO_START+300,100,105,95,100,100))
        self.assertEqual(m.s["trades"][0]["reason"],"Stop loss")
        self.assertLess(m.s["trades"][0]["pnl"],0)
        self.assertGreaterEqual(m.s["trades"][0]["pnl"],-1.000001)
    def test_no_duplicate_setup_and_trades(self):
        m=MultiTimeframeEngine();m.pause(False)
        queued=[]
        rng=Random(42); price=100
        for i in range(1600):
            opening=price; price=opening*(1+rng.gauss(.0001,.0025))
            bar=Candle(DEMO_START+300*i,opening,max(opening,price)*1.001,min(opening,price)*.999,price,1000)
            was=m.s["multi_consumed_setup"]
            m.process(bar)
            f=m.s["analysis_log"][-1]
            if f["indicators"]:
                expected="LONG" if all(x["long"] for x in f["checks"]) else "SHORT" if all(x["short"] for x in f["checks"]) else "HOLD"
                self.assertEqual(f["signal"],expected)
            if m.s["multi_consumed_setup"]!=was:
                queued.append(m.s["multi_consumed_setup"])
                self.assertTrue(m.s["pending"])
        self.assertGreater(len(queued),0)
        self.assertEqual(len(set(queued)),len(queued))
        self.assertGreater(len(m.s["trades"]),0)
        self.assertEqual(MultiTimeframeEngine(state=json.loads(json.dumps(m.s))).status(),m.status())
    def test_5m_public_parse(self):
        t=DEMO_START
        row=lambda t:[t*1000,"100","102","99","101","4",(t+300)*1000-1]
        self.assertEqual(len(parse_coins_candles([row(t),row(t+300)],t+301,300)),1)
        with self.assertRaises(ValueError):parse_coins_candles([row(t)],t+301,900)
        from io import BytesIO
        with patch("market.urlopen") as access:
            access.return_value.__enter__.return_value=BytesIO(json.dumps([row(t)]).encode())
            bars=coins_candles("BTC_USDT",now=t+301,interval="5m")
            self.assertEqual(len(bars),1)
            url=access.call_args.args[0].full_url
            self.assertIn("interval=5m",url)
    def test_invalid_multi_on_other_feed(self):
        with TemporaryDirectory() as root:
            for feed in ("demo","mexc"):
                with self.assertRaises(ValueError):
                    PhoneBot(feed,state_dir=root,strategy="multi")
