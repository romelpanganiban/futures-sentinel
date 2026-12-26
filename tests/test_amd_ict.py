"""Offline sequence and seven-wallet integration tests; no live API."""
import json
import unittest
from copy import deepcopy

from amd_ict import analyze_amd_ict, entry_context, quote_valid
from chart_research import analyze_chart
from compare import PaperComparison
from comparison_alerts import ComparisonAlertWorker
from test_chart_research import history, features
import test_comparison as fixtures
from test_comparison_research import FakeClient
from test_mexc_smart import T, SYMS, book


def setup_history():
    values=[]
    for i in range(12):
        hi=[102.35,102.42,102.50,102.43,102.36,102.33][i%6]
        lo=[101.95,101.87,101.91,101.94,101.80,101.93][i%6]
        values.append((102.1,hi,lo,102.1))
    values.extend([(102.1,102.25,101.60,102.08),
                   (102.08,103.00,102.05,102.85),
                   (102.85,104.00,102.40,102.45),
                   (102.45,102.68,102.34,102.55)])
    return history()[:-15]+[dict(time=T-(len(values)-1-i)*300,open=o,high=hi,low=lo,close=c,volume=1000)
                             for i,(o,hi,lo,c) in enumerate(values)]


def mirrored(h):
    return [{**b,"open":200-b["open"],"close":200-b["close"],
             "high":200-b["low"],"low":200-b["high"]} for b in h]


def analysis(h):
    f={**features(),"price":h[-1]["close"],"side":"HOLD","setup_time":T}
    chart=analyze_chart(h,f,2)
    return f,chart,analyze_amd_ict(h,chart)


