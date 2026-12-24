"""Optional, outbound-only Telegram paper alerts. No exchange access or commands."""
import argparse
from contextlib import contextmanager
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from mexc_preflight import NoRedirect

POLL_SECONDS=3
MAX_QUEUE=500
MAX_RESPONSE=256_000
TOKEN_PATTERN=re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}")
CHAT_PATTERN=re.compile(r"[1-9][0-9]{0,19}")

class AlertError(Exception):
    def __init__(self, message, retry_after=30, fatal=False):
        super().__init__(message)
        self.retry_after=retry_after
        self.fatal=fatal


class TelegramClient:
    def __init__(self, token, chat_id=None, opener=None):
        if not isinstance(token,str) or not TOKEN_PATTERN.fullmatch(token):
            raise AlertError("Telegram token format invalid.",fatal=True)
        if chat_id is not None and not CHAT_PATTERN.fullmatch(str(chat_id)):
            raise AlertError("Use your own positive private-chat ID.",fatal=True)
        self._token=token
        self._chat_id=str(chat_id) if chat_id is not None else None
        self._opener=opener or build_opener(NoRedirect())

    @property
    def destination(self):
        # Avoid silently delivering an old queue to a newly configured chat.
        return hashlib.sha256((self._token+"|"+str(self._chat_id)).encode()).hexdigest()

    @staticmethod
    def _failure(code,result=None):
        if code == 429:
            try:
                delay=int((result or {}).get("parameters",{}).get("retry_after",60))
                if not 1<=delay<=604800:raise ValueError
            except (TypeError,ValueError,AttributeError,OverflowError):
                delay=60
            return AlertError("Telegram rate limit; alert delivery delayed.",retry_after=delay)
        if code in (400,401,403,404):
            return AlertError("Telegram rejected the token, private chat or request. Check local setup.",fatal=True)
        return AlertError("Telegram unavailable; queued alert retained.")

    def _request(self,method,payload):
        if method not in ("sendMessage","getUpdates"):
            raise AlertError("Unsupported Telegram operation.",fatal=True)
        # The token must be included in Telegram's URL. Never log this URL,
        # exception body, request headers, token or chat ID.
        req=Request("https://api.telegram.org/bot"+self._token+"/"+method,
                    data=json.dumps(payload).encode(),method="POST",
                    headers={"Content-Type":"application/json","Accept":"application/json"})
        try:
            with self._opener.open(req,timeout=8) as response:
                raw=response.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE:raise ValueError("Oversized response")
            result=json.loads(raw)
        except HTTPError as exc:
            try:
                body=json.loads(exc.read(MAX_RESPONSE))
            except Exception:
                body=None
            raise self._failure(exc.code,body) from None
        except Exception:
            raise AlertError("Telegram connection unavailable; queued alert retained.") from None
        if not isinstance(result,dict) or result.get("ok") is not True:
            code=result.get("error_code") if isinstance(result,dict) else None
            raise self._failure(code,result if isinstance(result,dict) else None)
        return result.get("result")

    def send(self,text):
        if self._chat_id is None:raise AlertError("Private chat not configured.",fatal=True)
        result=self._request("sendMessage",{"chat_id":self._chat_id,"text":text[:4000],
                       "protect_content":True,"allow_paid_broadcast":False})
        if (not isinstance(result,dict) or not isinstance(result.get("chat"),dict)
                or str(result["chat"].get("id"))!=self._chat_id or result["chat"].get("type")!="private"):
            raise AlertError("Telegram delivery acknowledgement unexpected; check local chat setup.",fatal=True)
        return True

    def discover_private_chats(self):
        # Setup helper only, never runs as an inbound command listener.
        updates=self._request("getUpdates",{"timeout":0,"limit":100,"allowed_updates":["message"]})
        if not isinstance(updates,list):raise AlertError("Unexpected setup response.",fatal=True)
        ids=set()
        for u in updates:
            message=u.get("message") if isinstance(u,dict) else None
            if not isinstance(message,dict) or message.get("text")!="/start":continue
            chat=message.get("chat",{})
            if isinstance(chat,dict) and chat.get("type")=="private" and CHAT_PATTERN.fullmatch(str(chat.get("id",""))):
                ids.add(str(chat["id"]))
        return sorted(ids)


