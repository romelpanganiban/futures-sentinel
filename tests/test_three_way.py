"""Offline three-wallet experiment. No real orders or network calls."""
import json
import unittest
from copy import deepcopy

from compare import PaperComparison
from comparison_alerts import ComparisonAlertWorker
import test_comparison as fixtures
from test_comparison_research import enhanced_history, FakeClient
from test_mexc_smart import T, SYMS, book


class ThreeWayTests(unittest.TestCase):
    def setUp(self):
        self.t=fixtures.ComparisonTests("test_fresh_wallets_and_no_early_start")
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)
        t=self.t
        t.run=PaperComparison(t.path.with_name("three.json"),market=t.market,clock=t.clock,three_way=True)
        t.a,t.b,t.c=t.run.engines.values()
        t.r=t.run.runner

    def row(self, side="LONG"):
        t=self.t
        h,f=enhanced_history()
        h.append(dict(time=T,open=100.6,close=100.7,high=100.8,low=100.4,volume=1000))
        f.update(price=100.7,side=side,setup_time=T)
        _,checks,meta=t.r._chart_analysis(t.a,SYMS[0],h,f,[],{},True,t.now)
        t.r.histories[SYMS[0]]=h
        t.r.rows[SYMS[0]]={"symbol":SYMS[0],"time":T,"fresh":True,
            "analysis":{"time":T,"indicators":f,"timeframes":meta,"checks":checks}}
        return h,f,meta

    def test_smc_independent_and_hybrid_requires_consensus(self):
        t=self.t;t.start()
        _,_,meta=self.row("HOLD")
        self.assertEqual(meta["standalone_signal"],"LONG")
        self.assertEqual(meta["hybrid_signal"],"HOLD")
        t.r._candidate(t.a,t.now)
        self.assertIsNone(t.a.s["pending"])
        self.assertIsNone(t.c.s["pending"])
        plan=t.b.s["pending"]["entry_plan"]
        self.assertEqual(plan["strategy"],"smc")
        self.assertEqual(len(plan["checks"]),6)
        self.assertTrue(all(plan["flags"].values()))
        self.assertTrue(all(check["long"] for check in plan["checks"]))
        t.advance_quote()
        self.assertIsNotNone(t.b.s["position"])
        self.assertIsNone(t.a.s["position"])
        self.assertIsNone(t.c.s["position"])

    def test_three_wallets_share_quote_with_separate_results_and_restart(self):
        t=self.t;t.start()
        _,_,meta=self.row()
        self.assertEqual(meta["hybrid_signal"],"LONG")
        t.r._candidate(t.a,t.now)
        self.assertTrue(all(e.s["pending"] for e in t.run.engines.values()))
        self.assertEqual(t.c.s["pending"]["entry_plan"]["strategy"],"hybrid")
        n=len(t.market.calls)
        t.advance_quote()
        self.assertEqual(len(t.market.calls),n+1)
        self.assertTrue(all(e.s["position"] for e in t.run.engines.values()))
        p=t.c.s["position"]
        t.market.books[SYMS[0]]=book(t.now+1,p["target"]+.01,p["target"]+.02)
        t.advance_quote()
        self.assertTrue(all(len(e.s["trades"])==1 for e in t.run.engines.values()))
        status=t.run.status()
        self.assertEqual([w["id"] for w in status["wallets"]],["baseline","smc","hybrid"])
        self.assertEqual([w["win_rate"] for w in status["wallets"]],[100]*3)
        plan=status["wallets"][2]["trades"][0]["entry_plan"]
        self.assertTrue(t.run.plan_chart("hybrid",SYMS[0],plan["signal_time"])["archived"])
        client=FakeClient();worker=ComparisonAlertWorker(t.run,client)
        for _ in range(30):worker.once()
        self.assertTrue(any("C · Hybrid" in msg for msg in client.sent))
        restored=PaperComparison(t.run.path,market=t.market,clock=t.clock)
        self.assertTrue(restored.three_way)
        self.assertEqual([w["trade_count"] for w in restored.status()["wallets"]],[1]*3)
        self.assertTrue(all(e.s["paused"] for e in restored.engines.values()))

    def test_saved_variant_immutable_and_invalid_gates_rejected(self):
        t=self.t;t.start()
        h,f,_=self.row()
        self.assertFalse(t.c.queue(SYMS[0],{**f,"baseline_side":"HOLD"},T,h,t.now))
        self.assertFalse(t.b.queue(SYMS[0],f,T,h[:-1],t.now))
        flat=deepcopy(h)
        flat[-1]["open"]=flat[-1]["close"]
        self.assertFalse(t.b.queue(SYMS[0],f,T,flat,t.now))
        with self.assertRaises(ValueError):
            PaperComparison(t.path,clock=t.clock,three_way=True)
        with self.assertRaises(ValueError):
            PaperComparison(t.run.path,clock=t.clock,enhanced=True)
        self.assertEqual(json.loads(t.path.read_text())["schema"],1)
        self.assertEqual(json.loads(t.run.path.read_text())["schema"],2)


if __name__=="__main__":
    unittest.main()
