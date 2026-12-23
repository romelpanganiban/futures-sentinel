"""Two-position paper wallet regression fixtures, no network or real orders."""
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from engine import Rules
from multi import MultiTimeframeEngine
from phone import PhoneBot
from paper_accounts import AccountError
from paper_alerts import is_alert
from portfolio import MexcPortfolioEngine, MexcPortfolioRunner
from mexc_smart import parse_depth, MexcSmartEngine
from test_mexc_smart import T, SPEC, SYMS, book, signal, passing, FixtureMarket


class PortfolioTests(unittest.TestCase):
    def engine(self, floor=80):
        e=MexcPortfolioEngine(Rules())
        e.configure_risk(2,floor,False,max_positions=2)
        e.pause(False)
        return e

    def quote(self,e,symbol,t,bid=100,ask=100.01,size=10000,ready=True):
        return e.on_quote(parse_depth(book(t,bid,ask,size),symbol,SPEC,t),t,ready)

    def open(self,e,symbol,t,side="LONG"):
        f=signal(T-300,side)
        self.assertTrue(e.queue(symbol,f,T-300,[],t-1))
        self.assertTrue(self.quote(e,symbol,t))
        self.assertIn(symbol,e.positions)

    def two(self,floor=80):
        e=self.engine(floor)
        self.open(e,SYMS[0],T+2)
        self.open(e,SYMS[1],T+4,"SHORT")
        return e

    def test_default_and_validation(self):
        e=MexcPortfolioEngine()
        self.assertEqual(e.status()["portfolio"]["max_positions"],1)
        for limit in (0,3,True,"2",None):
            with self.assertRaises(ValueError):e.configure_risk(2,80,False,max_positions=limit)
        with self.assertRaises(ValueError):e.configure_risk(2,None,False,max_positions=2)
        self.assertEqual(e.status()["portfolio"]["max_positions"],1)

    def test_shared_margin_risk_and_reuse_after_profit(self):
        e=self.two()
        self.assertLessEqual(e.used_margin(),e._basis()*.64)
        self.assertLessEqual(e.reserved_risk(),e._basis()*.02)
        self.assertTrue(all(p["margin"]<=32 and p["risk"]<=1 for p in e.positions.values()))
        self.assertAlmostEqual(e.s["balance"],100-sum(p["entry_fee"] for p in e.positions.values()))
        self.assertFalse(e.queue(SYMS[2],signal(T-300),T-300,[],T+5))
        p=e.positions[SYMS[0]]
        self.assertTrue(self.quote(e,SYMS[0],T+6,p["target"]+.01,p["target"]+.02))
        self.assertNotIn(SYMS[0],e.positions)
        self.assertGreater(e.s["trades"][0]["pnl"],0)
        self.assertFalse(e.queue(SYMS[1],signal(T-300),T-300,[],T+7))
        self.open(e,SYMS[2],T+8)
        self.assertEqual(len(e.positions),2)
        self.assertEqual(e.s["position"],next(iter(e.positions.values())))
        self.assertEqual(len(e.s["trades"]),1)

    def test_equity_floor_latches_all_exits_even_if_price_recovers(self):
        e=self.two()
        self.quote(e,SYMS[0],T+6,5,5.01,size=1)
        self.assertTrue(e.s["account_halted"])
        self.assertEqual(len(e.positions),2)
        self.assertTrue(all(p["exit_requested"]=="Account equity floor" for p in e.positions.values()))
        self.assertIsNone(e.s["pending"])
        # A rebound cannot cancel an already latched account exit.
        self.quote(e,SYMS[1],T+8)
        self.assertEqual(len(e.positions),1)
        self.quote(e,SYMS[0],T+10)
        self.assertFalse(e.positions)
        self.assertTrue(e.s["account_halted"])
        self.assertTrue(all("Account equity floor" in t["reason"] for t in e.s["trades"]))
        with self.assertRaises(ValueError):e.pause(False)

    def test_individual_stop_low_liquidity_and_symbol_specific_alerts(self):
        e=self.two()
        p=e.positions[SYMS[1]]
        self.quote(e,SYMS[1],T+6,p["stop"],p["stop"]+.01,size=1)
        self.assertTrue(e.s["paused"])
        self.assertIn("Stop loss",p["exit_requested"])
        self.quote(e,SYMS[1],T+8)
        self.assertIn(SYMS[0],e.positions)
        self.assertNotIn(SYMS[1],e.positions)
        self.assertEqual(e.s["trades"][0]["symbol"],SYMS[1])
        self.assertEqual(e.s["events"][-1]["symbol"],SYMS[1])
        self.assertIn("Stop loss",e.s["trades"][0]["reason"])
        self.assertTrue(is_alert(e.s["events"][-1]["message"]))

    def test_stale_duplicate_wrong_symbol_and_restart(self):
        e=self.two()
        self.assertFalse(self.quote(e,SYMS[2],T+5))
        self.assertFalse(self.quote(e,SYMS[1],T+4))
        raw=json.loads(json.dumps(e.s))
        with self.assertRaises(TypeError):MexcSmartEngine(Rules(),json.loads(json.dumps(raw)))
        restored=MexcPortfolioEngine(Rules(),raw)
        restored.pause(True)
        self.assertEqual(len(restored.positions),2)
        self.assertAlmostEqual(restored.equity(),e.equity())
        self.assertIs(restored.s["position"],next(iter(restored.positions.values())))
        with self.assertRaises(ValueError):restored.configure_risk(2,80,False,max_positions=1)
        self.assertFalse(restored.allowed(T+30))

    def test_combined_daily_loss_cutoff(self):
        e=self.two()
        self.quote(e,SYMS[0],T+6,90,90.01)
        self.quote(e,SYMS[1],T+8,110,110.01)
        self.assertLess(e.equity(),97)
        self.assertTrue(e.s["paused"])
        self.assertFalse(e.s["account_halted"])
        self.assertFalse(e.allowed(T+10))

    def test_phone_account_edit_and_switch_guards(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            bot.configure(dict(expected_id="default",reward_risk=3,equity_floor=80,acknowledge=False,max_positions=2))
            self.assertEqual(bot.engine.s["portfolio_limit"],2)
            other=bot.create_account(dict(name="Other test",starting_balance=10))["id"]
            bot.engine.pause(False);self.open(bot.engine,SYMS[0],T+2)
            bot.engine.pause(True)
            with self.assertRaises(ValueError):
                bot.engine.configure_risk(2,80,max_positions=1)
            with self.assertRaises(AccountError):
                bot.select_account(dict(id=other,expected_id="default"))
            bot.save()
            restarted=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            self.assertIn(SYMS[0],restarted.engine.positions)
            self.assertTrue(restarted.engine.s["paused"])
            self.assertEqual(restarted.control("live"),403)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.t=T+1
        self.e=MexcPortfolioEngine()
        self.e.configure_risk(2,80,max_positions=2)
        self.market=FixtureMarket(lambda:self.t)
        self.r=MexcPortfolioRunner(threading.RLock(),lambda:self.e,lambda:None,market=self.market,clock=lambda:self.t)

    def test_scanner_enters_two_markets_and_rotates_quotes(self):
        with patch.object(MultiTimeframeEngine,"analyze",passing):
            self.r.scan();self.r._poll_once();self.t+=15;self.r.scan();self.r._poll_once()
            self.e.pause(False);self.t=T+305;self.r._poll_once();self.r.scan()
            first=self.e.s["pending"]["symbol"]
            self.t+=2;self.r._poll_once()
            self.assertIn(first,self.e.positions)
            self.r.scan()
            second=self.e.s["pending"]["symbol"]
            self.assertNotEqual(first,second)
            self.t+=2;self.r._poll_once()
            self.assertIn(second,self.e.positions)
            self.assertEqual(len(self.e.positions),2)
            self.r.scan();self.assertIsNone(self.e.s["pending"])
            self.market.calls.clear()
            self.t+=2;self.r._poll_once();self.t+=2;self.r._poll_once()
            self.assertEqual(set(self.market.calls),{first,second})
            self.assertTrue(self.r.status()["smart_scan"]["quote_fresh"])

    def test_failed_market_does_not_prevent_other_exit(self):
        self.r.scan();self.r._poll_once()
        self.e.pause(False)
        for symbol in SYMS[:2]:
            self.e.queue(symbol,signal(T-300),T-300,[],self.t)
            self.t+=2
            self.e.on_quote(parse_depth(book(self.t),symbol,SPEC,self.t),self.t,True)
            self.r.last_quote_ms[symbol]=self.t*1000
        self.assertEqual(len(self.e.positions),2)
        first,second=SYMS[:2]
        quote=self.market.quote
        p=self.e.positions[second]
        def fault(s,spec):
            if s==first:raise TimeoutError("fixture")
            self.market.next_book=book(self.t,p["target"]+.1,p["target"]+.11)
            return quote(s,spec)
        self.market.quote=fault
        self.t+=2;self.r._poll_once()
        self.assertTrue(self.e.s["paused"])
        self.t+=2;self.r._poll_once()
        self.assertNotIn(second,self.e.positions)
        self.assertIn(first,self.e.positions)
        self.assertTrue(self.e.s["paused"])


if __name__=="__main__":
    unittest.main()
