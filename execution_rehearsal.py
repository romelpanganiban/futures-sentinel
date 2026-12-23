"""Offline execution-state rehearsal, intentionally not an exchange adapter.

Durable client intent, an uncertainty latch and fixture reconciliation are
first steps toward eventual venue integration. There is no network transport
or mainnet submission method, and a fixture cannot establish actual protection.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import uuid

from mexc_preflight import positive, number, symbol_ok, format_d, InspectionError

TERMINAL=("REJECTED_FLAT","CLOSED_FLAT")
STATUSES=("unknown","pending","partial","filled","rejected","cancelled")

@dataclass(frozen=True)
class Observation:
    # Fixture representation only. Real venue parsing/independent verification
    # of ordinary/conditional orders, fills, and actual position is future work.
    client_id:str
    symbol:str
    order_status:str
    filled:str
    position:str
    stop_covered:str
    target_covered:str
    stop_reduce_only:bool
    target_reduce_only:bool
    regular_orders:int
    conditional_orders:int
    complete_snapshot:bool

class ExecutionRehearsal:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self._tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS intents(
                id TEXT PRIMARY KEY,symbol TEXT NOT NULL,side TEXT NOT NULL,
                qty TEXT NOT NULL,status TEXT NOT NULL,filled TEXT NOT NULL DEFAULT '0')""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_active_intent
                ON intents((1)) WHERE status NOT IN ('REJECTED_FLAT','CLOSED_FLAT')""")
            db.execute("CREATE TABLE IF NOT EXISTS flags(id INTEGER PRIMARY KEY CHECK(id=1),halted INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO flags VALUES (1,0)")
            db.execute("CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, note TEXT NOT NULL)")

    @contextmanager
    def _tx(self):
        db=sqlite3.connect(self.path,timeout=5,isolation_level=None)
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
    def _event(db,client_id,note,halt=False):
        db.execute("INSERT INTO events(id,note) VALUES (?,?)",(client_id,note))
        if halt:db.execute("UPDATE flags SET halted=1 WHERE id=1")

    def prepare(self,symbol,side,qty,client_id=None):
        """Durable offline intent. No exchange payload or transport."""
        symbol_ok(symbol);q=positive(qty)
        if side not in ("LONG","SHORT"):raise InspectionError("Unsupported side.")
        client_id=client_id or uuid.uuid4().hex
        if not isinstance(client_id,str) or len(client_id)!=32 or any(c not in "0123456789abcdef" for c in client_id):
            raise InspectionError("Expected unique 32-digit hexadecimal rehearsal ID.")
        with self._tx() as db:
            if db.execute("SELECT halted FROM flags WHERE id=1").fetchone()[0]:
                raise InspectionError("Emergency halt latched; review first.")
            if db.execute("SELECT 1 FROM intents WHERE id=? OR status NOT IN ('REJECTED_FLAT','CLOSED_FLAT')",(client_id,)).fetchone():
                raise InspectionError("Duplicate or existing active intent.")
            db.execute("INSERT INTO intents(id,symbol,side,qty,status) VALUES (?,?,?,?,?)",
                       (client_id,symbol,side,format_d(q),"PREPARED"))
            self._event(db,client_id,"Intent persisted before simulated submission.")
        return client_id

    def dispatch_fixture(self,client_id):
        """Persist ambiguous state BEFORE the simulated external action.

        Never retry this call after uncertain delivery. No actual action exists.
        """
        with self._tx() as db:
            row=db.execute("SELECT * FROM intents WHERE id=?",(client_id,)).fetchone()
            if db.execute("SELECT halted FROM flags WHERE id=1").fetchone()[0] or not row or row["status"]!="PREPARED":
                raise InspectionError("Dispatch rejected: halted, unknown, or already dispatched.")
            db.execute("UPDATE intents SET status='DISPATCH_UNKNOWN' WHERE id=?",(client_id,))
            self._event(db,client_id,"Dispatch recorded as uncertain; await fixture reconciliation.",True)

    def observe_fixture(self,o):
        """Reconcile a strictly checked fixture; never treats ack alone as a fill."""
        if not isinstance(o,Observation):raise InspectionError("Expected offline observation fixture.")
        with self._tx() as db:
            row=db.execute("SELECT * FROM intents WHERE id=?",(o.client_id,)).fetchone()
            if not row or row["status"] in TERMINAL or row["status"]=="PREPARED":
                self._event(db,o.client_id,"Unknown, terminal or not-dispatched observation; halt.",True)
                return "HALTED"
            try:
                filled=number(o.filled,Decimal(0));pos=number(o.position,Decimal(0))
                stop=number(o.stop_covered,Decimal(0));target=number(o.target_covered,Decimal(0))
                qty=positive(row["qty"])
                if (o.symbol!=row["symbol"] or o.order_status not in STATUSES
                    or filled<number(row["filled"]) or filled>qty or pos>filled
                    or stop>pos or target>pos or any(type(n) is not int or n<0 for n in (o.regular_orders,o.conditional_orders))
                    or type(o.stop_reduce_only) is not bool or type(o.target_reduce_only) is not bool
                    or o.complete_snapshot is not True):
                    raise InspectionError("Inconsistent or incomplete fixture.")
                if o.order_status=="unknown":raise InspectionError("Ambiguous submission.")
                if o.order_status=="filled" and filled!=qty:raise InspectionError("Reported full fill does not match intent.")
                if o.order_status=="rejected" and filled!=0:raise InspectionError("Rejected order reported a fill.")
                if o.order_status=="partial" and not Decimal(0)<filled<qty:raise InspectionError("Partial fill out of bounds.")
                if o.order_status in ("rejected","cancelled","filled") and pos==0 and o.regular_orders==0 and o.conditional_orders==0:
                    status="REJECTED_FLAT" if filled==0 else "CLOSED_FLAT"
                elif pos>0 and filled==qty and o.order_status=="filled" and pos==filled and stop==pos and target==pos and o.stop_reduce_only and o.target_reduce_only and o.regular_orders==0 and o.conditional_orders==2:
                    status="PROTECTED_FIXTURE"
                elif pos>0:
                    status="PARTIAL_OR_UNPROTECTED"
                else:status="AWAITING_RECONCILIATION"
                db.execute("UPDATE intents SET status=?,filled=? WHERE id=?",(status,format_d(filled),o.client_id))
                self._event(db,o.client_id,status,halt=status not in TERMINAL)
                return status
            except (ValueError,TypeError,KeyError):
                db.execute("UPDATE intents SET status='NEEDS_RECONCILIATION' WHERE id=?",(o.client_id,))
                self._event(db,o.client_id,"Inconsistent or incomplete fixture; no retry.",True)
                return "NEEDS_RECONCILIATION"

    def halt(self):
        with self._tx() as db:self._event(db,None,"Manual emergency halt.",True)

    def acknowledge_flat(self):
        # Only offline fixtures can reach this gate. No actual trade authorization.
        with self._tx() as db:
            if db.execute("SELECT 1 FROM intents WHERE status NOT IN ('REJECTED_FLAT','CLOSED_FLAT')").fetchone():
                raise InspectionError("Unresolved intent; acknowledgement refused.")
            db.execute("UPDATE flags SET halted=0 WHERE id=1")
            self._event(db,None,"Offline halt acknowledged; no actual order permission.")

    def status(self):
        with self._tx() as db:
            return {"mode":"OFFLINE_REHEARSAL","live_enabled":False,
                    "halted":bool(db.execute("SELECT halted FROM flags WHERE id=1").fetchone()[0]),
                    "intents":[dict(r) for r in db.execute("SELECT * FROM intents")],
                    "events":[dict(r) for r in db.execute("SELECT * FROM events ORDER BY seq")]}

def demo():
    import json
    with tempfile.TemporaryDirectory() as root:
        e=ExecutionRehearsal(Path(root)/"demo.sqlite")
        oid=e.prepare("STRK_USDT","LONG","2")
        e.dispatch_fixture(oid)
        e.observe_fixture(Observation(oid,"STRK_USDT","partial","1","1","0","0",False,False,1,0,True))
        # Demonstrates why another entry must remain locked after partial fill.
        print(json.dumps(e.status(),indent=2))

if __name__=="__main__":demo()
