"""Experimental public MEXC USDT-perpetual paper scanner.

REST only; no credentials or order endpoints. A separate worker polls a
timestamped full order-book snapshot of the active/queued contract. It does
not hold the account lock during network I/O.
"""
from dataclasses import dataclass, replace, asdict
from decimal import Decimal
import json
import math
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from engine import Candle, Rules
from market import valid_feed_symbol, describe_feed_error
from mexc_preflight import NoRedirect
from smart import Quote, SmartEngine, SmartRunner, MIN_VOLUME, QUOTE_AGE, tick_candle

BASE = "https://api.mexc.com"
QUOTE_INTERVAL = 2
CANDLE_BATCH = 36
CANDLE_INTERVAL = .25  # <=4 starts/second, separate from the depth worker
API_TAKER_ESTIMATE = .0008
MAX_BYTES = 16_000_000


def positive(value):
    if isinstance(value, bool):
        raise ValueError("Invalid numeric field.")
    v = float(value)
    if not math.isfinite(v) or not 0 < v <= 1e30:
        raise ValueError("Expected positive finite market value.")
    return v


def product(*parts):
    value = float(math.prod(Decimal(str(v)) for v in parts))
    return positive(value)


@dataclass(frozen=True)
class Contract:
    size: float
    step: float
    minimum: float
    maximum: float

    @property
    def base_step(self):
        return product(self.size, self.step)

    @property
    def base_minimum(self):
        return product(self.size, self.minimum)

    @property
    def base_maximum(self):
        return product(self.size, self.maximum)


def parse_catalog(details, tickers, now):
    """Only active linear USDT perpetuals with valid lot metadata can enter."""
    if not isinstance(details, list) or not isinstance(tickers, list):
        raise ValueError("Expected complete contract and ticker lists.")
    turnover, contracts, volumes = {}, {}, {}
    for row in tickers:
        if not isinstance(row, dict) or not valid_feed_symbol("mexc", row.get("symbol")):
            continue
        symbol = row["symbol"]
        if symbol in volumes:
            raise ValueError("Duplicate ticker.")
        try:
            v = float(row["amount24"])
            ts = row["timestamp"]
            if isinstance(row["amount24"], bool) or not math.isfinite(v) or v < 0 or type(ts) is not int or not -2 <= now-ts/1000 <= 120:
                raise ValueError("Unavailable turnover.")
            volumes[symbol] = v
        except (KeyError, TypeError, ValueError, OverflowError):
            volumes[symbol] = None
    for row in details:
        if not isinstance(row, dict) or not valid_feed_symbol("mexc", row.get("symbol")):
            continue
        if (type(row.get("state")) is not int or row["state"] != 0 or
                row.get("futureType") != 1 or row.get("quoteCoin") != "USDT" or
                row.get("settleCoin") != "USDT" or row.get("isHidden") is True or
                row.get("preMarket") is True):
            continue
        symbol = row["symbol"]
        if symbol in turnover:
            raise ValueError("Duplicate perpetual contract.")
        turnover[symbol] = None
        try:
            spec = Contract(*(positive(row[k]) for k in ("contractSize", "volUnit", "minVol", "maxVol")))
            if spec.minimum > spec.maximum or spec.step > spec.maximum:
                raise ValueError("Invalid contract size bounds.")
            # Validate converted base-asset units before allowing the contract.
            _ = spec.base_step, spec.base_minimum, spec.base_maximum
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        contracts[symbol] = spec
        turnover[symbol] = volumes.get(symbol) if row.get("apiAllowed") is not False else None
    if not turnover:
        raise ValueError("No active USDT perpetual markets.")
    return turnover, contracts


def parse_klines(data, now, seconds=300):
    fields = ("time", "open", "high", "low", "close", "vol")
    if not isinstance(data, dict) or not all(isinstance(data.get(f), list) for f in fields):
        raise ValueError("Invalid MEXC kline arrays.")
    if len({len(data[f]) for f in fields}) != 1 or len(data["time"]) > 2000:
        raise ValueError("Mismatched kline arrays.")
    result = []
    for stamp, o, h, l, c, v in zip(*(data[f] for f in fields)):
        if type(stamp) is not int or stamp % seconds or any(isinstance(x, bool) for x in (o,h,l,c,v)):
            raise ValueError("Misaligned MEXC candle.")
        bar = Candle(stamp, *(float(x) for x in (o,h,l,c,v)))
        if not bar.valid():
            raise ValueError("Invalid MEXC candle.")
        if stamp+seconds <= now:
            result.append(bar)
    result.sort(key=lambda x: x.time)
    if len({b.time for b in result}) != len(result):
        raise ValueError("Duplicate MEXC candles.")
    return result


