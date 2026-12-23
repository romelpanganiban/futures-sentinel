"""Unattended PAPER recovery, notifications and strict offline protection fixtures."""
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.error import HTTPError, URLError
import ssl

from engine import Rules
from execution_rehearsal import (ExecutionRehearsal,Observation,ProtectionPlan,
                                  ProtectionSnapshot,ProtectiveOrderFixture)
from mexc_preflight import InspectionError
from mexc_smart import MexcSmartEngine,MexcSmartRunner
from paper_alerts import TelegramClient,AlertError,AlertJournal,PaperAlertWorker
from phone import PhoneBot
from test_mexc_smart import T,SYMS,FixtureMarket,book,signal

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.t=T+1
        self.e=MexcSmartEngine()
        self.market=FixtureMarket(lambda:self.t)
        self.r=MexcSmartRunner(threading.RLock(),lambda:self.e,lambda:None,market=self.market,
                               clock=lambda:self.t,auto_recover=True)
        self.r.scan();self.r._poll_once();self.e.pause(False)
    def fault(self,exc):
        real=self.market.quote
        self.market.quote=lambda *a:(_ for _ in ()).throw(exc)
        try:self.r._poll_once()
        finally:self.market.quote=real
    def recover(self):
        self.r.scan()
        for _ in range(3):
            self.t+=2;self.r._poll_once()
    def test_flat_timeout_recovers_after_three_fresh_quotes_and_post_fault_scan(self):
        self.fault(TimeoutError())
        self.assertTrue(self.e.s["paused"])
        self.assertTrue(self.r.status()["smart_scan"]["auto_recovery_pending"])
        self.t+=2;self.r.scan()
        for _ in range(2):
            self.t+=2;self.r._poll_once()
            self.assertTrue(self.e.s["paused"])
        self.t+=2;self.r._poll_once()
        self.assertFalse(self.e.s["paused"])
        self.assertFalse(self.r.status()["smart_scan"]["auto_recovery_pending"])
        self.assertFalse(any(x.get("fresh") for x in self.r.rows.values()))
        self.assertIsNone(self.e.s["pending"])
    def test_insufficient_samples_or_duplicate_quotes_do_not_resume(self):
        self.fault(TimeoutError())
        self.t+=2;self.r.scan()
        self.market.next_book=book(self.t)
        for _ in range(3):
            self.r._poll_once()
        self.assertTrue(self.e.s["paused"])
        self.assertEqual(self.r.recovery["samples"],1)
    def test_cached_scan_alone_cannot_rearm_after_temporary_failure(self):
        self.fault(TimeoutError())
        self.t+=2
        # Fresh-looking dashboard timestamps without a real closed-candle
        # request must not satisfy the post-fault confirmation gate.
        self.r.last_network_candle_success=self.t-10
        self.r.last_success=self.t
        for _ in range(3):
            self.t+=2;self.r._poll_once()
        self.assertTrue(self.e.s["paused"]);self.assertEqual(self.r.recovery["samples"],3)
        self.r.scan();self.t+=2;self.r._poll_once()
        self.assertFalse(self.e.s["paused"])
    def test_rate_limit_backoff_and_manual_daily_limit(self):
        self.fault(HTTPError("https://api.mexc.com",429,"limit",{},None))
        self.assertTrue(self.e.s["paused"]);self.assertIsNotNone(self.r.recovery)
        requests=self.r.quote_checks
        self.t+=20;self.r._poll_once()
        self.assertEqual(self.r.quote_checks,requests)
        self.t+=41;self.r.scan()
        self.e.roll_day(self.t);self.e.s["day_pnl"]=-self.e.s["day_start"]*self.e.r.daily_loss_fraction
        self.r._poll_once();self.assertTrue(self.e.s["paused"]);self.assertIsNone(self.r.recovery)
    def test_manual_pause_cancels_recovery(self):
        self.fault(TimeoutError());self.r.cancel_recovery();self.e.pause(True)
        self.t+=3;self.recover()
        self.assertTrue(self.e.s["paused"]);self.assertIsNone(self.r.recovery)
    def test_access_refusal_malformed_tls_never_auto_resume(self):
        for exc in (HTTPError("https://api.mexc.com",403,"blocked",{},None),
                    ValueError("invalid"),URLError(ssl.SSLCertVerificationError("bad TLS"))):
            self.e.pause(False);self.fault(exc)
            self.assertTrue(self.e.s["paused"])
            self.assertIsNone(self.r.recovery)
            self.t+=61
    def test_held_timeout_stays_paused_and_exits_when_quote_returns(self):
        self.e.queue(SYMS[0],signal(T-300),T-300,[],self.t)
        self.t+=2;self.r._poll_once();p=self.e.s["position"];self.assertIsNotNone(p)
        self.fault(TimeoutError())
        self.assertIsNone(self.r.recovery);self.assertTrue(self.e.s["paused"])
        self.t+=2;self.market.next_book=book(self.t,p["stop"]-.2,p["stop"]-.19)
        self.r._poll_once();self.assertIsNone(self.e.s["position"]);self.assertTrue(self.e.s["paused"])
    def test_pending_hard_risk_and_reset_never_resume(self):
        self.e.queue(SYMS[0],signal(T-300),T-300,[],self.t)
        self.fault(TimeoutError());self.assertIsNone(self.r.recovery);self.assertIsNone(self.e.s["pending"])
        self.e.pause(False);self.fault(TimeoutError());self.e.halt_account()
        self.t+=3;self.recover()
        self.assertTrue(self.e.s["paused"]);self.assertTrue(self.e.s["account_halted"])
        self.assertIsNone(self.r.recovery)
    def test_default_off_and_restart(self):
        self.r.auto_recover=False;self.fault(TimeoutError())
        self.assertIsNone(self.r.recovery)
        self.r.auto_recover=True;self.e.pause(False);self.fault(TimeoutError())
        self.assertIsNotNone(self.r.recovery)
        self.r.reset();self.assertIsNone(self.r.recovery);self.assertTrue(self.e.s["paused"])
    def test_phone_controls_cancel_auto_recovery_and_live_remains_locked(self):
        with tempfile.TemporaryDirectory() as root:
            bot=PhoneBot("mexc",state_dir=root,strategy="multi",smart=True,scanner=True,auto_recover=True)
            bot.runner.recovery={"since":T,"samples":1,"time_ms":None,"symbol":None}
            self.assertEqual(bot.control("pause"),200)
            self.assertIsNone(bot.runner.recovery)
            self.assertEqual(bot.control("live"),403)

