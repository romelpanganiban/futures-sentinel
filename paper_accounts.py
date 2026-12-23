"""Persistent, isolated paper accounts. No exchange credentials or live actions."""
import json
import math
import os
import re
import uuid
from contextlib import contextmanager
from pathlib import Path

from engine import Rules

DEFAULT_ID = "default"
MAX_ACCOUNTS = 50


def scope_path(state_dir, feed, symbol, strategy, scanner=False):
    return Path(state_dir) / (f"{feed}_{'SMART' if scanner=='smart' else 'WATCHLIST' if scanner else symbol if feed != 'demo' else 'DEMO'}" +
                              ("_multi" if strategy == "multi" else "") + ".json")


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
    os.replace(temp, path)


@contextmanager
def scope_lease(path):
    """One running process per state scope; OS releases the lock on exit/crash."""
    lockfile = path.with_suffix(".lock")
    lockfile.parent.mkdir(parents=True, exist_ok=True)
    with lockfile.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("This paper state is already in use by another bot.") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class AccountError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class PaperAccounts:
    """Caller holds the bot's RLock and process scope lease for mutations."""
    def __init__(self, legacy_path, engine_class):
        self.legacy_path = Path(legacy_path)
        self.directory = self.legacy_path.with_suffix(".accounts")
        self.selection = self.directory / "active.json"
        self.engine_class = engine_class
        self.active_id = DEFAULT_ID
        self.engine = None
        self.reload()

    def path(self, account_id):
        if account_id == DEFAULT_ID:
            return self.legacy_path
        if not isinstance(account_id, str) or not re.fullmatch(r"[0-9a-f]{32}", account_id):
            raise AccountError("Invalid account ID.")
        return self.directory / (account_id + ".json")

    def _new_engine(self, account_id, name, balance):
        engine = self.engine_class(Rules(starting_balance=balance))
        engine.s["paper_account"] = {"id": account_id, "name": name, "starting_balance": balance}
        return engine

    def _load(self, account_id, allow_new=False):
        path = self.path(account_id)
        if not path.exists():
            if account_id == DEFAULT_ID and allow_new:
                return self._new_engine(DEFAULT_ID, "Original account", 100.0)
            raise AccountError("Paper account not found.", 404)
        state = json.loads(path.read_text(encoding="utf-8"))
        meta = state.get("paper_account")
        if meta is None and account_id == DEFAULT_ID:
            # Original releases always started at 100; preserve all other state.
            meta = {"id": DEFAULT_ID, "name": "Original account", "starting_balance": 100.0}
            state["paper_account"] = meta
        if not isinstance(meta, dict) or meta.get("id") != account_id:
            raise AccountError("Invalid saved account metadata; no history was reset.", 409)
        name, balance = self._validate(meta.get("name"), meta.get("starting_balance"))
        return self.engine_class(Rules(starting_balance=balance), state)

    @staticmethod
    def _validate(name, balance):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64 or any(ord(c) < 32 for c in name):
            raise AccountError("Enter an account name (1–64 characters).")
        if isinstance(balance, bool) or not isinstance(balance, (int, float)):
            raise AccountError("Starting balance must be a number.")
        if not (0 < balance <= 1_000_000) or not math.isfinite(balance):
            raise AccountError("Starting balance must be greater than 0 and at most 1,000,000 virtual currency units.")
        return name.strip(), float(balance)

    def reload(self):
        self.active_id = DEFAULT_ID
        if self.selection.exists():
            self.active_id = json.loads(self.selection.read_text(encoding="utf-8"))["id"]
        self.engine = self._load(self.active_id, allow_new=not self.selection.exists())
        self.engine.pause(True)

    def save(self):
        atomic_json(self.path(self.active_id), self.engine.s)

    def create(self, name, balance):
        name, balance = self._validate(name, balance)
        if len(self._ids()) >= MAX_ACCOUNTS:
            raise AccountError("Paper account limit reached (50 per market/strategy).", 409)
        account_id = uuid.uuid4().hex
        engine = self._new_engine(account_id, name, balance)
        atomic_json(self.path(account_id), engine.s)
        return account_id

    def _ids(self):
        ids = [DEFAULT_ID]
        ids.extend(sorted(p.stem for p in self.directory.glob("*.json")
                          if re.fullmatch(r"[0-9a-f]{32}", p.stem)))
        return ids

    def select(self, account_id, expected_id):
        if expected_id != self.active_id:
            raise AccountError("Active account changed. Refresh and try again.", 409)
        if account_id == self.active_id:
            return
        current = self.engine.s
        if not current["paused"] or current["position"] is not None or current["pending"] is not None:
            raise AccountError("Pause entries and wait until there is no open position or pending order before switching.", 409)
        target = self._load(account_id, allow_new=False)
        if target.s["position"] is not None or target.s["pending"] is not None:
            raise AccountError("Selected account has an unresolved simulated position or pending order.", 409)
        target.pause(True)
        self.save()
        atomic_json(self.path(account_id), target.s)
        atomic_json(self.selection, {"id": account_id})
        self.active_id, self.engine = account_id, target

    def summaries(self):
        result = []
        for account_id in self._ids():
            try:
                engine = self.engine if account_id == self.active_id else self._load(account_id)
                meta = engine.s["paper_account"]
                equity = engine.equity()
                result.append({**meta, "equity": equity,
                               "net_pnl": equity - engine.r.starting_balance,
                               "trade_count": len(engine.s["trades"]),
                               "max_drawdown": engine.s["max_drawdown"],
                               "active": account_id == self.active_id,
                               "has_position": engine.s["position"] is not None})
            except (AccountError, OSError, ValueError, KeyError, TypeError):
                # Preserve broken archived files and flag them instead of overwriting.
                result.append({"id": account_id, "name": "Unavailable saved account", "active": False,
                               "unavailable": True})
        return result

    def status_fields(self):
        return {"active_account_id": self.active_id, "paper_accounts": self.summaries()}