@dataclass(frozen=True)
class MexcQuote(Quote):
    spec: Contract


def parse_depth(data, symbol, spec, now):
    if not valid_feed_symbol("mexc", symbol) or not isinstance(data, dict) or not isinstance(spec, Contract):
        raise ValueError("Invalid contract book.")
    if data.get("symbol", symbol) != symbol:
        raise ValueError("Book symbol mismatch.")
    def levels(rows):
        if not isinstance(rows, list) or not rows or len(rows) > 20:
            raise ValueError("Missing order book side.")
        result = {}
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError("Invalid book level.")
            price, qty = positive(row[0]), positive(row[1])
            if price in result:
                raise ValueError("Duplicate book level.")
            result[price] = product(qty, spec.size)
        return result
    bids, asks = levels(data["bids"]), levels(data["asks"])
    bid, ask = max(bids), min(asks)
    q = MexcQuote(symbol, data["timestamp"], bid, ask, bids[bid], asks[ask], spec)
    if not q.fresh(now):
        raise ValueError("Stale, future-dated or crossed MEXC order book.")
    return q


class MexcMarket:
    """Strict public GET allowlist; no redirects, signing or private endpoints."""
    def __init__(self, opener=None, clock=time.time):
        self.opener = opener or build_opener(NoRedirect())
        self.clock = clock
        self.pacer = threading.Lock()
        self.next_candle_request = 0.
        self.candle_backoff_until = 0.
        self.candle_backoff_code = 429

    def _get(self, endpoint, symbol=None, params=None):
        static = {"catalog": "/api/v1/contract/detail", "ticker": "/api/v1/contract/ticker"}
        dynamic = {"kline": "/api/v1/contract/kline/", "depth": "/api/v1/contract/depth/"}
        if endpoint in static and symbol is None:
            path = static[endpoint]
        elif endpoint in dynamic and valid_feed_symbol("mexc", symbol):
            path = dynamic[endpoint] + symbol
        else:
            raise ValueError("Only public futures market endpoints are allowed.")
        req = Request(BASE + path + ("?" + urlencode(params) if params else ""),
                      headers={"Accept": "application/json", "User-Agent": "FuturesSentinel-Paper/1"},
                      method="GET")
        with self.opener.open(req, timeout=4 if endpoint == "depth" else 8) as response:
            raw = response.read(MAX_BYTES+1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Oversized public response.")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("success") is not True or data.get("code") != 0:
            # Keep public non-success responses fail closed; recognize explicit throttling.
            if isinstance(data, dict):
                code = data.get("code")
                if code in (429, 501, 510) or "too many requests" in str(data.get("message", "")).lower():
                    raise HTTPError(req.full_url, 429, "Market data rate limit or busy", {}, None)
                if code in (401, 403, 451, 511):
                    raise HTTPError(req.full_url, 403, "Market data access refused", {}, None)
            raise ValueError("MEXC rejected public market-data request.")
        return data["data"]

    def catalog(self):
        details = self._get("catalog")
        tickers = self._get("ticker")
        return parse_catalog(details, tickers, self.clock())

    def candles(self, symbol, last, now, interval="5m"):
        if interval != "5m":
            raise ValueError("Smart MEXC requires 5m candles.")
        end = now//300*300
        start = last+300 if last else end-720*300
        if start >= end:
            start = end-300
        if end-start > 980*300:
            raise ValueError("MEXC candle gap exceeds recovery window.")
        with self.pacer:
            if time.monotonic() < self.candle_backoff_until:
                raise HTTPError(BASE, self.candle_backoff_code, "Local market-data backoff", {}, None)
            time.sleep(max(0, self.next_candle_request-time.monotonic()))
            self.next_candle_request = time.monotonic()+CANDLE_INTERVAL
        try:
            data = self._get("kline", symbol, {"interval": "Min5", "start": start, "end": end-1})
        except HTTPError as exc:
            if exc.code in (401, 403, 429, 451):
                with self.pacer:
                    self.candle_backoff_until = time.monotonic()+60
                    self.candle_backoff_code = exc.code
            raise
        bars = parse_klines(data, now)
        if not bars or bars[-1].time != end-300:
            raise ValueError("Latest completed MEXC candle unavailable.")
        if any(b.time < start for b in bars):
            raise ValueError("MEXC returned candles outside the requested window.")
        return [b for b in bars if b.time > last]

    def quote(self, symbol, spec):
        book = self._get("depth", symbol, {"limit": 5})
        return parse_depth(book, symbol, spec, self.clock())


class MexcSmartEngine(SmartEngine):
    wallet_currency = "USDT"
    symbol_feed = "mexc"
    default_symbol = "BTC_USDT"

    def __init__(self, rules=None, state=None):
        # Published API taker schedule is a research estimate; not an account fee quote.
        r = rules or Rules()
        p = (state or {}).get("position")
        r = replace(r, fee=float(p.get("modeled_fee", max(r.fee, API_TAKER_ESTIMATE))) if p else max(r.fee, API_TAKER_ESTIMATE))
        super().__init__(r, state)

    def on_quote(self, q, now, entries_ready):
        if not isinstance(q, MexcQuote):
            return False
        p = self.s["position"]
        if p and p.get("contract") != asdict(q.spec):
            self.pause(True)
            self.event("Contract lot metadata changed; paper position requires review.", int(now))
            return False
        return super().on_quote(q, now, entries_ready)

    def _open_quote(self, q, now, pending, entry, size):
        self._open(tick_candle(entry, now), pending,
                   max_qty=min(size, q.spec.base_maximum),
                   qty_step=q.spec.base_step, min_qty=q.spec.base_minimum)
        if self.s["position"]:
            self.s["position"].update(contract=asdict(q.spec), modeled_fee=self.r.fee)
        else:
            self.event("MEXC paper entry skipped: risk, gap, minimum size or displayed liquidity gate.", int(now))

    def _exit_reason(self, p, reason):
        # If a trigger was missed because top-level liquidity was too small,
        # remain committed to exiting, even if price subsequently recovers.
        if reason == "Account equity floor":
            return reason
        return p.get("exit_requested") or reason

    def _exit_quote(self, q, c, raw, reason):
        p = self.s["position"]
        size = q.bid_size if p["direction"] == 1 else q.ask_size
        if size < p["qty"]:
            if not p.get("exit_requested"):
                self.event("Paper exit triggered but displayed top-of-book size is insufficient; awaiting a full-size quote.", c.time)
                self.pause(True)
            p["exit_requested"] = reason
            if reason == "Account equity floor":
                self.halt_account(c.time)
            return False
        return super()._exit_quote(q, c, raw, reason)


class MexcSmartRunner(SmartRunner):
    scan_interval = 5  # after a paced batch; does not increase per-second request cap

    def __init__(self, lock, get_engine, save, review=None, min_volume=MIN_VOLUME,
                 market=None, clock=time.time, auto_recover=False):
        self.market = market or MexcMarket(clock=clock)
        super().__init__(lock, get_engine, save, review, min_volume,
                         fetch=self.market.candles, clock=clock)
        self.contracts = {}
        self.last_depth_success = None
        self.depth_backoff_until = 0
        self.quote_checks = 0
        self.exit_checks = 0
        self.last_depth_latency = None
        self.auto_recover = bool(auto_recover)
        self.recovery = None

    def cancel_recovery(self):
        """Call under the state lock on explicit controls or non-eligible faults."""
        self.recovery = None

    def _pause(self, e, reason, now):
        # Scanner errors, invalid metadata, stale/uncertain positions and shutdown
        # deliberately remain manual-review situations.
        self.cancel_recovery()
        super()._pause(e,reason,now)

    @staticmethod
    def _transient_depth_fault(exc):
        if isinstance(exc, HTTPError):
            return exc.code in (429, 502, 503, 504)
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, ssl.SSLError):
            return False
        # Do not interpret authorization, invalid data or TLS errors as temporary.
        return isinstance(reason,(TimeoutError,ConnectionResetError,ConnectionAbortedError))

    def _depth_fault(self,e,exc,now):
        note=describe_feed_error(exc)+" Paper entries paused."
        recoverable=(self.auto_recover and self._transient_depth_fault(exc)
                     and not e.s["position"] and not e.s["pending"] and not e.s["account_halted"]
                     and (not e.s["paused"] or self.recovery is not None))
        if recoverable:
            first=self.recovery is None
            self.recovery={"since":now,"samples":0,"symbol":None,"time_ms":None}
            # Do NOT call _connection(False), which cancels auto-recovery.
            self.connected=False;self.ws_error=note
            self.last_quote_ms.clear()
            super()._pause(e,note,now)
            if first:
                e.event("Paper auto-recovery waiting: temporary quote failure while flat.",int(now))
                self.save()
        else:
            self._connection(False,note)

    def _consider_recovery(self,e,q,now):
        r=self.recovery
        if not r:
            return
        if (not e.s["paused"] or e.s["position"] or e.s["pending"] or
                e.s["account_halted"] or e.floor_reached(e.s["balance"])):
            self.cancel_recovery()
            return
        e.roll_day(now)
        if e.s["day_pnl"]<=-e.s["day_start"]*e.r.daily_loss_fraction:
            self.cancel_recovery()
            e.event("Paper auto-recovery refused: daily risk limit.",int(now));self.save()
            return
        # Require independent timestamped samples of one eligible symbol after
        # the most recent outage, plus healthy closed-candle scanner state.
        if (q.symbol not in self.eligible() or q.time_ms/1000 < r["since"]
                or now-q.time_ms/1000 > 3 or q.spread > .003):
            r.update(samples=0,symbol=None,time_ms=None)
            return
        if r["symbol"]!=q.symbol:
            r.update(samples=0,symbol=q.symbol,time_ms=None)
        if r["time_ms"] is not None and q.time_ms-r["time_ms"]>10_000:
            r.update(samples=0,time_ms=None)
        if r["time_ms"] is None or q.time_ms>r["time_ms"]:
            r["samples"]+=1;r["time_ms"]=q.time_ms
        if (r["samples"]<3 or not self.scan_ready(now)
                or self.last_network_candle_success is None or self.last_network_candle_success<r["since"]):
            return
        # No pending candidate and no pre-outage signal may be replayed.
        for row in self.rows.values():
            row["fresh"]=False
        self.cancel_recovery()
        e.pause(False)
        e.event("Paper auto-recovery passed; entries enabled for future fresh candles.",int(now))
        self.save()

    def reset(self):
        super().reset()
        self.cancel_recovery()
        self.last_depth_success = None
        self.connected = False
        self.last_quote_ms.clear()
        self.quote_checks = self.exit_checks = 0
        self.last_depth_latency = None

    def _load_catalog(self):
        return self.market.catalog()

    def _set_catalog(self, universe, metadata):
        self.universe = universe
        self.contracts = metadata

    def _batch(self, now):
        eligible = self.eligible()
        expected = int(now)//300*300-300
        due = [s for s in eligible if not self.histories.get(s) or self.histories[s][-1]["time"] != expected]
        due.sort(key=lambda s: (self.attempted.get(s, -1), -eligible[s], s))
        if not due and self.recovery and eligible:
            # A cached current-candle row is not proof of recovery. Perform
            # a real closed-candle recheck even when the whole batch is warm.
            focus=self.get_engine().s["focus_symbol"]
            return [focus if focus in eligible else next(iter(eligible))]
        return due[:CANDLE_BATCH]

    def error(self, now=None):
        now = self.clock() if now is None else now
        if self.last_depth_success is None or not 0 <= now-self.last_depth_success <= QUOTE_AGE:
            return self.ws_error or "MEXC order-book polling has not delivered a recent valid snapshot."
        p = self.get_engine().s["position"]
        if p and p.get("exit_requested"):
            return "Paper exit triggered but not yet filled; waiting for sufficient displayed liquidity."
        return super().error(now)

    def _poll_once(self):
        """One independent depth check. Returns recommended delay before next attempt."""
        with self.lock:
            now = self.clock()
            if now < self.depth_backoff_until:
                return max(QUOTE_INTERVAL, self.depth_backoff_until-now)
            e = self.get_engine()
            active = e.s["position"] or e.s["pending"]
            symbol = active["symbol"] if active else e.s["focus_symbol"]
            spec = self.contracts.get(symbol)
            if active and e.s["position"]:
                # Persisted spec allows continued monitoring if discovery fails or drops a held market.
                saved = Contract(**e.s["position"]["contract"])
                if spec is not None and spec.size != saved.size:
                    self._connection(False, "MEXC contract metadata changed; paper position requires review.")
                    return QUOTE_INTERVAL
                spec = saved
            elif not active and (spec is None or symbol not in self.eligible()):
                symbol = next(iter(self.eligible()), None)
                spec = self.contracts.get(symbol)
            if not spec:
                if active or self.recovery:
                    self._connection(False, "MEXC contract metadata unavailable; paper entries paused.")
                return QUOTE_INTERVAL
            self.quote_checks += 1
            start = self.clock()
        try:
            q = self.market.quote(symbol, spec)
            if not isinstance(q, MexcQuote) or q.symbol != symbol or q.spec != spec or not q.fresh(self.clock()):
                raise ValueError("Invalid depth snapshot.")
        except Exception as exc:
            with self.lock:
                if self.get_engine() is not e:
                    return QUOTE_INTERVAL
                if isinstance(exc, HTTPError) and exc.code in (429, 401, 403, 451):
                    self.depth_backoff_until = self.clock()+60
                    self._depth_fault(e,exc,self.clock())
                    return 60
                self._depth_fault(e,exc,self.clock())
            return QUOTE_INTERVAL
        with self.lock:
            if self.get_engine() is not e:
                return QUOTE_INTERVAL
            now = self.clock()
            self.last_depth_success = now
            self.last_depth_latency = max(0, now-start)
            self._connection(True)
            current = e.s["position"] or e.s["pending"]
            if current and current["symbol"] == symbol:
                if e.s["position"]:
                    self.exit_checks += 1
                old_request = (e.s["position"] or {}).get("exit_requested")
                old_halt = e.s["account_halted"]
                self.on_quote(q)
                if ((e.s["position"] or {}).get("exit_requested") != old_request or
                        e.s["account_halted"] != old_halt):
                    self.save()
                # A stale or repeated quote cannot trigger a fill, even if HTTP worked.
                self._check_stale(now)
            elif not current:
                self._consider_recovery(e,q,now)
        return QUOTE_INTERVAL

    def quote_loop(self, stop):
        try:
            while not stop.is_set():
                try:
                    delay = self._poll_once()
                except Exception:
                    self._connection(False, "MEXC paper quote worker failed; entries paused.")
                    delay = QUOTE_INTERVAL
                stop.wait(delay)
        finally:
            self._connection(False, "MEXC paper quote polling stopped.")

    def status(self, now=None):
        result = super().status(now)
        result["smart_scan"].update(
            quote_transport="MEXC order book · REST polling",
            quote_interval_seconds=QUOTE_INTERVAL,
            quote_checks=self.quote_checks,
            exit_checks=self.exit_checks,
            last_depth_latency=self.last_depth_latency,
            modeled_taker_fee=self.get_engine().r.fee,
            funding_in_pnl=False,
            max_candle_batch=CANDLE_BATCH,
            scan_interval_seconds=self.scan_interval,
            auto_recovery_enabled=self.auto_recover,
            auto_recovery_pending=self.recovery is not None,
            recovery_samples=self.recovery["samples"] if self.recovery else 0,
        )
        return result


