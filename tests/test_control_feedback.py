"""Control errors expose safe reasons and never weaken paper risk gates."""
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

from phone import PhoneBot, make_server
from test_mexc_smart import T, FixtureMarket
from test_manual_close import open_position, payload


class ControlFeedbackTests(unittest.TestCase):
    def test_mexc_refusal_reasons_and_recovery(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            bot.engine.configure_risk(2,80,max_positions=2)
            code,result=bot.control_result("resume")
            self.assertEqual(code,409)
            self.assertIn("quote polling",result["error"])
            self.assertEqual(bot.status()["resume_blocker"],result["error"])
            self.assertTrue(bot.engine.s["paused"])
            bot.runner.clock=lambda:T+1
            bot.runner.market=FixtureMarket(bot.runner.clock)
            bot.runner.fetch=bot.runner.market.candles
            bot.tick();bot.runner._poll_once()
            self.assertIsNone(bot.status()["resume_blocker"])
            self.assertEqual(bot.control_result("resume","other")[0],409)
            self.assertEqual(bot.control_result("resume","default")[0],200)
            self.assertFalse(bot.engine.s["paused"])
            bot.control("pause")
            bot.engine.s["day_start"]=100;bot.engine.s["day_pnl"]=-4
            code,result=bot.control_result("resume")
            self.assertEqual(code,409);self.assertIn("daily loss",result["error"])
            self.assertTrue(bot.engine.s["paused"])
            bot.engine.s["day_pnl"]=0
            bot.engine.halt_account()
            code,result=bot.control_result("resume")
            self.assertEqual(code,409);self.assertIn("Account equity protection",result["error"])

    def test_exit_request_blocker_and_http_reason(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",scanner=True,smart=True)
            bot.engine.pause(False)
            open_position(bot.engine,"STRK_USDT",T+2)
            bot.close_positions(payload(bot.engine))
            server=make_server(bot,"local-test-password!",0)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            auth={"Authorization":"Basic "+base64.b64encode(b"owner:local-test-password!").decode(),"X-Bot-Action":"1","X-Paper-Account":"default"}
            def call(headers):
                conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                try:
                    conn.request("POST","/api/control/resume",headers=headers)
                    r=conn.getresponse();return r.status,json.loads(r.read())
                finally:conn.close()
            try:
                code,body=call(auth)
                self.assertEqual(code,409);self.assertIn("requested paper exits",body["error"])
                self.assertEqual(bot.status()["resume_blocker"],body["error"])
                self.assertEqual(call({**auth,"X-Paper-Account":"stale"})[0],409)
                self.assertTrue(bot.engine.s["paused"])
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_storage_error_keeps_entries_paused(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot(state_dir=root)
            with patch.object(bot,"save",side_effect=PermissionError("private file info")):
                code,body=bot.control_result("resume")
            self.assertEqual(code,503)
            self.assertIn("Could not save",body["error"])
            self.assertNotIn("private file info",body["error"])
            self.assertTrue(bot.engine.s["paused"])

    def test_fastapi_reports_protection_reason(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{
                "DASHBOARD_PASSWORD":"local-test-password!","BOT_STATE_DIR":root,
                "MARKET_FEED":"demo","BOT_STRATEGY":"baseline","BOT_SCANNER":"0","BOT_SMART":"0","AI_REVIEW":"off"}):
            prev=sys.modules.pop("app",None)
            try:
                app=importlib.import_module("app")
                app.engine.halt_account()
                client=TestClient(app.app)
                auth=("owner","local-test-password!")
                status=client.get("/api/status",auth=auth).json()
                response=client.post("/api/control/resume",auth=auth,headers={"X-Bot-Action":"1"})
                self.assertEqual(response.status_code,409)
                self.assertEqual(response.json()["detail"],status["resume_blocker"])
                self.assertTrue(app.engine.s["paused"])
            finally:
                sys.modules.pop("app",None)
                if prev is not None:sys.modules["app"]=prev


if __name__=="__main__":
    unittest.main()
