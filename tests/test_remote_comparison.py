"""Private remote viewer regression tests using two real loopback listeners.

Proxy headers are simulated; no external network, Tailscale account, or real
exchange credentials are needed.
"""
import base64
import http.client
import json
import threading
import unittest
from urllib.parse import urlencode

from compare import PaperComparison
from phone import make_server, validate_remote_host
import test_comparison as fixtures
from test_amd_ict import setup_history, analysis
from test_mexc_smart import T, SYMS, book

PASSWORD = "remote-test-password!"
HOST = "sentinel.example.ts.net"


class RemoteComparisonTests(unittest.TestCase):
    def setUp(self):
        self.t=fixtures.ComparisonTests("test_fresh_wallets_and_no_early_start")
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)
        t=self.t
        t.run=PaperComparison(t.path.with_name("remote.json"),market=t.market,clock=t.clock,amd_ict=True)
        t.a,t.b,t.c,t.d,t.e,t.f,t.g=t.run.engines.values()
        t.r=t.run.runner
        self.pc=self.listener()
        self.view=self.listener(HOST)
        self.proxy={"Host":HOST,"X-Forwarded-Host":HOST,"X-Forwarded-Proto":"https",
                    "Tailscale-User-Login":"viewer@example.invalid"}
        self.basic={"Authorization":"Basic "+base64.b64encode(("owner:"+PASSWORD).encode()).decode()}

    def listener(self, host=None):
        server=make_server(self.t.run,PASSWORD,0,comparison=True,remote_host=host)
        thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.01},daemon=True)
        thread.start()
        def close():
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(close)
        self.assertEqual(server.server_address[0],"127.0.0.1")
        return server

    def call(self, server, method, path, headers=None, body=None):
        conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
        try:
            conn.request(method,path,headers=headers or {},body=body)
            r=conn.getresponse()
            return r.status,dict(r.getheaders()),r.read()
        finally:conn.close()

    def login(self, server, headers=None, password=PASSWORD):
        return self.call(server,"POST","/login",
            {"Content-Type":"application/x-www-form-urlencoded",**(headers or {})},
            urlencode({"username":"owner","password":password}))

    def session(self):
        status,headers,_=self.login(self.view,{**self.proxy,"Origin":"https://"+HOST})
        self.assertEqual(status,303)
        cookie=headers["Set-Cookie"]
        self.assertIn("Secure",cookie)
        self.assertIn("HttpOnly",cookie)
        self.assertIn("SameSite=Strict",cookie)
        return {**self.proxy,"Cookie":cookie.split(";")[0]}

    def test_remote_auth_fail_closed_and_local_controls_stay_private(self):
        self.assertEqual(self.call(self.view,"GET","/")[0],403)
        self.assertEqual(self.call(self.view,"GET","/api/status",self.proxy)[0],401)
        self.assertEqual(self.call(self.view,"GET","/api/status",{**self.proxy,**self.basic})[0],401)
        self.assertEqual(self.login(self.view,self.proxy,password="wrong")[0],401)
        self.assertEqual(self.login(self.view,{**self.proxy,"Origin":"https://evil.invalid"})[0],403)
        for missing in ("X-Forwarded-Host","X-Forwarded-Proto","Tailscale-User-Login"):
            self.assertEqual(self.call(self.view,"GET","/",{k:v for k,v in self.proxy.items() if k!=missing})[0],403)
        for extra in ({"Host":"evil.invalid"},{"X-Forwarded-Host":"other.example.ts.net"},
                      {"X-Forwarded-Proto":"http"},{"Tailscale-User-Login":""}):
            self.assertEqual(self.call(self.view,"GET","/",{**self.proxy,**extra})[0],403)
        # Proxies may preserve the external Host or rewrite it to loopback.
        self.assertEqual(self.call(self.view,"GET","/",{**self.proxy,"Host":f"127.0.0.1:{self.view.server_port}"})[0],200)
        self.assertEqual(self.call(self.pc,"GET","/api/status",{**self.basic,**self.proxy})[0],403)
        self.assertEqual(self.call(self.pc,"GET","/api/status",{**self.basic,**self.proxy,"Host":f"127.0.0.1:{self.pc.server_port}"})[0],403)
        # Legitimate local control client is unaffected.
        self.assertEqual(self.call(self.pc,"GET","/api/status",self.basic)[0],200)
        status,headers,_=self.login(self.pc)
        self.assertEqual(status,303)
        self.assertNotIn("Secure",headers["Set-Cookie"])
        self.assertEqual(self.call(self.view,"GET","/api/status",{**self.proxy,"Cookie":headers["Set-Cookie"].split(";")[0]})[0],401)
        self.assertEqual(self.call(self.pc,"GET","/api/status",{"Cookie":self.session()["Cookie"]})[0],401)

    def test_same_wallets_positions_and_results_in_both_browsers(self):
        t=self.t
        remote=self.session()
        def compare_snapshot():
            code,_,body=self.call(self.view,"GET","/api/status",remote)
            self.assertEqual(code,200)
            other=json.loads(body)
            self.assertTrue(other.pop("read_only"))
            local=json.loads(self.call(self.pc,"GET","/api/status",self.basic)[2])
            self.assertEqual(other,local)
            self.assertEqual(len(other["wallets"]),7)
            return other
        initial=compare_snapshot()
        self.assertEqual(initial["comparison_id"],"remote")
        self.assertTrue(all(w["equity"]==100 for w in initial["wallets"]))
        t.start()
        h=setup_history();f,_,_=analysis(h)
        _,checks,meta=t.r._chart_analysis(t.a,SYMS[0],h,f,[],{},True,t.now)
        t.r.histories[SYMS[0]]=h
        t.r.rows[SYMS[0]]={"symbol":SYMS[0],"time":T,"fresh":True,
            "analysis":{"time":T,"indicators":f,"timeframes":meta,"checks":checks}}
        t.r._candidate(t.a,t.now)
        t.market.books[SYMS[0]]=book(t.now+1,102.44,102.45)
        t.advance_quote()
        open_state=compare_snapshot()
        self.assertTrue(all(w["position"] for w in open_state["wallets"][-2:]))
        for period in (300, 900, 1800, 3600, 14400):
            path=f"/api/comparison/chart?symbol={SYMS[0]}&timeframe={period}"
            code,_,body=self.call(self.view,"GET",path,remote)
            self.assertEqual(code,200)
            self.assertEqual(json.loads(body)["bar_seconds"],period)
            self.assertEqual(body,self.call(self.pc,"GET",path,self.basic)[2])
        target=t.f.s["position"]["target"]
        t.market.books[SYMS[0]]=book(t.now+1,target+.01,target+.02)
        t.advance_quote()
        closed=compare_snapshot()
        self.assertEqual([w["trade_count"] for w in closed["wallets"][-2:]],[1,1])
        for w in closed["wallets"][-2:]:
            path="/api/comparison/plan?account="+w["id"]+"&symbol="+SYMS[0]+"&signal="+str(w["trades"][0]["entry_plan"]["signal_time"])
            self.assertEqual(self.call(self.view,"GET",path,remote)[2],self.call(self.pc,"GET",path,self.basic)[2])
        # A separate browser login changes only its session, not a wallet.
        self.session()
        self.assertEqual(compare_snapshot(),closed)
        # PC stop/start stays on the authoritative state file; viewer never
        # creates a wallet or acquires a second state lease.
        reloaded=PaperComparison(t.run.path,market=t.market,clock=t.clock)
        self.assertEqual([w["trade_count"] for w in reloaded.status()["wallets"][-2:]],[1,1])

    def test_all_remote_controls_denied_even_with_valid_login(self):
        t=self.t;t.start()
        remote={**self.session(),"X-Bot-Action":"1","X-Paper-Account":t.run.path.stem,"Origin":"https://"+HOST}
        before=t.run.path.read_bytes()
        for route in ("/api/control/resume","/api/control/pause","/api/control/finish","/api/control/live",
                      "/api/paper/accounts","/api/paper/risk","/api/paper/select","/api/paper/close"):
            code,_,body=self.call(self.view,"POST",route,remote)
            self.assertEqual(code,403,route)
            self.assertIn(b"read-only",body)
        self.assertEqual(t.run.path.read_bytes(),before)
        self.assertFalse(t.f.s["paused"])
        self.assertEqual(self.call(self.pc,"POST","/api/control/pause",
            {**self.basic,"X-Bot-Action":"1","X-Paper-Account":t.run.path.stem})[0],200)
        self.assertTrue(t.f.s["paused"])

    def test_exact_dns_validation(self):
        self.assertEqual(validate_remote_host("PC.Example.TS.NET."),"pc.example.ts.net")
        for value in ("", "*", "127.0.0.1", "0.0.0.0", "example.ts.net", "https://"+HOST,
                      HOST+":443",HOST+"/",HOST+".evil.com","pc..ts.net", "pc.example.ts.net\\n"):
            with self.assertRaises(ValueError,msg=str(value)):
                validate_remote_host(value)
        with self.assertRaises(ValueError):
            make_server(self.t.run,PASSWORD,0,remote_host=HOST)


if __name__=="__main__":
    unittest.main()