def probe_market(market, symbol, clock=time.time):
    """Small, read-only compatibility check before running the full scanner."""
    if not valid_feed_symbol("mexc", symbol):
        raise ValueError("Expected a MEXC USDT perpetual symbol.")
    started = clock()
    universe, contracts = market.catalog()
    catalog_seconds = max(0, clock()-started)
    if symbol not in contracts:
        raise ValueError("Requested contract has no validated public lot metadata.")
    stamp = int(clock())
    bars = market.candles(symbol, 0, stamp, interval="5m")
    if (not bars or bars[-1].time != stamp//300*300-300 or
            any(b.time-a.time != 300 for a,b in zip(bars,bars[1:]))):
        raise ValueError("Missing contiguous completed candles.")
    started = clock()
    q = market.quote(symbol, contracts[symbol])
    now = clock()
    if not isinstance(q, MexcQuote) or q.symbol != symbol or q.spec != contracts[symbol] or not q.fresh(now):
        raise ValueError("Book snapshot invalid or stale.")
    return {
        "mode": "PUBLIC_PAPER_FEED_CHECK",
        "live_enabled": False,
        "symbol": symbol,
        "active_perpetuals_discovered": len(universe),
        "eligible_default_turnover": sum(v is not None and v >= MIN_VOLUME for v in universe.values()),
        "symbol_24h_turnover_usdt": universe.get(symbol),
        "catalog_request_seconds": round(catalog_seconds, 3),
        "completed_5m_candles": len(bars),
        "last_completed_open_unix": bars[-1].time,
        "bid": q.bid, "ask": q.ask,
        "bid_size_base": q.bid_size, "ask_size_base": q.ask_size,
        "quote_age_seconds": round(now-q.time_ms/1000, 3),
        "depth_request_seconds": round(max(0, now-started), 3),
        "contract": asdict(q.spec),
        "funding_in_pnl": False,
        "note": "One compatibility check only; not proof of complete coverage, profitable trading or account authorization."
    }


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description="Public MEXC paper feed probe; no credentials or orders.")
    cli.add_argument("--check", required=True, metavar="SYMBOL")
    args = cli.parse_args()
    try:
        print(json.dumps(probe_market(MexcMarket(), args.check), indent=2, allow_nan=False))
    except Exception as exc:
        print(json.dumps({"mode":"PUBLIC_PAPER_FEED_CHECK","live_enabled":False,
                          "error":describe_feed_error(exc),"note":"No fallback or real order attempted."},indent=2))
        raise SystemExit(1)
