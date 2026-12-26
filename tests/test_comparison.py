"""Offline, shared-feed parallel comparison fixtures. No real orders."""
import base64
import http.client
import json
import tempfile
import threading
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import socket
import ssl

from compare import PaperComparison, WEEK
from engine import Candle
from mexc_smart import Contract, parse_depth
from phone import make_server
from test_chart_research import history, features
from test_mexc_smart import T, SYMS, FixtureMarket, book, signal, passing, candles
from multi import MultiTimeframeEngine


class SmallMarket(FixtureMarket):
    def __init__(self, clock):
        super().__init__(clock)
        self.catalog_calls = 0
        self.fetch_calls = []
        self.books = {}
    def catalog(self):
        self.catalog_calls += 1
        universe, contracts = super().catalog()
        symbols = SYMS[:2]
        return {s:universe[s] for s in symbols}, {s:contracts[s] for s in symbols}
    def quote(self, symbol, spec):
        self.calls.append(symbol)
        data = self.books.get(symbol) or book(self.clock(),102.2,102.21)
        return parse_depth(data,symbol,spec,self.clock())


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"week1.json"
        self.now = T+1
        self.clock = lambda:self.now
        self.market = SmallMarket(self.clock)
        self.run = PaperComparison(self.path, market=self.market, clock=self.clock)
        self.a, self.b = self.run.engines.values()
        self.r = self.run.runner

    def ready(self):
        self.r.universe, self.r.contracts = self.market.catalog()
        self.r.meta_time = self.now
        self.r.last_success = self.now
        self.r._poll_once()
        self.assertIsNone(self.r.shared_error(self.now))

    def start(self):
        self.ready()
        self.assertEqual(self.run.control_result("resume")[0],200)
        self.assertEqual(self.run.meta["ends_at"],int(self.now)+WEEK)
        self.assertFalse(self.a.s["paused"])
        self.assertFalse(self.b.s["paused"])
        self.now = T+301
        self.r.meta_time = self.r.last_success = self.now
        self.r.last_depth_success = self.now

    def row(self, sym, confluence=True, side="LONG"):
        # Shift the deterministic closed candle pattern to the current candle.
        if confluence:
            # Preserve 15m bucket alignment while allowing a new current candle.
            stamp=int(self.now)//300*300-300
            h=history()
            if stamp==T:
                h=h+[{"time":T,"open":102.2,"high":102.4,"low":102.1,"close":102.2,"volume":1000}]
            f={**features(),"side":side}
        else:
            stamp=int(self.now)//300*300-300
            h=[asdict(Candle(t,100,101,99,100,1000)) for t in range(stamp-300*120,stamp+1,300)]
            f={**signal(stamp,side),"price":100}
        stamp=h[-1]["time"]
        f["setup_time"]=stamp//900*900
        _,checks,meta=self.r._chart_analysis(self.a,sym,h,f,[],{},True,self.now)
        self.r.histories[sym]=h
        self.r.rows[sym]={"symbol":sym,"time":stamp,"fresh":True,
                          "analysis":{"time":stamp,"indicators":f,"timeframes":meta,"checks":checks}}
        return f, h

    def advance_quote(self, seconds=1):
        self.now+=seconds
        self.r._poll_once()

    def test_fresh_wallets_and_no_early_start(self):
        s=self.run.status()
        self.assertFalse(s["live_enabled"])
        self.assertEqual([w["equity"] for w in s["wallets"]],[100,100])
        self.assertEqual([w["win_rate"] for w in s["wallets"]],[None,None])
        self.assertEqual(self.run.control_result("live")[0],403)
        self.assertEqual(self.run.control_result("resume")[0],409)
        self.start()
        self.assertEqual(self.a.r,self.b.r)
        self.assertEqual(self.a.s["chart_mode"],"baseline")
        self.assertEqual(self.b.s["chart_mode"],"smc")

    def test_actual_shared_scanner_fetches_each_symbol_once_per_batch(self):
        def fetch(symbol,last,now,interval="5m"):
            self.market.fetch_calls.append((symbol,last,now))
            return candles(symbol,last,now,interval)
        self.r.fetch=fetch
        with patch.object(MultiTimeframeEngine,"analyze",passing):
            self.run.tick()
            self.assertEqual(self.market.catalog_calls,1)
            self.assertCountEqual([c[0] for c in self.market.fetch_calls],SYMS[:2])
            self.assertEqual(self.run.control_result("resume")[0],409)
            self.r._poll_once()
            self.assertEqual(self.run.control_result("resume")[0],200)
            self.now=T+301
            self.r._poll_once()
            self.run.tick()
            self.assertEqual(len(self.market.fetch_calls),4)
            self.assertTrue(self.a.s["pending"])
            self.assertIsNone(self.b.s["pending"])
            self.assertEqual(self.r.chart_counts["baseline_long"],2)
            self.assertEqual(self.r.chart_counts["smc_long"],0)

    def test_same_signal_one_shared_quote_two_independent_fills_and_stats(self):
        self.start()
        f,h=self.row(SYMS[0])
        self.assertEqual(self.r.rows[SYMS[0]]["analysis"]["timeframes"]["chart_research"]["experimental_signal"],"LONG")
        self.r._candidate(self.a,self.now)
        self.assertIsNotNone(self.a.s["pending"])
        self.assertIsNotNone(self.b.s["pending"])
        before=len(self.market.calls)
        self.advance_quote()
        self.assertEqual(len(self.market.calls),before+1)
        self.assertEqual(self.a.s["position"]["entry"],self.b.s["position"]["entry"])
        self.assertEqual(self.a.s["position"]["qty"],self.b.s["position"]["qty"])
        self.assertIsNot(self.a.s["position"],self.b.s["position"])
        p=self.a.s["position"]
        self.market.books[SYMS[0]]=book(self.now+1,p["target"]+.01,p["target"]+.02)
        self.advance_quote()
        one,two=self.run.status()["wallets"]
        self.assertEqual((one["wins"],two["wins"]),(1,1))
        self.assertAlmostEqual(one["realized_pnl"],two["realized_pnl"])
        self.assertEqual(one["win_rate"],100)
        self.assertEqual(two["win_rate"],100)
        self.assertEqual(self.a.s["trades"][-1]["chart_mode"],"baseline")
        self.assertEqual(self.b.s["trades"][-1]["chart_mode"],"smc")

    def test_baseline_only_then_experimental_independent_when_a_halted(self):
        self.start()
        self.row(SYMS[0],False)
        self.r._candidate(self.a,self.now)
        self.assertIsNotNone(self.a.s["pending"])
        self.assertIsNone(self.b.s["pending"])
        self.a.halt_account(int(self.now))
        self.row(SYMS[1])
        self.r._candidate(self.a,self.now)
        self.assertIsNone(self.a.s["pending"])
        self.assertEqual(self.b.s["pending"]["symbol"],SYMS[1])
        self.advance_quote()
        self.assertIsNone(self.a.s["position"])
        self.assertIsNotNone(self.b.s["position"])

    def test_distinct_holdings_use_independent_spec_and_quotes(self):
        self.start()
        # A takes the larger-volume baseline-only setup; B takes the FVG setup.
        f,h=self.row(SYMS[0],False)
        self.r.rows[SYMS[0]]["analysis"]["indicators"]["volume_ratio"]=9
        self.row(SYMS[1])
        self.r.contracts[SYMS[1]]=Contract(.02,1.,1.,10000.)
        self.market.books[SYMS[0]]=book(self.now+1,100,100.01)
        self.r._candidate(self.a,self.now)
        self.advance_quote()
        self.advance_quote()
        self.assertEqual(self.a.s["position"]["symbol"],SYMS[0])
        self.assertEqual(self.b.s["position"]["symbol"],SYMS[1])
        self.assertFalse(self.a.s["paused"])
        self.assertFalse(self.b.s["paused"])
        loss=self.a.s["position"]["stop"]
        self.market.books[SYMS[0]]=book(self.now+1,loss-.01,loss)
        self.advance_quote()
        self.advance_quote()
        self.assertEqual(len(self.a.s["trades"]),1)
        self.assertLess(self.a.s["trades"][-1]["pnl"],0)
        self.assertEqual(self.run.status()["wallets"][0]["win_rate"],0)
        self.assertEqual(self.run.status()["wallets"][1]["win_rate"],None)
        target=self.b.s["position"]["target"]
        self.market.books[SYMS[1]]=book(self.now+1,target+.01,target+.02)
        self.advance_quote()
        one,two=self.run.status()["wallets"]
        self.assertEqual((one["win_rate"],two["win_rate"]),(0,100))
        self.assertLess(one["realized_pnl"],0)
        self.assertGreater(two["realized_pnl"],0)

    def test_end_cancels_pending_and_waits_for_valid_quote_and_restart(self):
        self.start()
        self.row(SYMS[0])
        self.r._candidate(self.a,self.now)
        self.advance_quote()
        self.assertTrue(self.a.s["position"] and self.b.s["position"])
        end=self.run.meta["ends_at"]
        self.now=end
        self.run.enforce_end(self.now)
        self.assertEqual(self.run.meta["stopped_at"],end)
        self.assertIsNone(self.run.meta["completed_at"])
        self.assertTrue(self.a.s["position"]["exit_requested"])
        self.assertTrue(self.b.s["position"]["exit_requested"])
        self.assertEqual(self.run.control_result("resume")[0],409)
        restored=PaperComparison(self.path,market=self.market,clock=self.clock)
        self.assertEqual(restored.meta["ends_at"],end)
        self.assertTrue(all(e.s["position"]["exit_requested"] for e in restored.engines.values()))
        restored.runner._poll_once()
        self.assertIsNotNone(restored.meta["completed_at"])
        self.assertTrue(all(not e.s["position"] for e in restored.engines.values()))
        self.assertTrue(all(len(e.s["trades"])==1 for e in restored.engines.values()))
        before=len(self.market.calls)
        restored.runner._poll_once()
        self.assertEqual(len(self.market.calls),before)

    def test_pending_cannot_fill_after_deadline_and_early_finish(self):
        self.start()
        self.row(SYMS[0]);self.r._candidate(self.a,self.now)
        self.assertTrue(self.a.s["pending"] and self.b.s["pending"])
        end=self.run.meta["ends_at"]
        self.now=end-10
        self.assertEqual(self.run.control_result("finish")[0],200)
        self.assertEqual(self.run.meta["stopped_at"],end-10)
        self.assertEqual(self.run.meta["completed_at"],end-10)
        self.assertTrue(all(not e.s["pending"] for e in self.run.engines.values()))
        self.r._poll_once()
        self.assertTrue(all(not e.s["position"] for e in self.run.engines.values()))
        self.assertEqual(self.run.control_result("resume")[0],409)

    def test_weekly_equity_series_survives_restart_without_duplicate_samples(self):
        self.start()
        self.assertEqual(len(self.run.samples["baseline"]),1)
        self.now=T+901
        self.r._poll_once()
        self.assertEqual(len(self.run.samples["baseline"]),2)
        self.assertEqual(len(self.run.samples["smc"]),2)
        self.r._poll_once()
        self.assertEqual(len(self.run.samples["baseline"]),2)
        restored=PaperComparison(self.path,market=self.market,clock=self.clock)
        self.assertEqual(restored.samples,self.run.samples)
        self.assertEqual(restored.status()["wallets"][0]["equity_curve"],self.run.samples["baseline"])

    def test_pause_and_restart_do_not_extend_deadline(self):
        self.start()
        end=self.run.meta["ends_at"]
        self.assertEqual(self.run.control_result("pause")[0],200)
        restored=PaperComparison(self.path,market=self.market,clock=self.clock)
        self.assertEqual(restored.meta["ends_at"],end)
        self.assertTrue(all(e.s["paused"] for e in restored.engines.values()))
        with self.assertRaises(ValueError):
            PaperComparison(self.path,reward_risk=3,clock=self.clock)
        restored.runner.universe,restored.runner.contracts=self.market.catalog()
        restored.runner.meta_time=restored.runner.last_success=self.now
        restored.runner._poll_once()
        self.assertEqual(restored.control_result("resume")[0],200)
        self.assertEqual(restored.meta["ends_at"],end)
        self.assertEqual(restored.runner.rows,{})

    def test_network_fault_freezes_both_and_storage_error(self):
        self.start()
        self.r._connection(False,"Fixture feed error")
        self.assertTrue(self.a.s["paused"] and self.b.s["paused"])
        self.assertEqual(self.run.control_result("resume")[0],409)
        self.ready()
        with patch("compare.atomic_json",side_effect=PermissionError("secret path")):
            code,result=self.run.control_result("resume")
        self.assertEqual(code,503)
        self.assertNotIn("secret path",result["error"])
        self.assertTrue(self.a.s["paused"] and self.b.s["paused"])

    def recover_data(self):
        # Network scanner must perform a new validated request; cached rows
        # alone must never make recovery pass.
        self.now+=1
        self.run.tick()
        for _ in range(4):
            self.advance_quote(2)

    def disrupt_quote(self,exc):
        with patch.object(self.market,"quote",side_effect=exc):
            self.r._poll_once()

    def test_five_wallet_reconnect_keeps_paused_and_halted_wallets_locked(self):
        self.run=PaperComparison(Path(self.tmp.name)/"flex.json",market=self.market,clock=self.clock,flexible=True)
        self.r=self.run.runner
        self.a,self.b,*_=self.run.engines.values()
        self.start()
        end=self.run.meta["ends_at"]
        self.b.pause(True)
        self.run.engines["hybrid"].halt_account(int(self.now))
        self.run.engines["flex_hybrid"].s["day_pnl"]=-3.1
        self.row(SYMS[0],False)
        self.r._candidate(self.a,self.now)
        self.assertIsNotNone(self.a.s["pending"])
        self.disrupt_quote(URLError(socket.gaierror(-3,"temporary DNS error")))
        self.assertTrue(self.run.status()["recovery"]["pending"])
        self.assertTrue(all(w.s["paused"] and not w.s["pending"] for w in self.run.engines.values()))
        for _ in range(4):
            self.advance_quote(2)
        self.assertTrue(self.r.recovery) # quotes alone are not enough
        self.recover_data()
        self.assertIsNone(self.r.recovery)
        self.assertFalse(self.a.s["paused"])
        self.assertFalse(self.run.engines["flex_smc"].s["paused"])
        self.assertTrue(self.b.s["paused"])
        self.assertTrue(self.run.engines["hybrid"].s["paused"])
        self.assertTrue(self.run.engines["flex_hybrid"].s["paused"])
        self.assertTrue(all(not w.s["position"] and not w.s["pending"] for w in self.run.engines.values()))
        self.assertTrue(all(not row["fresh"] for row in self.r.rows.values()))
        self.assertEqual(self.run.meta["ends_at"],end)

    def test_held_position_reconnect_still_observes_exit_and_continues(self):
        self.start()
        self.row(SYMS[0]);self.r._candidate(self.a,self.now);self.advance_quote()
        self.assertIsNotNone(self.a.s["position"])
        target=self.a.s["position"]["target"]
        self.disrupt_quote(TimeoutError())
        self.assertIsNotNone(self.a.s["position"])
        self.assertEqual(len(self.a.s["trades"]),0)
        self.market.books[SYMS[0]]=book(self.now+1,target+.01,target+.02)
        self.advance_quote()
        self.assertEqual(len(self.a.s["trades"]),1)
        self.assertIsNone(self.a.s["position"])
        self.market.books.clear()
        self.recover_data()
        self.assertFalse(self.a.s["paused"])
        self.assertFalse(self.b.s["paused"])

    def test_quote_rate_limit_respects_backoff_and_then_recovers(self):
        self.start()
        self.disrupt_quote(HTTPError("https://example.invalid",429,"limit",None,None))
        self.assertTrue(self.r.recovery)
        n=self.r.quote_checks
        self.advance_quote(30)
        self.assertEqual(self.r.quote_checks,n)
        self.advance_quote(31)
        self.recover_data()
        self.assertFalse(self.a.s["paused"])
        self.assertFalse(self.b.s["paused"])

    def test_scanner_network_fault_recovers_after_catalog_and_quotes(self):
        self.start()
        with patch.object(self.market,"catalog",side_effect=URLError(ConnectionResetError())):
            self.run.tick()
        self.assertTrue(self.r.recovery)
        self.now+=61
        self.recover_data()
        self.assertIsNone(self.r.recovery)
        self.assertFalse(self.a.s["paused"])

    def test_duplicate_quotes_cannot_count_toward_recovery(self):
        self.start()
        self.disrupt_quote(TimeoutError())
        self.now+=1
        self.run.tick()
        self.market.books[SYMS[0]]=book(self.now,102.2,102.21)
        self.r._poll_once()
        self.r._poll_once()
        self.r._poll_once()
        self.assertEqual(self.r.recovery["samples"],1)
        self.assertTrue(self.a.s["paused"])
        self.market.books.clear()
        self.advance_quote(2)
        self.advance_quote(2)
        self.assertFalse(self.a.s["paused"])

    def test_restart_during_outage_does_not_automatically_enable(self):
        self.start()
        self.disrupt_quote(TimeoutError())
        end=self.run.meta["ends_at"]
        restored=PaperComparison(self.path,market=self.market,clock=self.clock)
        self.assertIsNone(restored.runner.recovery)
        self.assertEqual(restored.meta["ends_at"],end)
        self.assertTrue(all(w.s["paused"] for w in restored.engines.values()))

    def test_recovery_does_not_override_insufficient_exit_liquidity(self):
        self.start()
        self.row(SYMS[0]);self.r._candidate(self.a,self.now);self.advance_quote()
        target=self.a.s["position"]["target"]
        self.disrupt_quote(TimeoutError())
        self.market.books[SYMS[0]]=book(self.now+1,target+.01,target+.02,size=1)
        self.advance_quote()
        self.assertIsNotNone(self.a.s["position"]["exit_requested"])
        self.assertTrue(self.a.s["paused"])
        self.market.books[SYMS[0]]=book(self.now+1,target+.01,target+.02)
        self.advance_quote()
        self.assertIsNone(self.a.s["position"])
        self.assertTrue(self.a.s["paused"])
        self.assertTrue(self.b.s["paused"])

    def test_manual_pause_cancels_pending_recovery(self):
        self.start()
        self.disrupt_quote(TimeoutError())
        self.assertTrue(self.r.recovery)
        self.assertEqual(self.run.control_result("pause")[0],200)
        self.recover_data()
        self.assertIsNone(self.r.recovery)
        self.assertTrue(self.a.s["paused"] and self.b.s["paused"])

    def test_access_denial_tls_invalid_response_cancel_recovery(self):
        for exc in (HTTPError("https://example.invalid",403,"denied",None,None),
                    URLError(ssl.SSLCertVerificationError("TLS")),ValueError("bad data")):
            with self.subTest(exc=type(exc).__name__):
                if self.run.meta["started_at"] is None:self.start()
                else:
                    self.ready()
                    self.assertEqual(self.run.control_result("resume")[0],200)
                self.disrupt_quote(TimeoutError())
                self.assertTrue(self.r.recovery)
                self.disrupt_quote(exc)
                self.assertIsNone(self.r.recovery)
                self.now+=61
                self.recover_data()
                self.assertTrue(self.a.s["paused"] and self.b.s["paused"])

    def test_reconnect_never_extends_deadline_or_resumes_completed_run(self):
        self.start()
        self.disrupt_quote(TimeoutError())
        end=self.run.meta["ends_at"]
        self.now=end
        self.r._poll_once()
        self.assertIsNone(self.r.recovery)
        self.assertEqual(self.run.meta["completed_at"],end)
        self.assertTrue(self.a.s["paused"] and self.b.s["paused"])

    def test_authenticated_comparison_dashboard_uses_separate_api(self):
        server=make_server(self.run,"local-test-password!",0,comparison=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        auth={"Authorization":"Basic "+base64.b64encode(b"owner:local-test-password!").decode()}
        def call(method,path,headers=None,body=None):
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
            try:
                conn.request(method,path,headers=headers or {},body=body)
                response=conn.getresponse();return response.status,response.read()
            finally:conn.close()
        try:
            self.assertEqual(call("GET","/api/status")[0],401)
            self.assertEqual(call("GET","/api/comparison/chart?symbol=BTC_USDT")[0],401)
            code,chart=call("GET","/api/comparison/chart?symbol=BTC_USDT",auth)
            self.assertEqual(code,200)
            self.assertEqual(json.loads(chart)["candles"],[])
            for period in (300,900,1800,3600,14400):
                code,body=call("GET",f"/api/comparison/chart?symbol=BTC_USDT&timeframe={period}",auth)
                self.assertEqual(code,200)
                self.assertEqual(json.loads(body)["bar_seconds"],period)
            for invalid in ("60","1h","", "300&timeframe=900","300&extra=1"):
                self.assertEqual(call("GET",f"/api/comparison/chart?symbol=BTC_USDT&timeframe={invalid}",auth)[0],400)
            self.assertEqual(call("GET","/api/comparison/chart?symbol=../secret",auth)[0],400)
            self.assertEqual(call("GET","/api/comparison/plan?account=smc&symbol=BTC_USDT&signal=1",auth)[0],400)
            code,page=call("GET","/",auth)
            self.assertEqual(code,200);self.assertIn(b"Strategy comparison",page)
            code,body=call("GET","/api/status",auth)
            self.assertEqual(code,200);self.assertEqual(len(json.loads(body)["wallets"]),2)
            self.assertEqual(call("POST","/api/control/resume",auth)[0],403)
            self.assertEqual(call("POST","/api/control/live",{**auth,"X-Bot-Action":"1"})[0],403)
            self.assertEqual(call("POST","/api/paper/accounts",{**auth,"X-Bot-Action":"1","Content-Type":"application/json"},b"{}")[0],404)
        finally:
            server.shutdown();server.server_close();thread.join()


if __name__=="__main__":
    unittest.main()