def is_alert(message):
    """Send only selected internally generated paper status events."""
    if not isinstance(message,str):return False
    lower=message.lower()
    return (message.startswith(("Paper LONG opened;","Paper SHORT opened;","Paper position closed:",
                               "Account equity protection triggered","Paper auto-recovery ",
                               "Paper exit triggered","Combined paper daily loss cutoff","New entries paused;","New paper entries enabled."))
            or ("paused" in lower and any(x in lower for x in
                ("market-data","quote","market data","rate limit","refused access","scanner","candle","mexc","perpetual"))))


class AlertJournal:
    """A bounded local queue; no tokens or chat IDs saved. SQLite operations
    are independent from trading state. Uncertain delivery may be retried, so
    alert labels are stable, but Telegram delivery is not exactly-once.
    """
    def __init__(self,path,destination):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), destination TEXT NOT NULL, dropped INTEGER NOT NULL DEFAULT 0)")
            db.execute("INSERT OR IGNORE INTO meta(id,destination) VALUES(1,?)",(destination,))
            if db.execute("SELECT destination FROM meta WHERE id=1").fetchone()[0]!=destination:
                raise AlertError("Alert destination changed; keep or archive the old queue before using a new bot/chat.",fatal=True)
            db.execute("CREATE TABLE IF NOT EXISTS cursors (account TEXT PRIMARY KEY, seq INTEGER NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS outbox(
                id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, seq INTEGER NOT NULL,
                text TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                UNIQUE(account,seq))""")

    @contextmanager
    def tx(self):
        db=sqlite3.connect(self.path,timeout=2,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:db.close()

    @staticmethod
    def _add(db,account,seq,text):
        db.execute("INSERT OR IGNORE INTO outbox(account,seq,text) VALUES(?,?,?)",(account,seq,text[:4000]))

    def observe(self,snapshot):
        account,seq=snapshot["account"],snapshot["seq"]
        label=snapshot.get("label") or (account if account=="default" else account[:8])
        with self.tx() as db:
            row=db.execute("SELECT seq FROM cursors WHERE account=?",(account,)).fetchone()
            if row is None:
                # First observation deliberately skips historical paper alerts.
                db.execute("INSERT INTO cursors VALUES(?,?)",(account,seq))
                self._add(db,account,-1,f"Futures Sentinel · PAPER ONLY\nAlert monitoring started for virtual account {label}. No real orders enabled.")
                self._trim(db)
                return
            last=row[0]
            if seq<last:
                # Restoring an older state file must not replay old notifications.
                return
            events=sorted((x for x in snapshot["events"] if type(x.get("seq")) is int and last<x["seq"]<=seq),
                          key=lambda x:x["seq"])
            expected=last+1
            dropped=0
            for event in events:
                number=event["seq"]
                if number<expected:continue
                dropped+=number-expected
                expected=number+1
                if is_alert(event.get("message")):
                    symbol=event.get("symbol")
                    market=f" · {symbol}" if isinstance(symbol,str) and re.fullmatch(r"[A-Za-z0-9]{2,20}_(USDT|PERP)",symbol) else ""
                    self._add(db,account,number,f"Futures Sentinel · PAPER ONLY\nAccount {label}{market} · Event {number}\n{event['message']}")
            dropped+=max(0,seq-expected+1)
            if dropped:
                db.execute("UPDATE meta SET dropped=dropped+? WHERE id=1",(dropped,))
            db.execute("UPDATE cursors SET seq=? WHERE account=?",(seq,account))
            self._trim(db)

    def report_once(self,seq,text):
        """Persist a unique comparison summary independently of event cursors."""
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS reports (seq INTEGER PRIMARY KEY)")
            inserted=db.execute("INSERT OR IGNORE INTO reports(seq) VALUES(?)",(seq,)).rowcount
            if inserted:self._add(db,"comparison-report",seq,text)
            self._trim(db)

    @staticmethod
    def _trim(db):
        excess=max(0,db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]-MAX_QUEUE)
        if excess:
            db.execute("DELETE FROM outbox WHERE id IN (SELECT id FROM outbox ORDER BY id LIMIT ?)",(excess,))
            db.execute("UPDATE meta SET dropped=dropped+? WHERE id=1",(excess,))

    def head(self,now):
        with self.tx() as db:
            row=db.execute("SELECT * FROM outbox ORDER BY id LIMIT 1").fetchone()
            return dict(row) if row and row["next_try"]<=now else None

    def delivered(self,item):
        with self.tx() as db:db.execute("DELETE FROM outbox WHERE id=?",(item["id"],))

    def delay(self,item,now,delay):
        with self.tx() as db:db.execute("UPDATE outbox SET attempts=attempts+1,next_try=? WHERE id=?",(now+delay,item["id"]))

    def counts(self):
        with self.tx() as db:
            return db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],db.execute("SELECT dropped FROM meta WHERE id=1").fetchone()[0]


class PaperAlertWorker:
    def __init__(self,lock,get_engine,state_path,client,clock=time.time):
        self.lock=lock;self.get_engine=get_engine;self.client=client;self.clock=clock
        self.journal=AlertJournal(Path(state_path).with_suffix(".alerts.sqlite"),client.destination)
        self._status={"enabled":True,"sent":0,"queued":0,"dropped":0,"error":None,"blocked":False}
        self.blocked=False
        self.observe()

    def snapshot(self):
        with self.lock:
            s=self.get_engine().s
            return {"account":s["paper_account"]["id"],"seq":s["event_seq"],
                    "events":[dict(x) for x in s["events"]]}

    def observe(self):
        self.journal.observe(self.snapshot())

    def status(self):
        return dict(self._status)

    def once(self):
        # Copy the paper state briefly, then release the lock before any
        # SQLite or HTTP operation. Alert failure never changes order state.
        self.observe()
        now=self.clock()
        item=None if self.blocked else self.journal.head(now)
        error=self._status["error"]
        sent=self._status["sent"]
        if item:
            try:
                self.client.send(item["text"])
                self.journal.delivered(item)
                sent+=1;error=None
            except AlertError as exc:
                error=str(exc)
                delay=max(exc.retry_after,min(300,30*2**min(item["attempts"],4)))
                self.journal.delay(item,now,delay)
                if exc.fatal:self.blocked=True
            except Exception:
                # Unexpected transport behavior is not a trading error.
                error="Alert delivery failed; queued alert retained."
                self.journal.delay(item,now,60)
        queued,dropped=self.journal.counts()
        self._status={"enabled":True,"sent":sent,"queued":queued,"dropped":dropped,"error":error,"blocked":self.blocked}

    def loop(self,stop):
        while not stop.is_set():
            try:self.once()
            except Exception:
                self._status={**self._status,"error":"Local alert journal unavailable. Paper trading is independent."}
            stop.wait(POLL_SECONDS)


def make_alert_worker(lock,get_engine,state_path,interactive=False):
    if os.getenv("BOT_TELEGRAM","0")!="1":return None
    token=os.getenv("BOT_TELEGRAM_TOKEN","")
    chat=os.getenv("BOT_TELEGRAM_CHAT_ID","")
    if interactive and not token:token=getpass.getpass("Telegram bot token (local only): ")
    if interactive and not chat:chat=input("Your Telegram private chat ID: ").strip()
    return PaperAlertWorker(lock,get_engine,state_path,TelegramClient(token,chat))


def main():
    parser=argparse.ArgumentParser(description="Local Telegram setup for paper alerts; no account keys.")
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--discover-chat",action="store_true")
    group.add_argument("--test-alert",action="store_true")
    args=parser.parse_args()
    try:
        token=os.getenv("BOT_TELEGRAM_TOKEN") or getpass.getpass("Telegram bot token (local only): ")
        if args.discover_chat:
            ids=TelegramClient(token).discover_private_chats()
            print("Private chat IDs from /start:",", ".join(ids) if ids else "none; open your own bot and send /start first")
        else:
            chat=os.getenv("BOT_TELEGRAM_CHAT_ID") or input("Your Telegram private chat ID: ").strip()
            TelegramClient(token,chat).send("Futures Sentinel · PAPER ONLY\nThis is your requested notification test. No real trade.")
            print("Telegram test alert delivered.")
    except AlertError as exc:
        print(str(exc))
        raise SystemExit(1) from None

if __name__=="__main__":main()
