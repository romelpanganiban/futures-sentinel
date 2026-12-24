"""Offline research, migration, plan attribution and Telegram queue fixtures."""
import json
import tempfile
import unittest
from pathlib import Path
from chart_extras import extra_analysis
from chart_research import analyze_chart
from compare import PaperComparison, ComparisonEngine
from comparison_alerts import ComparisonAlertWorker
from engine import Rules
from portfolio import MexcPortfolioEngine
from test_chart_research import history, features
from test_mexc_smart import T, SYMS, book
import test_comparison as fixtures
from trade_research import breakdown


def enhanced_history():
    h=history()
    for b in h[99:102]:b.update(open=99.9,close=99.6,high=100,low=98.0)
    for b in h[-3:]:b.update(open=100.6,close=100.6,high=100.8,low=100.2)
    return h,{**features(),"price":100.6,"atr":1.5}


class FakeClient:
    destination="fixture-destination"
    def __init__(self):self.sent=[]
    def send(self,text):self.sent.append(text);return True


class ResearchTests(unittest.TestCase):
    def test_confirmed_sweep_order_block_and_mirror(self):
        h,f=enhanced_history()
        a=extra_analysis(h,f)
        self.assertTrue(a["ready"])
        self.assertTrue(all(c["long"] for c in a["checks"]))
        self.assertEqual(a["sweeps"]["long"]["level"],98.2)
        self.assertEqual(a["blocks"]["long"]["lower"],98)
        self.assertEqual(analyze_chart(h,f,2)["experimental_signal"],"LONG")
        mirrored=[{**b,"open":200-b["open"],"close":200-b["close"],"high":200-b["low"],"low":200-b["high"]} for b in h]
        self.assertTrue(all(c["short"] for c in extra_analysis(mirrored,{**f,"side":"SHORT"})["checks"]))
        broken=h+[dict(time=T,open=98,close=97.9,high=98.2,low=97.8,volume=100)]
        a=extra_analysis(broken,f)
        self.assertIsNone(a["sweeps"]["long"])
        self.assertIsNone(a["blocks"]["long"])
        self.assertFalse(extra_analysis(h[:12],f)["ready"])
        self.assertFalse(extra_analysis(h[:40]+h[41:],f)["ready"])

    def test_enhanced_engine_rejects_classic_only_and_rechecks(self):
        e=ComparisonEngine(Rules(),enhanced=True)
        e.configure_risk(2,80,chart_mode="smc")
        e.pause(False)
        f=features()
        self.assertFalse(e.queue(SYMS[0],f,T-300,history(),T+1))
        h,f=enhanced_history()
        self.assertTrue(e.queue(SYMS[0],f,T-300,h,T+1))
        self.assertEqual(e.s["paper_risk"]["comparison_smc_schema"],1)
        with self.assertRaises(TypeError):MexcPortfolioEngine(state=e.s)

    def test_enhanced_runner_queues_only_enhanced_candidate(self):
        t=fixtures.ComparisonTests("test_fresh_wallets_and_no_early_start")
        t.setUp();self.addCleanup(t.doCleanups)
        t.run=PaperComparison(t.path.with_name("enhanced.json"),market=t.market,clock=t.clock,enhanced=True)
        t.a,t.b=t.run.engines.values();t.r=t.run.runner
        t.start();t.row(SYMS[0]);t.r._candidate(t.a,t.now)
        self.assertIsNotNone(t.a.s["pending"])
        self.assertIsNone(t.b.s["pending"])
        t.a.halt_account(int(t.now))
        h,f=enhanced_history()
        h.append(dict(time=T,open=100.6,close=100.6,high=100.8,low=100.4,volume=1000))
        f["setup_time"]=T
        _,checks,meta=t.r._chart_analysis(t.a,SYMS[1],h,f,[],{},True,t.now)
        self.assertEqual(meta["enhanced_signal"],"LONG")
        t.r.histories[SYMS[1]]=h
        t.r.rows[SYMS[1]]={"symbol":SYMS[1],"time":T,"fresh":True,
            "analysis":{"time":T,"indicators":f,"timeframes":meta,"checks":checks}}
        t.r._candidate(t.a,t.now)
        self.assertEqual(t.b.s["pending"]["symbol"],SYMS[1])
        self.assertEqual(t.b.s["pending"]["entry_plan"]["variant"],"enhanced")
        self.assertTrue(all(t.b.s["pending"]["entry_plan"]["flags"].values()))

    def test_classic_migration_preserves_history_and_enhanced_is_immutable(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"week1.json"
            r=PaperComparison(path,clock=lambda:T+1)
            d=json.loads(path.read_text())
            d["experiment"].pop("smc_variant")
            path.write_text(json.dumps(d))
            restored=PaperComparison(path,clock=lambda:T+1)
            self.assertFalse(restored.enhanced)
            with self.assertRaises(ValueError):PaperComparison(path,clock=lambda:T+1,enhanced=True)
            path2=Path(root)/"week2.json"
            new=PaperComparison(path2,clock=lambda:T+1,enhanced=True)
            self.assertTrue(new.engines["smc"].enhanced)
            self.assertEqual(new.status()["wallets"][1]["checks"],14)
            again=PaperComparison(path2,clock=lambda:T+1)
            self.assertTrue(again.enhanced)
            with self.assertRaises(ValueError):PaperComparison(path2,clock=lambda:T+1,enhanced=False)

    def test_closed_plan_attribution_chart_and_unknown(self):
        t=fixtures.ComparisonTests("test_same_signal_one_shared_quote_two_independent_fills_and_stats")
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.test_same_signal_one_shared_quote_two_independent_fills_and_stats()
        result=t.run.status()
        for w in result["wallets"]:
            trade=w["trades"][0]
            self.assertEqual(trade["entry_plan"]["flags"]["FVG nearby"],True)
            self.assertFalse(trade["entry_plan"]["flags"]["Order block nearby"])
            self.assertGreater(trade["target"],trade["entry"])
            self.assertLess(trade["stop"],trade["entry"])
            self.assertEqual(w["breakdown"]["recorded_plans"],1)
            self.assertEqual(w["breakdown"]["directions"][0]["win_rate"],100)
            self.assertEqual(w["breakdown"]["conditions"][0]["win_rate"],100)
        chart=t.run.chart(SYMS[0])
        self.assertGreater(len(chart["candles"]),30)
        self.assertIsNotNone(chart["chart"]["gaps"]["long"])
        plan=result["wallets"][0]["trades"][0]["entry_plan"]
        self.assertTrue(plan["chart_saved"])
        self.assertNotIn("candles",plan)
        archived=t.run.plan_chart("baseline",SYMS[0],plan["signal_time"])
        self.assertTrue(archived["archived"])
        self.assertLessEqual(archived["candles"][-1]["time"]+900,plan["signal_time"])
        self.assertGreater(archived["outcome"],0)
        with self.assertRaises(ValueError):t.run.chart("../secret")
        old=breakdown([{"side":"LONG","symbol":"BTC_USDT","pnl":1}])
        self.assertEqual(old["conditions"][2]["result"],"Unknown")
        self.assertEqual(old["conditions"][2]["trades"],1)
        self.assertIsNone(old["conditions"][0]["win_rate"])

    def test_outbound_alerts_two_accounts_daily_final_and_no_duplicate_reports(self):
        t=fixtures.ComparisonTests("test_same_signal_one_shared_quote_two_independent_fills_and_stats")
        t.setUp();self.addCleanup(t.doCleanups)
        client=FakeClient()
        worker=ComparisonAlertWorker(t.run,client)
        t.start();t.row(SYMS[0]);t.r._candidate(t.a,t.now);t.advance_quote()
        p=t.a.s["position"]
        t.market.books[SYMS[0]]=book(t.now+1,p["target"]+.01,p["target"]+.02)
        t.advance_quote()
        for _ in range(15):worker.once()
        self.assertTrue(any("A · RSI/EMA" in msg and "Entry " in msg for msg in client.sent))
        self.assertTrue(any("B · FVG/SMC" in msg and "Paper position closed:" in msg for msg in client.sent))
        t.now=t.run.meta["started_at"]+86400+1
        for _ in range(3):worker.once()
        daily=[m for m in client.sent if "Day 1 closed-trade" in m]
        self.assertEqual(len(daily),1)
        self.assertIn("A · RSI/EMA: 1 closed",daily[0])
        t.run.finish(t.now,"Fixture finish")
        for _ in range(10):worker.once()
        self.assertEqual(sum("Final comparison results" in m for m in client.sent),1)
        new=ComparisonAlertWorker(t.run,client)
        for _ in range(5):new.once()
        self.assertEqual(sum("Final comparison results" in m for m in client.sent),1)


if __name__=="__main__":unittest.main()
