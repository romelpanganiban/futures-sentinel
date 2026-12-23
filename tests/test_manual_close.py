"""Manual MEXC paper exit request tests. No exchange calls or order actions."""
import base64
import http.client
import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from engine import Rules
from mexc_smart import parse_depth
from paper_accounts import AccountError
from paper_alerts import is_alert
from phone import PhoneBot, make_server
from portfolio import MexcPortfolioEngine, request_paper_close
from test_mexc_smart import T, SPEC, SYMS, book, signal


def quote(e,symbol,t,bid=100,ask=100.01,size=10000):
    return e.on_quote(parse_depth(book(t,bid,ask,size),symbol,SPEC,t),t,True)


def open_position(e,symbol,t,side="LONG"):
    assert e.queue(symbol,signal(T-300,side),T-300,[],t-1)
    assert quote(e,symbol,t)


def payload(e,all_positions=True):
    return {"expected_id":"default","positions":[{"symbol":p["symbol"],"opened":p["opened"]}
        for p in e.open_positions()],"all_positions":all_positions}


class ManualCloseTests(unittest.TestCase):
    def test_single_close_latches_not_fill_until_fresh_liquid_quote_and_unlocks(self):
        e=MexcPortfolioEngine(Rules(equity_floor=80))
        e.pause(False)
        open_position(e,SYMS[0],T+2)
        p=e.s["position"];balance=e.s["balance"]
        result=request_paper_close(e,"default",payload(e),T+3)
        self.assertEqual(result,{"ok":True,"mode":"PAPER","requested":1,"filled":False})
        self.assertTrue(e.s["paused"])
        self.assertEqual(e.s["balance"],balance)
        self.assertEqual(e.s["trades"],[])
        self.assertEqual(p["exit_requested"],"Manual paper close")
        self.assertTrue(is_alert(e.s["events"][-1]["message"]))
        with self.assertRaises(ValueError):e.pause(False)
        with self.assertRaises(ValueError):e.configure_risk(2,80,max_positions=2)
        # A duplicate quote, a wrong market, and inadequate size cannot fill.
        self.assertFalse(quote(e,SYMS[0],T+2))
        self.assertFalse(quote(e,SYMS[1],T+4))
        quote(e,SYMS[0],T+4,size=1)
        self.assertIsNotNone(e.s["position"])
        self.assertEqual(e.s["trades"],[])
        # Same request is idempotent and reverts no existing protection.
        seq=e.s["event_seq"]
        request_paper_close(e,"default",payload(e),T+5)
        self.assertEqual(e.s["event_seq"],seq)
        quote(e,SYMS[0],T+6,100.4,100.41)
        self.assertIsNone(e.s["position"])
        self.assertEqual(len(e.s["trades"]),1)
        trade=e.s["trades"][0]
        self.assertIn("Manual paper close",trade["reason"])
        self.assertAlmostEqual(trade["exit"],100.4*(1-e.r.slippage))
        self.assertAlmostEqual(trade["fees"],p["entry_fee"]+p["qty"]*trade["exit"]*e.r.fee)
        self.assertTrue(e.s["paused"])
        e.configure_risk(3,80,max_positions=2)
        self.assertTrue(e.multi)

    def test_selected_cancel_pending_and_close_all_after_restart(self):
        e=MexcPortfolioEngine()
        e.configure_risk(2,80,max_positions=2);e.pause(False)
        open_position(e,SYMS[0],T+2)
        self.assertTrue(e.queue(SYMS[1],signal(T-300),T-300,[],T+3))
        request_paper_close(e,"default",payload(e,False),T+4)
        self.assertTrue(e.s["paused"])
        self.assertIsNone(e.s["pending"])
        self.assertFalse(quote(e,SYMS[1],T+5))
        quote(e,SYMS[0],T+6)
        self.assertEqual(e.open_positions(),[])
        # Two held positions can be closed independently or all at once.
        e.pause(False)
        open_position(e,SYMS[2],T+8)
        open_position(e,SYMS[3],T+10,"SHORT")
        body=payload(e,False);body["positions"]=body["positions"][:1]
        request_paper_close(e,"default",body,T+11)
        self.assertEqual(e.positions[SYMS[2]]["exit_requested"],"Manual paper close")
        self.assertNotIn("exit_requested",e.positions[SYMS[3]])
        request_paper_close(e,"default",payload(e),T+12)
        restored=MexcPortfolioEngine(Rules(),json.loads(json.dumps(e.s)))
        restored.pause(True)
        self.assertEqual(len(restored.positions),2)
        self.assertTrue(all(p["exit_requested"]=="Manual paper close" for p in restored.positions.values()))
        quote(restored,SYMS[2],T+14);self.assertEqual(len(restored.positions),1)
        quote(restored,SYMS[3],T+16)
        self.assertEqual(len(restored.positions),0)
        self.assertEqual(len(restored.s["trades"]),3)
        self.assertTrue(restored.s["paused"])

    def test_stale_invalid_and_floor_requests_not_overwritten(self):
        e=MexcPortfolioEngine(Rules(equity_floor=80));e.pause(False)
        open_position(e,SYMS[0],T+2)
        body=payload(e);body["positions"][0]["opened"]-=1
        with self.assertRaises(AccountError):request_paper_close(e,"default",body,T+3)
        self.assertFalse(e.s["paused"]);self.assertNotIn("exit_requested",e.s["position"])
        body=payload(e);body["expected_id"]="other"
        with self.assertRaises(AccountError):request_paper_close(e,"default",body,T+3)
        self.assertFalse(e.s["paused"])
        e.s["position"]["exit_requested"]="Account equity floor"
        e.halt_account(T+3)
        request_paper_close(e,"default",payload(e),T+4)
        self.assertEqual(e.s["position"]["exit_requested"],"Account equity floor")
        self.assertTrue(e.s["account_halted"])

    def test_close_all_requires_exact_snapshot(self):
        e=MexcPortfolioEngine();e.configure_risk(2,80,max_positions=2);e.pause(False)
        open_position(e,SYMS[0],T+2);old=payload(e)
        open_position(e,SYMS[1],T+4)
        with self.assertRaises(AccountError):request_paper_close(e,"default",old,T+5)
        self.assertFalse(e.s["paused"])
        self.assertTrue(all("exit_requested" not in p for p in e.open_positions()))


