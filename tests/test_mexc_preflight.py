"""MEXC readiness fixture tests. No real API keys, network calls or orders."""
import hashlib
import hmac
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mexc_preflight import (MexcReadOnly, InspectionError, account_summary, report,
                            signed_read_headers, NoRedirect, main)
from execution_rehearsal import ExecutionRehearsal, Observation

T=1735689600
SYM="STRK_USDT"
def market(min_vol=1,contract_size=10):
    return {"symbol":SYM,"contractSize":contract_size,"minVol":min_vol,"maxVol":100000,
            "volUnit":1,"state":0,"apiAllowed":True,"futureType":1,"settleCoin":"USDT",
            "positionOpenType":3,"countryConfigContractMaxLeverage":2,"minLeverage":1,"maxLeverage":20}, {
            "symbol":SYM,"bid1":".05","ask1":".05001","timestamp":T*1000}
def asset(**kw):
    return {"currency":"USDT","equity":"10","cashBalance":"10","availableBalance":"10",
            "availableOpen":"10","positionMargin":"0","frozenBalance":"0","bonus":"0","debtAmount":"0",**kw}
def response(data):
    return io.BytesIO(json.dumps({"success":True,"code":0,"data":data}).encode())

class ReadOnlyTests(unittest.TestCase):
    def test_public_get_whitelist_and_no_keys(self):
        c,t=market()
        op=Mock();op.open.side_effect=[response(c),response(t)]
        client=MexcReadOnly(opener=op)
        self.assertEqual(client.market(SYM),(c,t))
        urls=[call.args[0].full_url for call in op.open.call_args_list]
        self.assertEqual(urls,["https://api.mexc.com/api/v1/contract/detail?symbol=STRK_USDT",
                               "https://api.mexc.com/api/v1/contract/ticker?symbol=STRK_USDT"])
        for call in op.open.call_args_list:
            req=call.args[0];self.assertEqual(req.get_method(),"GET")
            self.assertNotIn("Apikey",dict(req.header_items()))
        with self.assertRaises(InspectionError):client._get("order/create")
        with self.assertRaises(InspectionError):client.market("STRK_PERP")
        with self.assertRaises(InspectionError):client.market("BTC_USDT&x=1")
        self.assertEqual(op.open.call_count,2)

    def test_signed_get_ordering_and_no_network_writes(self):
        query,headers=signed_read_headers("fixture-key","fixture-secret",{"page_size":100,"page_num":1},T*1000)
        self.assertEqual(query,"page_num=1&page_size=100")
        expected=hmac.new(b"fixture-secret",("fixture-key"+str(T*1000)+query).encode(),hashlib.sha256).hexdigest()
        self.assertEqual(headers["Signature"],expected)
        op=Mock();op.open.side_effect=[response([asset()]),response([]),response([])]
        client=MexcReadOnly("fixture-key","fixture-secret",opener=op,clock=lambda:T)
        a=account_summary(*client.account())
        self.assertEqual(a["equity"],10);self.assertFalse(a["complete_for_execution"])
        requests=[x.args[0] for x in op.open.call_args_list]
        self.assertTrue(all(x.get_method()=="GET" for x in requests))
        self.assertEqual(requests[-1].full_url,"https://api.mexc.com/api/v1/private/order/list/open_orders?page_num=1&page_size=100")
        self.assertEqual(requests[-1].get_header("Signature"),expected)
        self.assertNotIn("fixture-secret",str(requests[-1].header_items()))

    def test_reject_redirect_bad_response_and_no_secret_leak(self):
        with self.assertRaises(InspectionError):NoRedirect().redirect_request(None,None,302,"","", "https://example.invalid/")
        op=Mock();op.open.side_effect=OSError("fixture-secret")
        with self.assertRaises(InspectionError) as cm:MexcReadOnly("key","fixture-secret",opener=op).account()
        self.assertNotIn("fixture-secret",str(cm.exception))
        op.open.side_effect=None;op.open.return_value=io.BytesIO(b'{"success":false,"code":401}')
        with self.assertRaises(InspectionError):MexcReadOnly(opener=op).market(SYM)
        with self.assertRaises(InspectionError):MexcReadOnly(opener=op).account()