class StrictProtectionTests(unittest.TestCase):
    def setup_intent(self,root):
        e=ExecutionRehearsal(Path(root)/"test.sqlite")
        oid=e.prepare("STRK_USDT","LONG","2",protection_plan=ProtectionPlan("0.05","0.048","0.056","FAIR"))
        e.dispatch_fixture(oid)
        obs=Observation(oid,"STRK_USDT","filled","2","2","2","2",True,True,0,2,True)
        stop=ProtectiveOrderFixture("stop",oid,"STRK_USDT","SELL","STOP","2","0.048","FAIR",True,True)
        target=ProtectiveOrderFixture("target",oid,"STRK_USDT","SELL","TARGET","2","0.056","FAIR",True,True)
        return e,obs,stop,target
    def test_strict_fixture_correct_and_restart_flat_ack_requires_fresh_empty(self):
        with tempfile.TemporaryDirectory() as root:
            e,obs,stop,target=self.setup_intent(root)
            self.assertEqual(e.observe_fixture(obs,ProtectionSnapshot(T,(stop,target)),T),"PROTECTED_DETAIL_FIXTURE")
            self.assertTrue(e.status()["halted"])
            e=ExecutionRehearsal(Path(root)/"test.sqlite")
            with self.assertRaises(InspectionError):e.acknowledge_flat()
            flat=replace(obs,position="0",stop_covered="0",target_covered="0",conditional_orders=0)
            self.assertEqual(e.observe_fixture(flat), "NEEDS_RECONCILIATION")
            self.assertEqual(e.observe_fixture(flat,ProtectionSnapshot(T,()),T),"CLOSED_FLAT")
            e.acknowledge_flat();self.assertFalse(e.status()["halted"])
            self.assertFalse(e.status()["live_enabled"])
    def test_wrong_side_trigger_qty_reduce_only_and_stale_snapshot_stay_locked(self):
        for change in ({"side":"BUY"},{"trigger":"0.049"},{"quantity":"1"},{"reduce_only":False},
                       {"source":"LAST"},{"active":False},{"symbol":"BTC_USDT"},{"order_id":"target"}):
            with tempfile.TemporaryDirectory() as root:
                e,obs,stop,target=self.setup_intent(root)
                self.assertEqual(e.observe_fixture(obs,ProtectionSnapshot(T,(replace(stop,**change),target)),T),
                                 "NEEDS_RECONCILIATION")
                self.assertEqual(e.status()["intents"][0]["filled"],"2")
                with self.assertRaises(InspectionError):e.acknowledge_flat()
        with tempfile.TemporaryDirectory() as root:
            e,obs,stop,target=self.setup_intent(root)
            self.assertEqual(e.observe_fixture(obs,ProtectionSnapshot(T-30,(stop,target)),T),"NEEDS_RECONCILIATION")