class ManualCloseAPITests(unittest.TestCase):
    def test_phone_auth_action_guard_persisted_request_and_unsupported_feed(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            bot.engine.pause(False)
            open_position(bot.engine,SYMS[0],T+2)
            bot.save()
            server=make_server(bot,"local-password-123",0)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            auth={"Authorization":"Basic "+base64.b64encode(b"owner:local-password-123").decode()}
            def post(headers,body):
                conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                try:
                    conn.request("POST","/api/paper/close",body=json.dumps(body),headers={"Content-Type":"application/json",**headers})
                    r=conn.getresponse();return r.status,json.loads(r.read())
                finally:conn.close()
            try:
                body=payload(bot.engine)
                self.assertEqual(post({},body)[0],401)
                self.assertEqual(post(auth,body)[0],403)
                action={**auth,"X-Bot-Action":"1"}
                self.assertEqual(post(action,{**body,"expected_id":"other"})[0],409)
                status,result=post(action,body)
                self.assertEqual(status,200);self.assertFalse(result["filled"])
                restored=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
                self.assertEqual(restored.engine.s["position"]["exit_requested"],"Manual paper close")
                self.assertEqual(restored.engine.s["trades"],[])
                self.assertEqual(restored.control("live"),403)
                other=PhoneBot(state_dir=root)
                with self.assertRaises(AccountError):other.close_positions(body)
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_fastapi_same_close_controls(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{
                "DASHBOARD_PASSWORD":"local-password-123","BOT_STATE_DIR":root,
                "MARKET_FEED":"mexc","BOT_STRATEGY":"multi","BOT_SCANNER":"1","BOT_SMART":"1","AI_REVIEW":"off"}):
            prev=sys.modules.pop("app",None)
            try:
                app=importlib.import_module("app")
                app.engine.pause(False);open_position(app.engine,SYMS[0],T+2)
                body=payload(app.engine)
                client=TestClient(app.app)
                self.assertEqual(client.post("/api/paper/close",json=body).status_code,401)
                auth=("owner","local-password-123")
                self.assertEqual(client.post("/api/paper/close",auth=auth,json=body).status_code,403)
                result=client.post("/api/paper/close",auth=auth,json=body,headers={"X-Bot-Action":"1"})
                self.assertEqual(result.status_code,200);self.assertFalse(result.json()["filled"])
                self.assertTrue(app.engine.s["paused"]);self.assertEqual(app.engine.s["trades"],[])
            finally:
                sys.modules.pop("app",None)
                if prev is not None:sys.modules["app"]=prev


if __name__=="__main__":
    unittest.main()
