import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
import threading
from base64 import b64encode

from engine import PaperEngine, Candle
from paper_accounts import PaperAccounts, AccountError, scope_lease
from phone import PhoneBot, make_server


class AccountTests(unittest.TestCase):
    def test_legacy_migration_selection_and_restart(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "demo.json"
            original = PaperEngine()
            original.s["balance"] = 125
            original.s["trades"] = [{"pnl": 25}]
            original.s["equity_curve"] = [{"time": 1, "value": 125}]
            path.write_text(json.dumps(original.s))
            store = PaperAccounts(path, PaperEngine)
            self.assertEqual(store.engine.status()["net_pnl"], 25)
            other = store.create("Larger test", 500)
            store.select(other, "default")
            self.assertEqual(store.engine.status()["equity"], 500)
            self.assertEqual(store.engine.status()["net_pnl"], 0)
            self.assertEqual(store.engine.s["day_start"], 500)
            self.assertEqual(store.engine.s["peak"], 500)
            store.engine.s["balance"] = 490
            store.save()
            store = PaperAccounts(path, PaperEngine)
            self.assertEqual(store.active_id, other)
            self.assertEqual(store.engine.status()["net_pnl"], -10)
            self.assertTrue(store.engine.s["paused"])
            store.select("default", other)
            self.assertEqual(store.engine.status()["net_pnl"], 25)
            self.assertEqual(store.engine.s["trades"], [{"pnl": 25}])
            self.assertEqual(store.engine.s["equity_curve"], [{"time": 1, "value": 125}])
            self.assertEqual(store.engine.r.starting_balance, 100)

    def test_invalid_balances_names_ids_and_switch_guards(self):
        with tempfile.TemporaryDirectory() as root:
            store = PaperAccounts(Path(root) / "demo.json", PaperEngine)
            for balance in [True, 0, -1, 1000001, float("nan"), float("inf"), "500", None]:
                with self.subTest(balance=balance), self.assertRaises(AccountError):
                    store.create("Bad", balance)
            for name in ["", "  ", "x"*65, None, "foo\nbar"]:
                with self.subTest(name=name), self.assertRaises(AccountError):
                    store.create(name, 100)
            account = store.create("Good", 5000)
            for bad in ["../outside", [], None, "0"*32]:
                with self.assertRaises(AccountError):
                    store.select(bad, "default")
            store.engine.s["paused"] = False
            with self.assertRaises(AccountError):store.select(account, "default")
            store.engine.s.update(paused=True, pending={"side":"LONG"})
            with self.assertRaises(AccountError):store.select(account, "default")
            store.engine.s.update(pending=None,position={})
            with self.assertRaises(AccountError):store.select(account, "default")
            store.engine.s["position"]=None
            with self.assertRaises(AccountError):store.select(account, "incorrect")
            self.assertEqual(store.active_id,"default")
            store.select(account,"default")
            self.assertEqual(store.engine.r.starting_balance,5000)

    def test_custom_risk_scaling_and_process_lease(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"demo.json"
            with scope_lease(path):
                with self.assertRaises(RuntimeError):
                    with scope_lease(path):pass
            with scope_lease(path):
                store=PaperAccounts(path,PaperEngine)
                account=store.create("500 USDT",500)
                store.select(account,"default")
                e=store.engine
                t=1735689600
                e.s.update(last_time=t,paused=False,pending={"side":"LONG","price":100,"atr":1,"time":t})
                e.process(Candle(t+900,100,105,95,100,100))
                self.assertEqual(e.s["trades"][0]["reason"],"Stop loss")
                self.assertGreaterEqual(e.s["trades"][0]["pnl"],-5.000001)
                self.assertLess(e.s["trades"][0]["pnl"],0)
                self.assertAlmostEqual(e.status()["net_pnl"],e.equity()-500)

    def test_phone_api_auth_and_creation(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot(state_dir=root)
            password="test-password-123456"
            server=make_server(bot,password,0)
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            auth={"Authorization":"Basic "+b64encode(("owner:"+password).encode()).decode()}
            headers={**auth,"X-Bot-Action":"1","Content-Type":"application/json"}
            def req(method,path,headers=None,data=None):
                conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                try:
                    conn.request(method,path,body=json.dumps(data) if data is not None else None, headers=headers or {})
                    r=conn.getresponse()
                    return r.status,json.loads(r.read())
                finally:conn.close()
            try:
                data={"name":"Phone account","starting_balance":750}
                self.assertEqual(req("POST","/api/paper/accounts",data=data)[0],401)
                self.assertEqual(req("POST","/api/paper/accounts",auth,data)[0],403)
                self.assertEqual(req("POST","/api/paper/accounts",{**headers,"Origin":"https://bad.invalid"},data)[0],403)
                code,result=req("POST","/api/paper/accounts",headers,data)
                self.assertEqual(code,200)
                account=result["id"]
                self.assertEqual(req("POST","/api/paper/select",headers,{"id":account,"expected_id":"default"})[0],200)
                state=req("GET","/api/status",auth)[1]
                self.assertEqual(state["equity"],750)
                self.assertEqual(state["net_pnl"],0)
                self.assertEqual(state["active_account_id"],account)
                self.assertEqual(len(state["paper_accounts"]),2)
                self.assertEqual(req("POST","/api/control/live",{**auth,"X-Bot-Action":"1"})[0],403)
            finally:
                server.shutdown();server.server_close();worker.join()

    def test_windows_api_auth_creation_and_reload(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {
                "DASHBOARD_PASSWORD":"test-password-123456","BOT_STATE_DIR":root,
                "MARKET_FEED":"demo","BOT_STRATEGY":"baseline","AI_REVIEW":"off"}):
            # Isolate from other tests importing the dashboard module.
            previous=sys.modules.pop("app",None)
            try:
                module=importlib.import_module("app")
                auth=("owner","test-password-123456"); headers={"X-Bot-Action":"1"}
                with TestClient(module.app) as c:
                    data={"name":"Windows account","starting_balance":1000}
                    self.assertEqual(c.post("/api/paper/accounts",json=data).status_code,401)
                    self.assertEqual(c.post("/api/paper/accounts",json=data,auth=auth).status_code,403)
                    self.assertEqual(c.post("/api/paper/accounts",json=data,auth=auth,headers={**headers,"Origin":"https://bad.invalid"}).status_code,403)
                    res=c.post("/api/paper/accounts",json=data,auth=auth,headers=headers)
                    self.assertEqual(res.status_code,200)
                    account=res.json()["id"]
                    self.assertEqual(c.post("/api/paper/select",json={"id":account,"expected_id":"default"},auth=auth,headers=headers).status_code,200)
                    state=c.get("/api/status",auth=auth).json()
                    self.assertEqual(state["equity"],1000)
                    self.assertEqual(state["net_pnl"],0)
                    self.assertTrue(state["paused"])
                    self.assertEqual(c.post("/api/control/resume",auth=auth,headers={**headers,"X-Paper-Account":"default"}).status_code,409)
                    self.assertEqual(c.post("/api/control/live",auth=auth,headers=headers).status_code,403)
                with TestClient(module.app) as c:
                    state=c.get("/api/status",auth=auth).json()
                    self.assertEqual(state["active_account_id"],account)
                    self.assertEqual(state["rules"]["starting_balance"],1000)
            finally:
                sys.modules.pop("app",None)
                if previous is not None:sys.modules["app"]=previous


if __name__ == "__main__":
    unittest.main()