TOKEN="123456:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
CHAT="12345"
class FakeOpener:
    def __init__(self,result):
        self.result=result;self.calls=[]
    def open(self,req,timeout):
        self.calls.append(req)
        result=self.result
        class Response:
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self,n):return json.dumps(result).encode()
        return Response()

class FakeClient:
    destination="test-fingerprint"
    def __init__(self):self.messages=[];self.error=None
    def send(self,text):
        if self.error:raise self.error
        self.messages.append(text)

class AlertTests(unittest.TestCase):
    def setUp(self):
        self.t=T
        self.e=MexcSmartEngine(Rules())
        self.e.s["paper_account"]={"id":"default","name":"Original account","starting_balance":100}
        self.lock=threading.RLock()
    def test_telegram_uses_only_sendmessage_private_no_paid_broadcast(self):
        opener=FakeOpener({"ok":True,"result":{"chat":{"id":int(CHAT),"type":"private"}}})
        client=TelegramClient(TOKEN,CHAT,opener)
        client.send("PAPER ONLY")
        req=opener.calls[0]
        self.assertEqual(req.get_method(),"POST")
        self.assertTrue(req.full_url.endswith("/sendMessage"))
        self.assertFalse(json.loads(req.data)["allow_paid_broadcast"])
        self.assertTrue(json.loads(req.data)["protect_content"])
        with self.assertRaises(AlertError):client._request("getChat",{})
        with self.assertRaises(AlertError):TelegramClient(TOKEN,"-12345",opener)
    def test_telegram_errors_no_token_leak_and_rate_limit(self):
        opener=FakeOpener({"ok":False,"error_code":429,"parameters":{"retry_after":47},"description":TOKEN})
        client=TelegramClient(TOKEN,CHAT,opener)
        with self.assertRaises(AlertError) as err:client.send("paper")
        self.assertEqual(err.exception.retry_after,47)
        self.assertNotIn(TOKEN,str(err.exception))
    def test_private_chat_discovery_only_start_private(self):
        opener=FakeOpener({"ok":True,"result":[{"message":{"text":"/start","chat":{"id":12345,"type":"private"}}},
            {"message":{"text":"trade","chat":{"id":987,"type":"private"}}},
            {"message":{"text":"/start","chat":{"id":-1,"type":"group"}}}]})
        self.assertEqual(TelegramClient(TOKEN,opener=opener).discover_private_chats(),[CHAT])
    def test_durable_queue_restart_no_duplicates_and_retry(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"state.json";client=FakeClient()
            self.e.event("Paper LONG opened; old event before enabling.")
            worker=PaperAlertWorker(self.lock,lambda:self.e,path,client,clock=lambda:self.t)
            worker.once()
            self.assertEqual(len(client.messages),1);self.assertNotIn("old event",client.messages[0])
            self.e.event("Paper LONG opened; planned loss 0.10 USDT.")
            self.e.event("unrelated routine diagnostic")
            client.error=AlertError("Telegram rate limit; alert delivery delayed.",retry_after=61)
            worker.once();self.assertEqual(worker.status()["queued"],1)
            client.error=None
            worker=PaperAlertWorker(self.lock,lambda:self.e,path,client,clock=lambda:self.t)
            worker.once();self.assertEqual(len(client.messages),1)
            self.t+=62;worker.once();worker.once()
            self.assertEqual(len(client.messages),2)
            self.assertIn("PAPER ONLY",client.messages[1]);self.assertIn("planned loss",client.messages[1])
            self.assertEqual(worker.status()["queued"],0)
    def test_delivery_block_does_not_change_trade_state_or_hold_lock(self):
        with tempfile.TemporaryDirectory() as root:
            entered=threading.Event();release=threading.Event()
            class SlowClient(FakeClient):
                def send(self,text):
                    entered.set();release.wait(3)
                    raise AlertError("Telegram rejected the token, private chat or request.",fatal=True)
            w=PaperAlertWorker(self.lock,lambda:self.e,Path(root)/"state.json",SlowClient(),clock=lambda:self.t)
            thread=threading.Thread(target=w.once);thread.start()
            try:
                self.assertTrue(entered.wait(1))
                self.assertTrue(self.lock.acquire(timeout=.3));self.e.pause(False);self.lock.release()
                self.assertFalse(self.e.s["paused"])
            finally:release.set();thread.join(4)
            self.assertTrue(w.status()["blocked"]);self.assertFalse(self.e.s["paused"])
    def test_gap_and_destination_change(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"alerts.sqlite"
            j=AlertJournal(path,"destination")
            j.observe({"account":"default","seq":0,"events":[]})
            j.observe({"account":"default","seq":105,"events":[{"seq":105,"message":"Paper LONG opened; test"}]})
            self.assertEqual(j.counts(),(2,104))
            with self.assertRaises(AlertError):AlertJournal(path,"other")

if __name__=="__main__":unittest.main()
