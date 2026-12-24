"""Offline closed-candle research, strategy selection and paper accounting."""
import copy
import importlib
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from chart_research import active_gaps, analyze_chart, market_structure
from engine import Rules
from mexc_smart import MexcSmartEngine, parse_depth
from paper_accounts import AccountError
from phone import PhoneBot
from portfolio import MexcPortfolioEngine
from test_mexc_smart import T,SPEC,SYMS,book,signal


def history():
    h=[]
    for i in range(36):
        if i<33:
            p=99+[0,.6,1.2,.6,0,-.5][i%6]
            lo,hi=p-.3,p+.3
        elif i==33:p,lo,hi=99.6,99.3,100
        elif i==34:p,lo,hi=101,99.5,101.5
        else:p,lo,hi=102.2,102,102.5
        for j in range(3):
            h.append(dict(time=T-(36-i)*900+j*300,open=p,high=hi,low=lo,close=p,volume=1000))
    return h


def features():
    return {**signal(T-300),"price":102.2}


class ChartResearchTests(unittest.TestCase):
    def test_confirmed_swing_and_direction_change(self):
        # The swing high at index 2 is unavailable until index 4 closes.
        prices=[10,11,13,11,10,14,12,10,9,11,12,8]
        bars=[dict(time=i*900,close=p,high=p+.4,low=p-.4) for i,p in enumerate(prices)]
        self.assertFalse(market_structure(bars[:4])["highs"])
        s=market_structure(bars[:5])
        self.assertEqual(s["highs"][0]["confirmed"],4500)
        self.assertEqual(market_structure(bars[:6])["last_break"]["side"],"LONG")
        change=market_structure(bars[:9])
        self.assertEqual(change["last_break"]["side"],"SHORT")
        self.assertEqual(change["last_break"]["kind"],"CHoCH")
        self.assertEqual(market_structure(bars)["last_break"]["kind"],"BOS")

    def test_gaps_do_not_count_formation_as_retest_and_full_fill_removes(self):
        up=[dict(time=0,high=100,low=98),dict(time=900,high=103,low=99),dict(time=1800,high=104,low=102)]
        formation=dict(time=2400,low=100,high=104)
        self.assertFalse(active_gaps(up,[formation],102.2,1)["long"]["retested"])
        tap=dict(time=2700,low=101,high=103)
        self.assertTrue(active_gaps(up,[tap],102.2,1)["long"]["retested"])
        self.assertIsNone(active_gaps(up,[dict(time=2700,low=100,high=103)],102.2,1)["long"])
        down=[dict(time=0,high=104,low=102),dict(time=900,high=103,low=99),dict(time=1800,high=100,low=98)]
        self.assertTrue(active_gaps(down,[],100.2,1)["short"]["near"])
        self.assertIsNone(active_gaps(down,[dict(time=2700,low=99,high=102)],100.2,1)["short"])

    def test_chart_confluence_and_missing_inputs(self):
        h=history();f=features()
        a=analyze_chart(h,f,2)
        self.assertTrue(a["ready"])
        self.assertEqual(a["experimental_signal"],"LONG")
        self.assertTrue(all(c["long"] for c in a["checks"]))
        self.assertEqual(a["target_room"],3)
        self.assertEqual(analyze_chart(h,f,3)["target_room"],4.5)
        self.assertEqual(analyze_chart(h,{**f,"side":"HOLD"},2)["experimental_signal"],"HOLD")
        self.assertEqual(analyze_chart(h,{**f,"side":"SHORT"},2)["experimental_signal"],"HOLD")
        for bad in ([],h[:10],h[:50]+h[51:]):
            a=analyze_chart(bad,f,2)
            self.assertFalse(a["ready"])
            self.assertEqual(a["baseline_signal"],"LONG")
            self.assertEqual(a["experimental_signal"],"HOLD")

    def test_mirrored_bearish_setup_and_nearby_resistance(self):
        h=history();f=features()
        mirrored=[{**b,"open":200-b["open"],"close":200-b["close"],
                   "high":200-b["low"],"low":200-b["high"]} for b in h]
        self.assertEqual(analyze_chart(mirrored,{**f,"side":"SHORT","price":97.8},2)["experimental_signal"],"SHORT")
        # A confirmed older high above price is room-limiting, even with
        # bullish structure and a nearby active gap.
        for b in h[12:15]:b["high"]=103
        a=analyze_chart(h,f,2)
        self.assertEqual(a["resistance"],103)
        self.assertFalse(a["checks"][2]["long"])
        self.assertEqual(a["experimental_signal"],"HOLD")

    def test_smc_entry_admission_and_mode_tagged_closes(self):
        for limit in (1,2):
            with self.subTest(limit=limit):
                e=MexcPortfolioEngine(Rules())
                self.assertEqual(e.chart_mode,"baseline")
                e.configure_risk(2,80,False,max_positions=limit,chart_mode="smc")
                self.assertTrue(e.s["paused"])
                e.pause(False)
                h=history();f=features();s=SYMS[0]
                self.assertFalse(e.queue(s,f,T-300,[],T+1))
                self.assertFalse(e.queue(s,f,T-300,h,T+300))
                self.assertFalse(e.queue(s,{**f,"side":"SHORT"},T-300,h,T+1))
                self.assertTrue(e.queue(s,f,T-300,h,T+1))
                self.assertEqual(e.s["pending"]["chart_mode"],"smc")
                self.assertTrue(e.on_quote(parse_depth(book(T+2,102.2,102.21),s,SPEC,T+2),T+2,True))
                p=e.s["position"]
                self.assertEqual(p["chart_mode"],"smc")
                with self.assertRaises(ValueError):e.configure_risk(2,80,False,chart_mode="baseline")
                self.assertTrue(e.on_quote(parse_depth(book(T+3,p["target"]+.01,p["target"]+.02),s,SPEC,T+3),T+3,True))
                self.assertEqual(e.s["trades"][-1]["chart_mode"],"smc")
                self.assertEqual(e.status()["chart_test"]["performance"]["smc"]["trades"],1)
                self.assertEqual(e.status()["chart_test"]["performance"]["baseline"]["trades"],0)

    def test_mode_persisted_and_old_single_engine_fails_closed(self):
        e=MexcPortfolioEngine()
        for mode in ("bad",None,True,[]):
            with self.assertRaises(ValueError):e.configure_risk(2,80,False,chart_mode=mode)
        e.configure_risk(2,80,False,chart_mode="smc")
        state=copy.deepcopy(e.s)
        with self.assertRaises(TypeError):MexcSmartEngine(state=copy.deepcopy(state))
        restored=MexcPortfolioEngine(state=state)
        self.assertEqual(restored.chart_mode,"smc")
        restored.configure_risk(2,80,False,chart_mode="baseline")
        self.assertNotIn("chart_schema",restored.s["paper_risk"])

    def test_phone_setting_and_shadow_observation_counts(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            e=bot.engine;r=bot.runner
            f=features();h=history();checks=[{"name":"Baseline fixture","long":True,"short":False}]
            f0,c0,m=r._chart_analysis(e,SYMS[0],h,f,checks,{},True,T+1)
            self.assertIs(f0,f)
            self.assertIs(c0,checks)
            self.assertEqual(m["chart_research"]["experimental_signal"],"LONG")
            r._chart_analysis(e,SYMS[0],h,f,checks,{},True,T+2)
            self.assertEqual(r.chart_counts["evaluated"],1)
            self.assertEqual(r.chart_counts["smc_long"],1)
            r._chart_analysis(e,SYMS[1],h,{**f,"side":"SHORT"},checks,{},True,T+2)
            self.assertEqual(r.chart_counts["blocked"],1)
            r.rows[SYMS[0]]={"old":True}
            body={"expected_id":bot.accounts.active_id,"reward_risk":2,"equity_floor":80,"acknowledge":False,"chart_mode":"smc"}
            bot.configure(body)
            self.assertFalse(r.rows)
            self.assertEqual(r.chart_counts["evaluated"],0)
            f1,c1,_=r._chart_analysis(e,SYMS[0],h,{**f,"side":"SHORT"},checks,{},True,T+1)
            self.assertEqual(f1["side"],"HOLD")
            self.assertEqual(len(c1),4)
            with self.assertRaises(AccountError):bot.configure({**body,"chart_mode":"wrong"})
            with self.assertRaises(AccountError):bot.configure({**body,"unexpected":1})
            self.assertEqual(bot.status()["chart_test"]["mode"],"smc")
            restarted=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            self.assertEqual(restarted.engine.chart_mode,"smc")

    def test_fastapi_chart_setting_and_rejection(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{
                "DASHBOARD_PASSWORD":"local-test-password!","BOT_STATE_DIR":root,
                "MARKET_FEED":"mexc","BOT_STRATEGY":"multi","BOT_SCANNER":"1","BOT_SMART":"1","AI_REVIEW":"off"}):
            prev=sys.modules.pop("app",None)
            try:
                app=importlib.import_module("app")
                client=TestClient(app.app)
                auth=("owner","local-test-password!")
                body={"expected_id":app.accounts.active_id,"reward_risk":2,"equity_floor":80,
                      "acknowledge":False,"chart_mode":"smc","max_positions":2}
                def post(data):
                    return client.post("/api/paper/risk",auth=auth,json=data,
                                       headers={"X-Bot-Action":"1"})
                self.assertEqual(post(body).status_code,200)
                status=client.get("/api/status",auth=auth).json()
                self.assertEqual(status["chart_test"]["mode"],"smc")
                self.assertEqual(post({**body,"chart_mode":"invalid"}).status_code,409)
                self.assertEqual(post({**body,"unexpected":True}).status_code,400)
            finally:
                sys.modules.pop("app",None)
                if prev is not None:sys.modules["app"]=prev

if __name__=="__main__":
    unittest.main()