class AmdIctTests(unittest.TestCase):
    def setUp(self):
        self.t=fixtures.ComparisonTests("test_fresh_wallets_and_no_early_start")
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)
        t=self.t
        t.run=PaperComparison(t.path.with_name("amdict.json"),market=t.market,clock=t.clock,amd_ict=True)
        t.a,t.b,t.c,t.d,t.e,t.f,t.g=t.run.engines.values()
        t.r=t.run.runner

    def row(self,h=None):
        t=self.t
        h=h or setup_history()
        f,_,_=analysis(h)
        _,checks,meta=t.r._chart_analysis(t.a,SYMS[0],h,f,[],{},True,t.now)
        t.r.histories[SYMS[0]]=h
        t.r.rows[SYMS[0]]={"symbol":SYMS[0],"time":T,"fresh":True,
            "analysis":{"time":T,"indicators":f,"timeframes":meta,"checks":checks}}
        return h,f,meta

    def test_ordered_sequences_both_directions_and_no_future_bars(self):
        for side,h in [("LONG",setup_history()),("SHORT",mirrored(setup_history()))]:
            for end in range(len(h)-4,len(h)):
                self.assertTrue(all(m["signal"]=="HOLD" for m in analysis(h[:end])[2].values()))
            _,_,models=analysis(h)
            for mode,model in models.items():
                self.assertEqual(model["signal"],side,mode)
                s=model["setups"][side.lower()]
                self.assertLess(s["sweep"]["time"],s["displacement"]["time"])
                self.assertLessEqual(s["displacement"]["time"]+300,s["gap"]["formed"])
                self.assertLess(s["gap"]["formed"],s["gap"]["retest_time"])
                self.assertTrue(s["premium_discount"])
                self.assertTrue(all(c[side.lower()] for c in model["checks"]))
            self.assertTrue(models["amd"]["setups"][side.lower()]["accumulation"])
            self.assertFalse(models["ict"]["setups"][side.lower()]["ote"])

    def test_reject_full_gap_fill_invalid_sweep_wrong_half_and_missing_history(self):
        h=setup_history()
        for change in ({"low":102.25},{"low":101.6},{"high":103.0,"close":102.9}):
            bad=deepcopy(h);bad[-1].update(change)
            self.assertTrue(all(m["signal"]=="HOLD" for m in analysis(bad)[2].values()))
        # A lower expansion extreme puts the retest in premium without
        # invalidating the gap or directional rejection.
        bad=deepcopy(h);bad[-2]["high"]=103.2
        for m in analysis(bad)[2].values():
            self.assertEqual(m["signal"],"HOLD")
            self.assertTrue(m["setups"]["long"]["gap"])
            self.assertFalse(m["setups"]["long"]["premium_discount"])
        _,c,_=analysis(h)
        for bad in (h[-20:],h[:-3]+h[-2:]):
            self.assertTrue(all(not m["ready"] for m in analyze_amd_ict(bad,c).values()))

    def test_display_timeframes_keep_strategy_and_state_unchanged(self):
        t=self.t
        h,_,meta=self.row()
        original=t.run.path.read_bytes()
        calls=len(t.market.calls)
        cached=deepcopy(t.r.histories)
        for period in (300,900,1800,3600,14400):
            chart=t.run.chart(SYMS[0],period)
            self.assertEqual(chart["bar_seconds"],period)
            self.assertEqual(chart["amd_ict"],meta["amd_ict"])
            self.assertLessEqual(len(chart["candles"]),60)
            for bar in chart["candles"]:
                sources=[b for b in h if bar["time"]<=b["time"]<bar["time"]+period]
                self.assertEqual(len(sources),period//300)
                self.assertEqual(bar["high"],max(b["high"] for b in sources))
                self.assertEqual(bar["low"],min(b["low"] for b in sources))
                self.assertEqual(bar["close"],sources[-1]["close"])
            if chart["candles"]:
                end=chart["candles"][-1]["time"]+period
                self.assertLessEqual(end,h[-1]["time"]+300)
                for phase in chart["amd_distribution"].values():
                    self.assertLessEqual(phase["end"],end)
            else:
                self.assertFalse(chart["display_fresh"])
        chart=t.run.chart(SYMS[0],300)
        dist=chart["amd_distribution"]["long"]
        setup=meta["amd_ict"]["amd"]["setups"]["long"]
        self.assertEqual(dist["formed"],setup["displacement"]["time"])
        self.assertEqual(dist["end"],h[-1]["time"]+300)
        self.assertEqual(dist["upper"],max(b["high"] for b in h if b["time"]>=dist["formed"]))
        self.assertEqual(t.run.path.read_bytes(),original)
        self.assertEqual(len(t.market.calls),calls)
        self.assertEqual(t.r.histories,cached)
        for invalid in (60,0,True,"900"):
            with self.assertRaises(ValueError):t.run.chart(SYMS[0],invalid)

    def test_quote_guard_both_directions(self):
        for side,h in [("LONG",setup_history()),("SHORT",mirrored(setup_history()))]:
            _,c,models=analysis(h)
            for m in models.values():
                ctx=entry_context(m,side,c)
                self.assertTrue(quote_valid(ctx,side,h[-1]["close"],1,2))
                d=1 if side=="LONG" else -1
                self.assertFalse(quote_valid(ctx,side,h[-1]["close"]+d*1,1,2))
                self.assertFalse(quote_valid(ctx,side,h[-1]["close"]-d*1,1,2))
                self.assertFalse(quote_valid({**ctx,"opposing":h[-1]["close"]+d},side,h[-1]["close"],1,2))
                self.assertFalse(quote_valid(None,side,h[-1]["close"],1,2))

    def test_shared_signal_queue_fill_close_archived_and_restore(self):
        t=self.t;t.start()
        h,f,meta=self.row()
        self.assertEqual(meta["amd_ict"]["amd"]["signal"],"LONG")
        self.assertEqual(meta["amd_ict"]["ict"]["signal"],"LONG")
        self.assertFalse(t.f.queue(SYMS[0],{**f,"side":"LONG"},T,h[:-1],t.now))
        t.r._candidate(t.a,t.now)
        self.assertIsNone(t.a.s["pending"])
        for w in (t.f,t.g):
            p=w.s["pending"]
            self.assertTrue(p["entry_plan"]["amd_ict"])
            self.assertEqual(p["setup_time"],h[-4]["time"])
            self.assertEqual(p["entry_plan"]["bar_seconds"],300)
        t.market.books[SYMS[0]]=book(t.now+1,102.44,102.45)
        before=len(t.market.calls)
        t.advance_quote()
        self.assertEqual(len(t.market.calls),before+1)
        for w in (t.f,t.g):
            self.assertIsNotNone(w.s["position"])
            self.assertEqual(w.s["position"]["entry_plan"]["variant"],"amd-ict-v1")
        target=t.f.s["position"]["target"]
        t.market.books[SYMS[0]]=book(t.now+1,target+.01,target+.02)
        t.advance_quote()
        status=t.run.status()
        self.assertEqual([w["id"] for w in status["wallets"]],["baseline","smc","hybrid","flex_smc","flex_hybrid","amd","ict"])
        self.assertEqual([w["checks"] for w in status["wallets"]],[9,6,15,4,13,8,7])
        self.assertFalse(status["live_enabled"])
        for w in status["wallets"][-2:]:
            self.assertEqual(w["trade_count"],1)
            self.assertEqual(w["win_rate"],100)
            self.assertTrue(any(c["label"].startswith(w["id"].upper()) and c["result"]=="Pass" and c["trades"]==1 for c in w["breakdown"]["conditions"]))
            p=w["trades"][0]["entry_plan"]
            self.assertTrue(t.run.plan_chart(w["id"],SYMS[0],p["signal_time"])["amd_ict"])
        self.assertTrue(t.run.chart(SYMS[0])["amd_ict"])
        self.assertEqual(t.run.status()["scan"]["research_signals"],{"amd":1,"ict":1})
        client=FakeClient();worker=ComparisonAlertWorker(t.run,client)
        for _ in range(40):worker.once()
        self.assertTrue(any("F · AMD" in msg for msg in client.sent))
        self.assertTrue(any("G · ICT" in msg for msg in client.sent))
        restored=PaperComparison(t.run.path,market=t.market,clock=t.clock)
        self.assertTrue(restored.amd_ict)
        self.assertEqual([w["trade_count"] for w in restored.status()["wallets"][-2:]],[1,1])

    def test_quote_moved_outside_entry_zone(self):
        t=self.t;t.start();self.row();t.r._candidate(t.a,t.now)
        t.market.books[SYMS[0]]=book(t.now+1,103,103.01)
        t.advance_quote()
        for w in (t.f,t.g):
            self.assertIsNone(w.s["position"])
            self.assertIsNone(w.s["pending"])
            self.assertTrue(any("entry zone or target room" in e["message"] for e in w.s["events"]))

    def test_layout_immutable(self):
        t=self.t
        old=t.path.read_bytes()
        with self.assertRaises(ValueError):
            PaperComparison(t.path,clock=t.clock,amd_ict=True)
        self.assertEqual(t.path.read_bytes(),old)
        new=t.run.path.read_bytes()
        with self.assertRaises(ValueError):
            PaperComparison(t.run.path,clock=t.clock,flexible=True)
        self.assertEqual(t.run.path.read_bytes(),new)
        self.assertEqual(json.loads(new)["schema"],4)
        with self.assertRaises(ValueError):
            PaperComparison(t.run.path,clock=t.clock,amd_ict=True,flexible=True)


if __name__=="__main__":
    unittest.main()
