"""Offline tests of opt-in flexible 5m entries and separate paper wallets."""
import json
import unittest
from copy import deepcopy

from chart_research import analyze_chart
from compare import PaperComparison
from comparison_alerts import ComparisonAlertWorker
from flexible_smc import analyze_flexible, gap_retest
from test_chart_research import history, features
import test_comparison as fixtures
from test_comparison_research import FakeClient
from test_mexc_smart import T, SYMS, book


def retest_history():
    h=history()
    h[-3].update(open=102,low=101.9,high=102.05,close=102)
    h[-2].update(open=102,low=101.95,high=102.35,close=102.25)
    h[-1].update(open=102.25,low=102.20,high=102.45,close=102.25)
    h.append(dict(time=T,open=102.25,low=102.12,high=102.35,close=102.30,volume=1000))
    return h


class FlexibleTests(unittest.TestCase):
    def setUp(self):
        self.t=fixtures.ComparisonTests("test_fresh_wallets_and_no_early_start")
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)
        t=self.t
        t.run=PaperComparison(t.path.with_name("flex.json"),market=t.market,clock=t.clock,flexible=True)
        t.a,t.b,t.c,t.d,t.e=t.run.engines.values()
        t.r=t.run.runner

    def row(self,side="HOLD"):
        t=self.t;h=retest_history()
        f={**features(),"price":102.30,"side":side,"setup_time":T}
        _,checks,meta=t.r._chart_analysis(t.a,SYMS[0],h,f,[],{},True,t.now)
        t.r.histories[SYMS[0]]=h
        t.r.rows[SYMS[0]]={"symbol":SYMS[0],"time":T,"fresh":True,
            "analysis":{"time":T,"indicators":f,"timeframes":meta,"checks":checks}}
        return h,f,meta

    def test_closed_retest_rules_both_directions(self):
        h=retest_history()[-4:]
        self.assertIsNotNone(gap_retest(h,.9)["long"])
        self.assertIsNone(gap_retest(h[:-1],.9)["long"])
        filled=deepcopy(h);filled[-1]["low"]=102.05
        self.assertIsNone(gap_retest(filled,.9)["long"])
        chase=deepcopy(h);chase[-1].update(high=103,close=103)
        self.assertIsNone(gap_retest(chase,.9)["long"])
        mirror=[{**b,"open":200-b["open"],"close":200-b["close"],
                 "high":200-b["low"],"low":200-b["high"]} for b in h]
        self.assertIsNotNone(gap_retest(mirror,.9)["short"])
        mirror[-1]["high"]=200-102.05
        self.assertIsNone(gap_retest(mirror,.9)["short"])

    def test_flexible_independent_of_baseline_and_optional_evidence(self):
        t=self.t;t.start()
        h,f,meta=self.row()
        self.assertEqual(meta["standalone_signal"],"HOLD")
        self.assertEqual(meta["flex_smc_signal"],"LONG")
        self.assertEqual(meta["flex_hybrid_signal"],"HOLD")
        self.assertFalse(any(c["long"] for c in meta["flexible"]["supporting"]))
        t.r._candidate(t.a,t.now)
        self.assertEqual([bool(e.s["pending"]) for e in t.run.engines.values()],
                         [False,False,False,True,False])
        plan=t.d.s["pending"]["entry_plan"]
        self.assertEqual(plan["bar_seconds"],300)
        self.assertEqual(len(plan["checks"]),4)
        self.assertTrue(plan["flags"]["5m FVG retest"])
        self.assertFalse(plan["flags"]["5m liquidity sweep"])
        self.assertFalse(plan["flags"]["5m order block nearby"])
        t.market.books[SYMS[0]]=book(t.now+1,102.24,102.25)
        t.advance_quote()
        self.assertIsNotNone(t.d.s["position"])
        self.assertTrue(t.run.plan_chart("flex_smc",SYMS[0],plan["signal_time"])["archived"])
        self.assertEqual(t.run.plan_chart("flex_smc",SYMS[0],plan["signal_time"])["bar_seconds"],300)
        self.assertEqual(t.run.chart(SYMS[0])["bar_seconds"],300)

    def test_hybrid_and_shared_quote_and_closed_results(self):
        t=self.t;t.start();_,_,meta=self.row("LONG")
        self.assertEqual(meta["flex_hybrid_signal"],"LONG")
        t.r._candidate(t.a,t.now)
        self.assertEqual([bool(e.s["pending"]) for e in t.run.engines.values()],
                         [True,False,False,True,True])
        t.market.books[SYMS[0]]=book(t.now+1,102.24,102.25)
        before=len(t.market.calls)
        t.advance_quote()
        self.assertEqual(len(t.market.calls),before+1)
        self.assertIsNotNone(t.e.s["position"])
        p=t.e.s["position"]
        t.market.books[SYMS[0]]=book(t.now+1,p["target"]+.01,p["target"]+.02)
        t.advance_quote()
        self.assertEqual([len(e.s["trades"]) for e in t.run.engines.values()],[1,0,0,1,1])
        status=t.run.status()
        self.assertEqual([w["checks"] for w in status["wallets"]],[9,6,15,4,13])
        self.assertTrue(any(c["label"]=="5m FVG retest" and c["result"]=="Pass" and c["trades"]==1
                            for c in status["wallets"][3]["breakdown"]["conditions"]))
        client=FakeClient();worker=ComparisonAlertWorker(t.run,client)
        for _ in range(30):worker.once()
        self.assertTrue(any("D · Flexible SMC" in msg for msg in client.sent))
        self.assertTrue(any("E · Flexible Hybrid" in msg for msg in client.sent))
        restored=PaperComparison(t.run.path,market=t.market,clock=t.clock)
        self.assertTrue(restored.flexible)
        self.assertEqual([w["trade_count"] for w in restored.status()["wallets"]],[1,0,0,1,1])
        self.assertTrue(all(e.s["paused"] for e in restored.engines.values()))

    def test_freshness_and_quote_rejection(self):
        t=self.t;t.start();h,f,_=self.row()
        f={**f,"side":"LONG"}
        self.assertFalse(t.d.queue(SYMS[0],f,T,h[:-1],t.now))
        self.assertFalse(t.e.queue(SYMS[0],{**f,"baseline_side":"HOLD"},T,h,t.now))
        gapped=h[:-3]+h[-2:]
        self.assertFalse(analyze_flexible(gapped,analyze_chart(h,f,2))["ready"])
        flat=deepcopy(h);flat[-1]["open"]=flat[-1]["close"]
        self.assertFalse(t.d.queue(SYMS[0],f,T,flat,t.now))
        t.r._candidate(t.a,t.now)
        t.market.books[SYMS[0]]=book(t.now+1,103,103.01)
        t.advance_quote()
        self.assertIsNone(t.d.s["position"])
        self.assertIsNone(t.d.s["pending"])
        self.assertTrue(any("retest price or target room no longer valid" in e["message"] for e in t.d.s["events"]))

    def test_layout_immutable(self):
        t=self.t
        old=t.path.read_bytes()
        with self.assertRaises(ValueError):
            PaperComparison(t.path,clock=t.clock,flexible=True)
        self.assertEqual(t.path.read_bytes(),old)
        with self.assertRaises(ValueError):
            PaperComparison(t.run.path,clock=t.clock,three_way=True)
        with self.assertRaises(ValueError):
            PaperComparison(t.run.path,clock=t.clock,flexible=True,enhanced=True)
        self.assertEqual(json.loads(t.run.path.read_text())["schema"],3)


if __name__=="__main__":
    unittest.main()
