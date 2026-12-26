"""Opt-in, public Hyperliquid smart scanner and independent paper BBO execution.

No private API, credentials or live orders. Candle scans are bounded/rotating;
only a timestamped best-bid/ask update can execute an order in this mode.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import json
import math
import threading
import time
from urllib.error import HTTPError

from engine import Candle, day_at
from market import (hyperliquid_info, hyperliquid_candles, valid_feed_symbol,
                    describe_feed_error)
from scanner import _validated_fetch
from multi import MultiTimeframeEngine

SCAN_SECONDS=15
SCAN_WEIGHT=210  # conservatively < 1200/min including metadata, other clients share IP
MIN_VOLUME=250_000
MAX_SPREAD=.003
QUOTE_AGE=15
WS_URL="wss://api.hyperliquid.xyz/ws"
MAX_HISTORY_MARKETS=512


@dataclass(frozen=True)
class Quote:
    symbol: str
    time_ms: int
    bid: float
    ask: float
    bid_size: float
    ask_size: float

    def fresh(self,now):
        return ((valid_feed_symbol("hyperliquid",self.symbol) or valid_feed_symbol("mexc",self.symbol)) and type(self.time_ms) is int
                and -2 <= now-self.time_ms/1000 <= QUOTE_AGE
                and all(math.isfinite(v) and v>0 for v in (self.bid,self.ask,self.bid_size,self.ask_size))
                and self.bid<=self.ask)

    @property
    def spread(self):
        return (self.ask-self.bid)/((self.ask+self.bid)/2)


def parse_bbo(message,now):
    try:
        if message["channel"]!="bbo":return None
        data=message["data"]
        b,a=data["bbo"]
        q=Quote(data["coin"]+"_PERP",data["time"],float(b["px"]),float(a["px"]),
                float(b["sz"]),float(a["sz"]))
        return q if q.fresh(now) else None
    except (KeyError,TypeError,ValueError,OverflowError):
        return None


def parse_universe(data):
    if not isinstance(data,list) or len(data)!=2 or not isinstance(data[0],dict):
        raise ValueError("Invalid perpetual market context")
    universe,ctxs=data[0].get("universe"),data[1]
    if not isinstance(universe,list) or not isinstance(ctxs,list) or len(universe)!=len(ctxs):
        raise ValueError("Mismatched perpetual market context")
    markets={}
    for item,ctx in zip(universe,ctxs):
        if not isinstance(item,dict) or item.get("isDelisted") is True:continue
        name=item.get("name")
        if not isinstance(name,str) or not valid_feed_symbol("hyperliquid",name+"_PERP"):continue
        # Catalog count includes supported names even when their volume is unavailable.
        try:
            vol=float(ctx["dayNtlVlm"])
            if not math.isfinite(vol) or vol<0:vol=None
        except (TypeError,ValueError,KeyError,OverflowError):vol=None
        markets[name+"_PERP"]=vol
    if not markets:raise ValueError("No supported active perpetual markets")
    return markets


def tick_candle(price,now):
    return Candle(int(now),price,price,price,price,0.)


class SmartEngine(MultiTimeframeEngine):
    wallet_currency="USDC"
    symbol_feed="hyperliquid"
    default_symbol="BTC_PERP"

    def __init__(self,rules=None,state=None):
        from engine import Rules
        super().__init__(rules or Rules(),state)
        self.s.setdefault("focus_symbol",self.default_symbol)
        self.s.setdefault("smart_used",{})
        self.s.setdefault("live_quote",None)

    def equity(self,price=None):
        p=self.s["position"]
        if not p:return self.s["balance"]
        if price is None:
            q=self.s.get("live_quote")
            price=(q["bid"] if p["direction"]==1 else q["ask"]) if q and q["symbol"]==p["symbol"] else p["entry"]
        # Mark to modeled liquidation of the paper position (estimated fee/slippage).
        exit_price=price*(1-p["direction"]*self.r.slippage)
        return self.s["balance"]+p["direction"]*p["qty"]*(exit_price-p["entry"])-p["qty"]*exit_price*self.r.fee

    def roll_day(self,now,price=None):
        day=day_at(int(now))
        if self.s["day"]!=day:
            self.s.update(day=day,day_start=max(0,self.equity(price)),day_pnl=0)

    def allowed(self,now):
        self.roll_day(now)
        s=self.s
        if not s["position"] and self.floor_reached(s["balance"]):
            self.halt_account(int(now))
        return (not s["paused"] and not s["account_halted"] and not s["pending"] and
                not s["position"] and s["balance"]>0 and
                s["day_pnl"]>-s["day_start"]*self.r.daily_loss_fraction)

    def queue(self,symbol,features,stamp,history,now):
        s=self.s
        if (not self.allowed(now) or not valid_feed_symbol(self.symbol_feed,symbol)
                or features["side"] not in ("LONG","SHORT") or stamp!=int(now)//300*300-300
                or s["smart_used"].get(symbol)==features["setup_time"]):
            return False
        s.update(focus_symbol=symbol,history=history,last_time=stamp,
                 pending={**features,"symbol":symbol,"time":stamp,"queued_at":int(now)},
                 last_signal=features["side"],live_quote=None)
        s["smart_used"][symbol]=features["setup_time"]
        self.event(f"{symbol} {features['side']} confirmed; awaiting fresh quote.",int(now))
        return True

    def _record_equity(self,now):
        s=self.s;eq=self.equity()
        s["peak"]=max(s["peak"],eq)
        s["max_drawdown"]=max(s["max_drawdown"],(s["peak"]-eq)/max(s["peak"],.01))
        # Throttle graph points independently of per-update risk evaluation.
        curve=s["equity_curve"]
        if not curve or int(now)-curve[-1]["time"]>=5 or not s["position"]:
            if curve and curve[-1]["time"]==int(now):curve[-1]["value"]=eq
            else:s["equity_curve"]=(curve+[{"time":int(now),"value":eq}])[-500:]

    def _open_quote(self,q,now,pending,entry,size):
        super()._open(tick_candle(entry,now),pending,max_qty=size)

    def _exit_quote(self,q,c,raw,reason):
        super()._close(c,raw,reason+" · live quote")
        return True

    def _exit_reason(self,p,reason):
        return reason

    def on_quote(self,q,now,entries_ready):
        """Called under account lock. Returns whether a valid quote was processed."""
        s=self.s
        p=s["position"];pending=s["pending"]
        active=p or pending
        if not active or q.symbol!=active["symbol"] or not q.fresh(now):return False
        old=s.get("live_quote")
        if old and old["symbol"]==q.symbol and old["time_ms"]>=q.time_ms:return False
        if q.time_ms/1000 < (p["opened"] if p else pending["queued_at"]):return False
        raw=q.bid if p and p["direction"]==1 else q.ask if p else None
        self.roll_day(now,raw)
        s["live_quote"]=asdict(q)
        if pending and not p:
            s["pending"]=None
            if (not entries_ready or not self.allowed(now) or pending["time"]!=int(now)//300*300-300
                    or now-pending["queued_at"]>QUOTE_AGE):
                self.event("Paper candidate expired or risk/data gate blocked it.",int(now));return True
            if q.spread>MAX_SPREAD:
                self.event("Paper candidate skipped: spread exceeds 0.30%.",int(now));return True
            side=pending["side"]
            entry=q.ask if side=="LONG" else q.bid
            size=q.ask_size if side=="LONG" else q.bid_size
            # Existing risk/ATR/gap rules, plus an entry-size cap from displayed BBO.
            self._open_quote(q,now,pending,entry,size)
            if s["position"]:
                s["position"]["symbol"]=q.symbol
                p=s["position"]
        if p:
            raw=q.bid if p["direction"]==1 else q.ask
            c=tick_candle(raw,now);d=p["direction"]
            stop_hit=raw<=p["stop"] if d==1 else raw>=p["stop"]
            target_hit=raw>=p["target"] if d==1 else raw<=p["target"]
            reason=("Account equity floor" if self.floor_reached(self.equity(raw)) else
                    "Stop loss" if stop_hit else "Take profit" if target_hit else None)
            reason=self._exit_reason(p,reason)
            if reason:
                # Use the observed executable-side quote, not a fabricated stop-level fill.
                if self._exit_quote(q,c,raw,reason):
                    s["trades"][-1]["symbol"]=q.symbol
                    s["live_quote"]=None
                    if reason=="Account equity floor" or self.floor_reached(s["balance"]):
                        self.halt_account(int(now))
        self._record_equity(now)
        return True


class SmartRunner:
    """REST candle scans and a dedicated quote worker share only short state locks."""
    scan_interval=SCAN_SECONDS

    def __init__(self,lock,get_engine,save,review=None,min_volume=MIN_VOLUME,
                 info=hyperliquid_info,fetch=hyperliquid_candles,clock=time.time):
        if not math.isfinite(min_volume) or not 0<=min_volume<=1e12:raise ValueError("Invalid smart minimum volume")
        self.lock=lock;self.get_engine=get_engine;self.save=save;self.review=review
        self.min_volume=min_volume;self.info=info;self.fetch=fetch;self.clock=clock
        self.universe={};self.histories={};self.rows={};self.attempted={}
        self.meta_time=None;self.meta_attempt=None;self.last_success=None;self.last_network_candle_success=None
        self.scan_error=None;self.backoff_until=0;self.connected=False;self.ws_error=None
        self.last_batch=0;self.last_save=0;self.pending_started=None
        self.last_quote_ms={}

    def reset(self):
        self.rows={};self.histories={};self.attempted={};self.last_success=None;self.last_network_candle_success=None
        self.scan_error=None;self.last_batch=0

    def eligible(self):
        return {s:v for s,v in self.universe.items() if v is not None and v>=self.min_volume}

    def scan_ready(self,now):
        return (self.meta_time is not None and 0<=now-self.meta_time<=120
                and self.last_success is not None and 0<=now-self.last_success<=90
                and not self.scan_error and now>=self.backoff_until)

    def error(self,now=None):
        now=self.clock() if now is None else now
        if not self.connected:return self.ws_error or "Waiting for live perpetual quote stream."
        if not self.scan_ready(now):return self.scan_error or "Waiting for automatic perpetual candle scan."
        e=self.get_engine();p=e.s["position"]
        if p:
            q=e.s.get("live_quote")
            if (not q or q["symbol"]!=p["symbol"] or self.last_quote_ms.get(p["symbol"])!=q["time_ms"]
                    or not -2<=now-q["time_ms"]/1000<=QUOTE_AGE):
                return "Open position quote is unavailable or stale; entries paused. Awaiting fresh data."
        return None

    def _pause(self,e,reason,now):
        if not e.s["paused"] or e.s["pending"]:
            e.pause(True);e.event(reason,int(now));self.save()

    def _scan_fault(self,e,reason,now,exceptions=()):
        """Preserve default manual recovery; subclasses may classify provider faults."""
        self._pause(e,reason,now)

    def _batch(self,now):
        eligible=self.eligible();expected=int(now)//300*300-300
        due=[s for s in eligible if not self.histories.get(s) or self.histories[s][-1]["time"]!=expected]
        due.sort(key=lambda s:(self.attempted.get(s,-1),-eligible[s],s))
        cost=0;batch=[]
        for symbol in due:
            history=self.histories.get(symbol,[])
            # Bound worst case by requested bars (including one recheck).
            missing=(expected-history[-1]["time"])//300 if history else 720
            weight=20+math.ceil(min(980,max(1,missing))/60)
            if cost+weight>SCAN_WEIGHT:break
            batch.append(symbol);cost+=weight
        return batch

    def _load_catalog(self):
        return parse_universe(self.info({"type":"metaAndAssetCtxs"})),None

    def _set_catalog(self,universe,metadata):
        self.universe=universe

    def _chart_analysis(self,e,symbol,history,f,checks,meta,fresh,now):
        # Optional research hook; non-MEXC feeds retain the existing strategy.
        return f,checks,meta

    def scan(self):
        """One fair, budgeted scan batch. Network I/O never holds the state lock."""
        now=self.clock()
        with self.lock:
            e=self.get_engine()
            if now<self.backoff_until:return 0,self.scan_error
            refresh=self.meta_attempt is None or now-self.meta_attempt>=60
            if refresh:self.meta_attempt=now
        if refresh:
            try:universe,metadata=self._load_catalog()
            except Exception as exc:
                with self.lock:
                    if self.get_engine() is not e:return 0,None
                    self.scan_error="Perpetual catalog unavailable. "+describe_feed_error(exc)
                    if isinstance(exc,HTTPError) and exc.code in (401,403,429,451):self.backoff_until=now+60
                    self._scan_fault(e,self.scan_error,now,(exc,))
                    return 0,self.scan_error
            with self.lock:
                if self.get_engine() is not e:return 0,None
                self._set_catalog(universe,metadata);self.meta_time=self.clock();self.scan_error=None
                eligible=self.eligible()
                for mapping in (self.rows,self.histories,self.attempted):
                    for symbol in set(mapping)-set(eligible):mapping.pop(symbol,None)
        with self.lock:
            if self.get_engine() is not e:return 0,None
            batch=self._batch(now);self.last_batch=len(batch)
            if not self.eligible():
                self.scan_error="No eligible perpetual markets meet the configured volume filter."
                self._pause(e,self.scan_error,now);return 0,self.scan_error
            last={s:self.histories[s][-1]["time"] if self.histories.get(s) else 0 for s in batch}
            for s in batch:self.attempted[s]=now
        def fetch(symbol,stamp,t):
            return self.fetch(symbol,stamp,now=t,interval="5m")
        results={};errors={};failures=[];limited=False;denied=False
        if batch:
            with ThreadPoolExecutor(max_workers=min(4,len(batch))) as pool:
                futures={s:pool.submit(_validated_fetch,fetch,s,last[s],int(now),300) for s in batch}
                for s,future in futures.items():
                    try:results[s]=future.result()
                    except Exception as exc:
                        errors[s]=describe_feed_error(exc);failures.append(exc)
                        if isinstance(exc,HTTPError) and exc.code==429:limited=True
                        if isinstance(exc,HTTPError) and exc.code in (401,403,451):denied=True
        with self.lock:
            if self.get_engine() is not e:return 0,None
            current=self.clock()
            if limited or denied:
                self.backoff_until=current+60;self.scan_error=("Provider refused access; waiting 60 seconds without fallback." if denied else "Provider rate limit; waiting 60 seconds.")
                self._scan_fault(e,self.scan_error,current,failures);return 0,self.scan_error
            if results:
                self.last_success=current;self.last_network_candle_success=current;self.scan_error=None
            elif batch and not self.scan_ready(current):
                self.scan_error="No healthy candle scans; new entries paused."
                self._scan_fault(e,self.scan_error,current,failures)
            for s,err in errors.items():
                self.rows[s]={"symbol":s,"signal":"Unavailable","error":err,"checked":current}
                # Recover the indicator history via warm-up if a gap cannot be fetched.
                self.histories.pop(s,None)
            for symbol,bars in results.items():
                h=(self.histories.get(symbol,[])+[asdict(c) for c in bars])[-e.history_limit:]
                self.histories[symbol]=h
                if not h:continue
                analyzer=MultiTimeframeEngine(e.r)
                analyzer.s["history"]=h
                # Analyze each setup independently; persisted consumed-set gates entry.
                f,checks,meta=analyzer.analyze()
                stamp=h[-1]["time"]
                fresh=bool(last[symbol] and len(bars)==1)
                f,checks,meta=self._chart_analysis(e,symbol,h,f,checks,meta,fresh,current)
                signal=f["side"] if f else "Warm-up"
                reason=(analyzer.warmup_reason(meta) if not f else "All closed-candle filters pass." if signal!="HOLD" else "One or more entry filters are not met.")
                chart=meta.get("chart_research")
                if chart and chart["mode"]=="smc" and signal=="HOLD" and chart["baseline_signal"] in ("LONG","SHORT"):
                    reason="Experimental chart checks blocked the baseline "+chart["baseline_signal"]+" signal."
                if not fresh and signal in ("LONG","SHORT"):reason="Warm-up/catch-up signal; await a fresh candle."
                analysis={"time":stamp,"signal":signal,"price":h[-1]["close"],"indicators":f,
                          "checks":checks,"timeframes":meta,"reason":reason,"entry_eligible":fresh}
                self.rows[symbol]={"symbol":symbol,"signal":signal,"time":stamp,"checked":current,
                    "fresh":fresh,"passes":max((sum(c[side] for c in checks) for side in ("long","short")),default=0),
                    "total":len(checks),"price":h[-1]["close"],"analysis":analysis}
            # Memory cap for exceptionally large universes; fairness still visits every eligible name.
            for symbol in sorted(self.histories,key=lambda s:self.attempted.get(s,0))[:max(0,len(self.histories)-MAX_HISTORY_MARKETS)]:
                self.histories.pop(symbol,None)
                self.rows.pop(symbol,None)
            if not batch and self.rows and any(r.get("time")==int(current)//300*300-300 for r in self.rows.values()):
                self.last_success=current;self.scan_error=None
            if not self.scan_ready(current):self._scan_fault(e,self.scan_error or "Automatic scanner data stale.",current,failures)
            # Keep the active position's focus history current; never process OHLC for live fills.
            focus=e.s["focus_symbol"]
            if focus in self.histories:
                e.s["history"]=self.histories[focus];e.s["last_time"]=e.s["history"][-1]["time"]
            elif not (e.s["position"] or e.s["pending"]) and results:
                focus=next(iter(results))
                e.s["focus_symbol"]=focus;e.s["history"]=self.histories.get(focus,[])
                e.s["last_time"]=e.s["history"][-1]["time"] if e.s["history"] else 0
            e.roll_day(current)
            candidate=self._candidate(e,current)
            self.save()
        # Optional review may use a network; never let it freeze the quote worker.
        approved=False
        if candidate:
            try:approved=self.review is None or bool(self.review(candidate["analysis"]["indicators"]))
            except Exception:approved=False
        with self.lock:
            if self.get_engine() is not e:return 0,None
            current=self.clock()
            if candidate and approved and self.connected and self.scan_ready(current):
                symbol=candidate["symbol"]
                if self._valid_candidate(e,candidate,current):
                    if e.queue(symbol,candidate["analysis"]["indicators"],candidate["time"],self.histories[symbol],current):
                        self.pending_started=current;self.save()
            elif candidate and not approved and (not candidate["analysis"]["timeframes"].get("chart_research")
                                                 or self._valid_candidate(e,candidate,current)):
                e.s["smart_used"][candidate["symbol"]]=candidate["analysis"]["indicators"]["setup_time"]
                e.event("AI review vetoed or unavailable; smart candidate skipped.",int(current));self.save()
            return sum(len(b) for b in results.values()),self.scan_error

    def _valid_candidate(self,e,row,now):
        f=row.get("analysis",{}).get("indicators")
        s=row["symbol"]
        return (s in self.eligible() and s in self.histories and row.get("fresh")
                and row.get("time")==int(now)//300*300-300 and f and f["side"] in ("LONG","SHORT")
                and e.s["smart_used"].get(s)!=f["setup_time"])

    def _candidate(self,e,now):
        if not (self.connected and self.scan_ready(now) and e.allowed(now)):return None
        rows=[row for row in self.rows.values() if self._valid_candidate(e,row,now)]
        last=e.s["trades"][-1].get("symbol") if e.s["trades"] else None
        return min(rows,key=lambda r:(r["symbol"]==last,-r["analysis"]["indicators"]["volume_ratio"],r["symbol"]),default=None)

    def on_quote(self,q):
        with self.lock:
            now=self.clock();e=self.get_engine()
            if not self.connected or not q.fresh(now):return False
            if q.time_ms<=self.last_quote_ms.get(q.symbol,0):return False
            before=bool(e.s["position"]);pending=bool(e.s["pending"])
            if not e.on_quote(q,now,self.scan_ready(now)):return False
            self.last_quote_ms[q.symbol]=q.time_ms
            if before!=bool(e.s["position"]) or pending or now-self.last_save>=5:
                self.save();self.last_save=now
            return True

    def _check_stale(self,now):
        e=self.get_engine();active=e.s["position"] or e.s["pending"]
        if active:
            q=e.s.get("live_quote")
            if e.s["pending"]:
                expired=now-e.s["pending"]["queued_at"]>QUOTE_AGE
            else:
                # Wait at most QUOTE_AGE after startup/subscription before declaring stale.
                base=q["time_ms"]/1000 if q and q["symbol"]==active["symbol"] else self.pending_started or now
                expired=now-base>QUOTE_AGE
            if expired:self._pause(e,"Live market quote stale; new paper entries paused.",now)

    def _connection(self,connected,error=None):
        with self.lock:
            self.connected=connected;self.ws_error=error
            if not connected:
                self.last_quote_ms.clear()
                self._pause(self.get_engine(),error or "Live quote stream disconnected.",self.clock())

    def quote_loop(self,stop):
        """Read-only best bid/ask subscription for the held or queued symbol."""
        try:import websocket
        except ImportError:
            self._connection(False,"Install websocket-client to enable smart paper monitoring.");return
        while not stop.is_set():
            ws=None;sub=None
            try:
                ws=websocket.create_connection(WS_URL,timeout=5)
                ws.settimeout(.5)
                self._connection(True)
                last_ping=last_rx=self.clock()
                while not stop.is_set():
                    with self.lock:
                        e=self.get_engine();a=e.s["position"] or e.s["pending"]
                        want=a["symbol"] if a else None
                        if want!=sub:self.pending_started=self.clock()
                        self._check_stale(self.clock())
                        a=e.s["position"] or e.s["pending"];want=a["symbol"] if a else None
                    if want!=sub:
                        if sub:ws.send(json.dumps({"method":"unsubscribe","subscription":{"type":"bbo","coin":sub.removesuffix("_PERP")}}))
                        if want:ws.send(json.dumps({"method":"subscribe","subscription":{"type":"bbo","coin":want.removesuffix("_PERP")}}))
                        sub=want
                    if self.clock()-last_rx>50:raise ConnectionError("Quote heartbeat timed out")
                    if self.clock()-last_ping>=20:
                        ws.send('{"method":"ping"}');last_ping=self.clock()
                    try:message=ws.recv()
                    except websocket.WebSocketTimeoutException:continue
                    if not message:raise ConnectionError("Quote stream closed")
                    last_rx=self.clock()
                    try:q=parse_bbo(json.loads(message),self.clock())
                    except (ValueError,TypeError):continue
                    if q and q.symbol==sub:self.on_quote(q)
            except Exception:
                self._connection(False,"Live perpetual quote stream disconnected; entries paused.")
            finally:
                if ws:
                    try:ws.close()
                    except Exception:pass
                if stop.is_set():self._connection(False)
            stop.wait(5)

    def status(self,now=None):
        now=self.clock() if now is None else now;e=self.get_engine();eligible=self.eligible()
        expected=int(now)//300*300-300
        rows=[];details={}
        for symbol in sorted(set(eligible)|{e.s["focus_symbol"]}):
            r=self.rows.get(symbol)
            if r:
                row={k:v for k,v in r.items() if k!="analysis"}
                if row.get("time")!=expected and not row.get("error"):
                    row.update(signal="Await fresh candle",fresh=False)
                elif row.get("fresh") and not self._valid_candidate(e,r,now):row["fresh"]=False
                latest=r.get("analysis") if row.get("time")==expected else None
            else:row={"symbol":symbol,"signal":"Waiting for candles"};latest=None
            rows.append(row);h=self.histories.get(symbol)
            details[symbol]={"latest":latest,"candle":h[-1] if latest and h else None,
                             "error":row.get("error"),"signal":row["signal"]}
        rows.sort(key=lambda r:(r["symbol"]!=e.s["focus_symbol"],not r.get("fresh",False),-r.get("checked",0),r["symbol"]))
        p=e.s["position"];q=e.s.get("live_quote")
        quote_fresh=bool(p and self.connected and q and q["symbol"]==p["symbol"] and self.last_quote_ms.get(p["symbol"])==q["time_ms"]
                         and -2<=now-q["time_ms"]/1000<=QUOTE_AGE)
        data={"scanner_enabled":True,"smart_enabled":True,"focus_symbol":e.s["focus_symbol"],
              "watchlist":list(details),"scan_rows":rows[:40],"market_details":details,
              "smart_scan":{"discovered":len(self.universe),"eligible":len(eligible),
                 "checked":sum(s in self.attempted for s in eligible),"warmed":sum(s in self.histories for s in eligible),
                 "current":sum(r.get("time")==expected for r in rows),"batch":self.last_batch,
                 "min_volume":self.min_volume,"connected":self.connected,"error":self.ws_error,
                 "quote_fresh":quote_fresh,"quote":q if p and q and q["symbol"]==p["symbol"] else None,
                 "position_pnl":e.equity()-e.s["balance"]-p["entry_fee"] if p else None,
                 "history_limit_markets":MAX_HISTORY_MARKETS}}
        focus=details[e.s["focus_symbol"]];data["last_signal"]=focus["signal"]
        data["analysis_log"]=[focus["latest"]] if focus["latest"] else []
        return data