class BudgetTests(unittest.TestCase):
    def test_10_cap_min_contract_and_zero_live_permission(self):
        c,t=market(min_vol=2,contract_size=100)
        r=report(contract=c,ticker=t,now=T)
        self.assertEqual(r["max_notional_before_costs_usdt"],"7.00")
        self.assertEqual(r["max_planned_risk_usdt"],"0.10")
        self.assertEqual(r["public_market"]["estimated_min_order_notional_usdt"],"10.00200")
        self.assertIn("Minimum contract size exceeds",str(r["blockers"]))
        self.assertFalse(r["live_enabled"])
    def test_region_and_stale_quote_block_even_when_small(self):
        c,t=market();c["countryConfigContractMaxLeverage"]=0
        r=report(contract=c,ticker=t,now=T+60)
        self.assertIn("Country/account",str(r["blockers"]))
        self.assertIn("ticker stale",str(r["blockers"]))
        self.assertFalse(r["live_enabled"])
        with self.assertRaises(InspectionError):report(capital=11)
        with self.assertRaises(InspectionError):report(floor=10)
        with self.assertRaises(InspectionError):report(contract=c,ticker={**t,"symbol":"BTC_USDT"},now=T)
        with self.assertRaises(InspectionError):report(contract=c,ticker={**t,"bid1":"NaN"},now=T)
    def test_account_caps_actual_available_and_flags_exposure(self):
        s=account_summary([asset(equity="15",cashBalance="9",availableBalance="8.5",availableOpen="8.8",bonus="1")],[{"symbol":"BTC_USDT"}],[{"symbol":"ETH_USDT"}])
        r=report(account=s)
        self.assertEqual(r["available_trial_cap_usdt"],"8.5")
        self.assertIn("dedicated 10 USDT",str(r["blockers"]))
        self.assertIn("existing exposure",str(r["blockers"]))
        self.assertIn("Conditional/trailing",str(r["blockers"]))
        with self.assertRaises(InspectionError):account_summary([{"currency":"USDT"}],[],[])
    def test_default_cli_has_no_network(self):
        with patch("mexc_preflight.MexcReadOnly") as transport,patch("sys.stdout",new_callable=io.StringIO) as out:
            self.assertEqual(main([]),0)
            self.assertFalse(json.loads(out.getvalue())["live_enabled"])
            transport.assert_not_called()

class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.TemporaryDirectory();self.addCleanup(self.root.cleanup)
        self.path=Path(self.root.name)/"execution.sqlite"
        self.e=ExecutionRehearsal(self.path)
        self.oid=self.e.prepare(SYM,"LONG","2")
        self.e.dispatch_fixture(self.oid)
    def o(self,status,filled="0",pos="0",stop="0",target="0",ordinary=0,conditional=0,protected=False,complete=True,symbol=SYM):
        return Observation(self.oid,symbol,status,filled,pos,stop,target,protected,protected,ordinary,conditional,complete)
    def test_uncertain_dispatch_persists_no_retry_and_blocks_second(self):
        e=ExecutionRehearsal(self.path)
        self.assertTrue(e.status()["halted"])
        self.assertEqual(e.status()["intents"][0]["status"],"DISPATCH_UNKNOWN")
        with self.assertRaises(InspectionError):e.dispatch_fixture(self.oid)
        with self.assertRaises(InspectionError):e.prepare("BTC_USDT","SHORT",1)
        with self.assertRaises(InspectionError):e.acknowledge_flat()
        self.assertFalse(e.status()["live_enabled"])
    def test_partial_fill_then_verified_protection_then_flat(self):
        self.assertEqual(self.e.observe_fixture(self.o("partial","1","1",ordinary=1)),"PARTIAL_OR_UNPROTECTED")
        with self.assertRaises(InspectionError):self.e.acknowledge_flat()
        self.assertEqual(self.e.observe_fixture(self.o("filled","2","2","2","2",conditional=2,protected=True)),"PROTECTED_FIXTURE")
        self.assertTrue(self.e.status()["halted"])
        self.assertEqual(self.e.observe_fixture(self.o("filled","2","0")),"CLOSED_FLAT")
        self.e.acknowledge_flat()
        self.assertFalse(self.e.status()["halted"])
        with self.assertRaises(InspectionError):self.e.prepare(SYM,"SHORT",2,self.oid)
        self.e.prepare("BTC_USDT","SHORT",1)
    def test_unknown_and_orphan_blocks_then_rejected_flat(self):
        self.assertEqual(self.e.observe_fixture(self.o("unknown")),"NEEDS_RECONCILIATION")
        self.assertEqual(self.e.observe_fixture(self.o("rejected",symbol="ETH_USDT")),"NEEDS_RECONCILIATION")
        self.assertEqual(self.e.observe_fixture(self.o("rejected",complete=False)),"NEEDS_RECONCILIATION")
        self.assertEqual(self.e.observe_fixture(self.o("rejected")),"REJECTED_FLAT")
        self.e.acknowledge_flat()
        self.assertFalse(self.e.status()["halted"])
    def test_unconfirmed_protection_and_emergency_stop(self):
        self.assertEqual(self.e.observe_fixture(self.o("filled","2","2","2","2",conditional=2,protected=False)),"PARTIAL_OR_UNPROTECTED")
        self.e.halt()
        self.assertTrue(self.e.status()["halted"])
        with self.assertRaises(InspectionError):self.e.prepare("BTC_USDT","LONG",1)
    def test_fill_regression_and_out_of_band_quantity(self):
        self.e.observe_fixture(self.o("partial","1","1",ordinary=1))
        self.assertEqual(self.e.observe_fixture(self.o("pending","0","0",ordinary=1)),"NEEDS_RECONCILIATION")
        self.assertEqual(self.e.observe_fixture(self.o("filled","3","3")),"NEEDS_RECONCILIATION")

if __name__=="__main__":unittest.main()
