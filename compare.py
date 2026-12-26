"""One-week, multi-wallet MEXC public-data paper comparison.

One scanner, one quote scheduler, independent single-position paper engines.
Never loads regular dashboard accounts, private keys, AI review or live APIs.
"""
import argparse
import errno
import getpass
import json
import math
import os
import re
import socket
import ssl
import threading
import time
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError, URLError

from engine import Rules, day_at
from market import describe_feed_error
from mexc_smart import Contract, MexcQuote, QUOTE_INTERVAL
from paper_accounts import atomic_json, scope_lease
from phone import make_server, validate_remote_host
from portfolio import MexcPortfolioEngine, MexcPortfolioRunner
from smart import MIN_VOLUME, QUOTE_AGE, SmartRunner
from chart_extras import extra_analysis
from chart_research import analyze_chart
from flexible_smc import analyze_flexible, MAX_ENTRY_DISTANCE_ATR
from amd_ict import (analyze_amd_ict, entry_context, quote_valid, MODES as RESEARCH_MODES,
                     NAMES as RESEARCH_NAMES, GATE_NAMES)
from trade_research import entry_plan, breakdown, compact_record
from multi import aggregate
from market import valid_feed_symbol

ROOT = Path(__file__).resolve().parent
MODES = ("baseline", "smc")
THREE_MODES = (*MODES, "hybrid")
FIVE_MODES = (*THREE_MODES, "flex_smc", "flex_hybrid")
SEVEN_MODES = (*FIVE_MODES, *RESEARCH_MODES)
FLEX_MODES = ("flex_smc", "flex_hybrid")
FLEX_NAMES = {"flex_smc": "Flexible SMC / 5m FVG", "flex_hybrid": "Flexible Hybrid / 5m FVG"}
THREE_NAMES = {"baseline": "RSI / EMA baseline", "smc": "Standalone SMC / FVG", "hybrid": "Hybrid RSI / EMA + SMC"}
NAMES = {"baseline": "RSI / EMA baseline", "smc": "Baseline + FVG / SMC"}
WEEK = 7 * 86400
BALANCE = 100.0
FLOOR = 80.0


CHART_PERIODS = (300, 900, 1800, 3600, 14400)


def display_amd_distribution(history, model, bars, period):
    """Visual-only observed expansion bounds, never strategy gates or future prices."""
    if not bars or not model:
        return {}
    result = {}
    chart_end = bars[-1]["time"] + period
    for side, setup in model.get("setups", {}).items():
        displacement = (setup or {}).get("displacement")
        if not displacement:
            continue
        start = displacement["time"]
        observed = [b for b in history if start <= b["time"] and b["time"] + 300 <= chart_end]
        if observed and observed[0]["time"] == start and all(
                b["time"] - a["time"] == 300 for a, b in zip(observed, observed[1:])):
            result[side] = dict(formed=start, end=observed[-1]["time"]+300,
                                lower=min(b["low"] for b in observed),
                                upper=max(b["high"] for b in observed))
    return result


def price_action(history, chart, extra):
    """Five research gates plus a closed 5m directional confirmation.
    Independent of RSI/EMA; both new strategies use exactly these gates.
    """
    if not (chart.get("ready") and extra.get("ready") and len(history)>=2):
        return "HOLD", []
    prev, bar = history[-2:]
    confirm = {"name": "5m directional close",
               "long": bar["close"]>max(bar["open"],prev["close"]),
               "short": bar["close"]<min(bar["open"],prev["close"])}
    checks = [*chart["checks"], *extra["checks"], confirm]
    side = "LONG" if all(c["long"] for c in checks) else "SHORT" if all(c["short"] for c in checks) else "HOLD"
    return side, checks


class ComparisonEngine(MexcPortfolioEngine):
    """Research-only entry-plan attribution; fixed enhanced gate on new B runs."""
    def __init__(self, rules, state=None, enhanced=False, strategy=None):
        self.enhanced=enhanced
        self.strategy=strategy
        if state is not None:
            state=dict(state)
            state["paper_risk"]=dict(state["paper_risk"])
            marker=state["paper_risk"].pop("comparison_smc_schema",None)
            if state["paper_risk"].pop("comparison_strategy",None)!=strategy:
                raise ValueError("Comparison strategy mismatch; no history reset.")
            if (marker==1)!=enhanced or marker not in (None,1):
                raise ValueError("Comparison SMC strategy marker mismatch; no history reset.")
        super().__init__(rules,state)
        if enhanced:self.s["paper_risk"]["comparison_smc_schema"]=1
        if strategy:self.s["paper_risk"]["comparison_strategy"]=strategy

    def configure_risk(self,*args,**kwargs):
        super().configure_risk(*args,**kwargs)
        if self.enhanced:self.s["paper_risk"]["comparison_smc_schema"]=1
        if self.strategy:self.s["paper_risk"]["comparison_strategy"]=self.strategy

    def queue(self,symbol,features,stamp,history,now):
        if self.strategy in ("smc","hybrid",*FLEX_MODES,*RESEARCH_MODES):
            side=features.get("side")
            if (not history or history[-1]["time"]!=stamp or stamp!=int(now)//300*300-300
                    or side not in ("LONG","SHORT")):
                return False
            chart=analyze_chart(history,features,self.r.reward_risk)
            flex=analyze_flexible(history,chart) if self.strategy in FLEX_MODES else None
            research=analyze_amd_ict(history,chart)[self.strategy] if self.strategy in RESEARCH_MODES else None
            signal=research["signal"] if research else flex["signal"] if flex else price_action(history,chart,extra_analysis(history,features))[0]
            if signal!=side:
                return False
            if self.strategy in ("hybrid","flex_hybrid") and features.get("baseline_side")!=side:
                return False
        if self.strategy in FLEX_MODES:
            features={**features,"flex_entry":{"zone":flex["gaps"][side.lower()], "atr_5m":flex["atr_5m"],
                       "opposing":chart["resistance" if side=="LONG" else "support"]}}
        if self.strategy in RESEARCH_MODES:
            features={**features,"research_entry":entry_context(research,side,chart),
                      "setup_time":research["setups"][side.lower()]["sweep"]["time"]}
            # Never recycle a consumed or older sweep for this wallet.
            if features["setup_time"] <= self.s["smart_used"].get(symbol,0):
                return False
        if self.enhanced:
            if (not history or history[-1]["time"]!=stamp or features.get("side") not in ("LONG","SHORT")):
                return False
            extra=extra_analysis(history,features)
            if not extra["ready"] or not all(c[features["side"].lower()] for c in extra["checks"]):
                return False
        return super().queue(symbol,features,stamp,history,now)

    def _open_quote(self,q,now,pending,entry,size):
        if self.strategy in RESEARCH_MODES:
            side=pending["side"]
            d=1 if side=="LONG" else -1
            if not quote_valid(pending.get("research_entry"),side,entry*(1+d*self.r.slippage),
                               pending["atr"],self.r.reward_risk):
                self.event("AMD/ICT paper candidate skipped: entry zone or target room no longer valid.",int(now))
                return
        if self.strategy in FLEX_MODES:
            context=pending.get("flex_entry")
            d=1 if pending["side"]=="LONG" else -1
            fill=entry*(1+d*self.r.slippage)
            if not context:
                self.event("Flexible paper candidate skipped: missing entry context.",int(now))
                return
            edge=context["zone"]["upper" if d==1 else "lower"]
            distance=d*(fill-edge)
            opposing=context["opposing"]
            target_room=self.r.reward_risk*max(1.5*pending["atr"],fill*.003)
            if (not 0 <= distance <= MAX_ENTRY_DISTANCE_ATR*context["atr_5m"] or
                    (opposing is not None and d*(opposing-fill)<target_room)):
                self.event("Flexible paper candidate skipped: retest price or target room no longer valid.",int(now))
                return
        super()._open_quote(q,now,pending,entry,size)
        p=self.s["position"]
        if p and pending.get("entry_plan"):
            p["entry_plan"]=deepcopy(pending["entry_plan"])
            fill=p["target"]*(1-p["direction"]*self.r.slippage)
            p["planned_target_pnl"]=(p["direction"]*p["qty"]*(fill-p["entry"])
                                      -p["entry_fee"]-p["qty"]*fill*self.r.fee)

    def _exit_quote(self,q,c,raw,reason):
        p=self.s["position"]
        plan=deepcopy(p.get("entry_plan"))
        execution={k:p.get(k) for k in ("stop","target","risk","margin","entry_fee","planned_target_pnl")}
        closed=super()._exit_quote(q,c,raw,reason)
        if closed:
            self.s["trades"][-1].update(entry_plan=plan,**execution)
        return closed


class ComparisonRunner(MexcPortfolioRunner):
    """Reuse the production closed-candle scanner exactly once per scan.

    Its normal analysis is A (baseline), with shadow chart results. At the
    admission stage we evaluate both wallets on those *same* rows. The normal
    single-wallet dispatch is deliberately disabled in this subclass.
    """
    def __init__(self, run, market=None, clock=time.time):
        self.run = run
        self.enhanced_signals=0
        self.smc_signals=0
        self.hybrid_signals=0
        self.flex_smc_signals=0
        self.flex_hybrid_signals=0
        self.research_signals={mode:0 for mode in RESEARCH_MODES}
        super().__init__(run.lock, lambda: run.engines["baseline"], run.save,
                         review=None, min_volume=MIN_VOLUME, market=market,
                         clock=clock, auto_recover=False)

    def _pause(self, e, reason, now):
        # Unclassified faults (invalid data, contract changes, shutdown) stay manual.
        if self.recovery:
            for mode in self.recovery["wallets"]:
                self.run.engines[mode].event("Paper auto-recovery cancelled: "+reason,int(now))
            self.cancel_recovery()
            self.run.pause_entries(reason, now)
            self.run.save()
        else:
            self.run.pause_entries(reason, now)

    @staticmethod
    def _temporary_fault(exc):
        if isinstance(exc, HTTPError):
            return exc.code in (429, 502, 503, 504)
        reason=exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, ssl.SSLError):
            return False
        return (isinstance(reason,(TimeoutError, ConnectionError, socket.gaierror))
                or isinstance(reason,OSError) and reason.errno in
                (errno.ENETDOWN,errno.ENETUNREACH,errno.EHOSTUNREACH,errno.ETIMEDOUT))

    def _begin_recovery(self, reason, now, *, reset=True):
        if not self.run.entries_open(now):
            return
        if self.recovery is None:
            modes=[mode for mode,w in self.run.engines.items()
                   if not w.s["paused"] and not w.s["account_halted"]]
            if not modes:
                return
            self.recovery={"wallets":modes,"since":now,"samples":0,"last":None}
            for mode in modes:
                self.run.engines[mode].event(
                    "Paper auto-recovery waiting: "+reason,int(now))
            self.run.pause_entries(reason,now)
        elif reset:
            self.recovery.update(since=now,samples=0,last=None)

    def _scan_fault(self,e,reason,now,exceptions=()):
        # A stale scanner without a typed error is recoverable after a real
        # completed-candle request. Invalid responses and access denial are not.
        if all(self._temporary_fault(exc) for exc in exceptions):
            self._begin_recovery(reason,now,reset=bool(exceptions))
        else:
            self._pause(e,reason,now)

    def _consider_comparison_recovery(self,q,now):
        r=self.recovery
        if not r or not self.run.entries_open(now):
            return
        # Require three independent, recent, executable-side snapshots and
        # network candle validation after the most recent outage. Reusing cached
        # rows or stale/duplicate quotes is not sufficient.
        if (q.symbol not in self.eligible() or q.time_ms/1000<=r["since"]
                or not -2<=now-q.time_ms/1000<=3 or q.spread>.003):
            return
        last=r["last"]
        if last is not None and now-last[0]>10:
            r.update(samples=0,last=None)
        if r["last"] is None or q.time_ms>r["last"][1]:
            r["samples"]+=1
            r["last"]=(now,q.time_ms)
        if (r["samples"]<3 or self.shared_error(now)
                or self.last_network_candle_success is None
                or self.last_network_candle_success<=r["since"]
                or any(w.s["position"] and (not self.quote_is_fresh(w,now)
                           or w.s["live_quote"]["time_ms"]/1000<=r["since"])
                       for w in self.run.engines.values())):
            return
        eligible=[]
        for mode in r["wallets"]:
            w=self.run.engines[mode]
            w.roll_day(now)
            if (w.s["paused"] and not w.resume_blocker() and not w.s["pending"]
                    and not (w.s["position"] or {}).get("exit_requested")
                    and w.s["day_pnl"]>-w.s["day_start"]*w.r.daily_loss_fraction):
                eligible.append(mode)
            else:
                w.event("Paper auto-recovery refused: wallet protection or unresolved exit.",int(now))
        self.cancel_recovery()
        self.run.resume_at=now
        for row in self.rows.values():
            row["fresh"]=False
        for mode in eligible:
            w=self.run.engines[mode]
            w.pause(False)
            w.event("Paper auto-recovery passed; entries enabled for future fresh candles.",int(now))
        self.run.save()

    def _chart_analysis(self,e,symbol,history,f,checks,meta,fresh,now):
        previous=self.chart_seen.get(symbol,0)
        f,checks,meta=super()._chart_analysis(e,symbol,history,f,checks,meta,fresh,now)
        if not f:return f,checks,meta
        extra=extra_analysis(history,f)
        chart=meta["chart_research"]
        side=chart["experimental_signal"]
        enhanced=side if side in ("LONG","SHORT") and extra["ready"] and all(c[side.lower()] for c in extra["checks"]) else "HOLD"
        if self.chart_seen.get(symbol,0)>previous and enhanced!="HOLD":
            self.enhanced_signals+=1
        smc,smc_checks=price_action(history,chart,extra)
        hybrid=smc if smc==chart["baseline_signal"] else "HOLD"
        if self.chart_seen.get(symbol,0)>previous:
            self.smc_signals+=smc!="HOLD"
            self.hybrid_signals+=hybrid!="HOLD"
        result={**meta,"chart_extra":extra,"enhanced_signal":enhanced,
                "standalone_signal":smc,"hybrid_signal":hybrid,"smc_checks":smc_checks}
        if self.run.flexible:
            flex=analyze_flexible(history,chart)
            flex_hybrid=flex["signal"] if flex["signal"]==chart["baseline_signal"] else "HOLD"
            if self.chart_seen.get(symbol,0)>previous:
                self.flex_smc_signals+=flex["signal"]!="HOLD"
                self.flex_hybrid_signals+=flex_hybrid!="HOLD"
            result.update(flexible=flex,flex_smc_signal=flex["signal"],flex_hybrid_signal=flex_hybrid)
        if self.run.amd_ict:
            research=analyze_amd_ict(history,chart)
            if self.chart_seen.get(symbol,0)>previous:
                for mode in RESEARCH_MODES:
                    self.research_signals[mode]+=research[mode]["signal"]!="HOLD"
            result["amd_ict"]=research
        return f,checks,result

    def _candidate(self, e, now):
        # Invoked by SmartRunner.scan with the common state lock held.
        self.run.enforce_end(now)
        if not (self.connected and self.scan_ready(now)
                and self.last_depth_success is not None
                and 0 <= now-self.last_depth_success <= QUOTE_AGE
                and self.run.entries_open(now) and self.recovery is None):
            return None
        for mode, wallet in self.run.engines.items():
            if not wallet.allowed(now):
                continue
            candidates = []
            for row in self.rows.values():
                if not row.get("fresh") or row.get("time", 0)+300 <= self.run.resume_at:
                    continue
                chart = row.get("analysis", {}).get("timeframes", {}).get("chart_research")
                if not chart:
                    continue
                f = row["analysis"]["indicators"]
                meta=row["analysis"]["timeframes"]
                side = (chart["baseline_signal"] if mode=="baseline" else
                        meta.get("standalone_signal","HOLD") if self.run.three_way and mode=="smc" else
                        meta.get("hybrid_signal","HOLD") if mode=="hybrid" else
                        meta.get(mode+"_signal","HOLD") if mode in FLEX_MODES else
                        meta.get("amd_ict",{}).get(mode,{}).get("signal","HOLD") if mode in RESEARCH_MODES else
                        meta.get("enhanced_signal","HOLD") if self.run.enhanced else chart["experimental_signal"])
                if side not in ("LONG", "SHORT"):
                    continue
                # B ignores EMA/RSI entry gates. C requires the intersection.
                analysis=row["analysis"]
                features={**f,"side":side}
                if self.run.three_way and mode!="baseline":
                    features["baseline_side"]=chart["baseline_signal"]
                    gates=(meta["amd_ict"][mode]["checks"] if mode in RESEARCH_MODES else
                           meta["flexible"]["checks"] if mode in FLEX_MODES else meta.get("smc_checks",[]))
                    if mode in RESEARCH_MODES:
                        features["setup_time"]=meta["amd_ict"][mode]["setups"][side.lower()]["sweep"]["time"]
                        if features["setup_time"] <= wallet.s["smart_used"].get(row["symbol"],0):
                            continue
                    analysis={**analysis,"checks":gates if mode in ("smc","flex_smc",*RESEARCH_MODES) else analysis["checks"]+gates}
                candidate = {**row, "analysis": {**analysis, "indicators":features}}
                if SmartRunner._valid_candidate(self, wallet, candidate, now):
                    candidates.append(candidate)
            last = wallet.s["trades"][-1].get("symbol") if wallet.s["trades"] else None
            chosen = min(candidates, key=lambda r: (r["symbol"] == last,
                         -r["analysis"]["indicators"]["volume_ratio"], r["symbol"]), default=None)
            if chosen:
                symbol = chosen["symbol"]
                f=chosen["analysis"]["indicators"]
                if wallet.queue(symbol,f,chosen["time"],self.histories[symbol],now):
                    meta=chosen["analysis"]["timeframes"]
                    extra=meta.get("chart_extra") or extra_analysis(self.histories[symbol],f)
                    plan=entry_plan(symbol,chosen,mode,self.run.enhanced,extra,wallet.r.reward_risk,self.histories[symbol])
                    if self.run.three_way:plan["variant"]="three-way"
                    if mode in FLEX_MODES:
                        flex=meta["flexible"]
                        plan.update(variant="flexible-v1",flexible=deepcopy(flex),bar_seconds=300,
                                    candles=deepcopy(self.histories[symbol][-60:]))
                        key=f["side"].lower()
                        plan["flags"].update({c["name"]:bool(c[key]) for c in flex["checks"][1:2]+flex["supporting"]})
                    if mode in RESEARCH_MODES:
                        model=meta["amd_ict"][mode]
                        plan.update(variant="amd-ict-v1",amd_ict={mode:deepcopy(model)},bar_seconds=300,
                                    candles=deepcopy(self.histories[symbol][-64:]))
                        key=f["side"].lower()
                        plan["flags"].update({c["name"]:bool(c[key]) for c in model["checks"]+model["supporting"]})
                    wallet.s["pending"]["entry_plan"]=plan
        # Parent scan persists both accounts after this hook. Returning None
        # prevents the parent from dispatching A a second time.
        return None

    def shared_error(self, now):
        if self.run.storage_error:
            return self.run.storage_error
        if (not self.connected or self.last_depth_success is None
                or not 0 <= now-self.last_depth_success <= QUOTE_AGE):
            return self.ws_error or "Waiting for a recent MEXC order-book snapshot."
        if not self.scan_ready(now):
            return self.scan_error or "Waiting for a healthy completed-candle scan."
        return None

    def quote_is_fresh(self, wallet, now):
        p = wallet.s["position"]
        if not p:
            return True
        q = wallet.s.get("live_quote")
        return bool(self.connected and q and q["symbol"] == p["symbol"]
                    and self.last_quote_ms.get(p["symbol"]) == q["time_ms"]
                    and -2 <= now-q["time_ms"]/1000 <= QUOTE_AGE)

    def _check_all_stale(self, now):
        # A stale held market pauses every wallet; it is not a simulated exit.
        for wallet in self.run.engines.values():
            pending, p = wallet.s["pending"], wallet.s["position"]
            if pending and now-pending["queued_at"] > QUOTE_AGE:
                self._begin_recovery("Comparison candidate quote expired; all entries paused.",now,reset=False)
                return
            if p and not self.quote_is_fresh(wallet, now):
                q = wallet.s.get("live_quote")
                # This also covers a position restored after a restart.
                if now-(q["time_ms"]/1000 if q else p["opened"]) > QUOTE_AGE:
                    self._begin_recovery("Comparison held quote stale; all entries paused.",now,reset=False)
                    return

    def _poll_once(self):
        """One shared bid/ask snapshot per iteration, delivered to BOTH
        independent wallets if they hold/queued that symbol. Never sum the
        simulated sizes or charge the same wallet twice.
        """
        with self.lock:
            now = self.clock()
            self.run.enforce_end(now)
            if self.run.meta["completed_at"] is not None:
                return 5
            if now < self.depth_backoff_until:
                return max(QUOTE_INTERVAL, self.depth_backoff_until-now)
            self._check_all_stale(now)
            active = {}
            saved = {}
            for wallet in self.run.engines.values():
                p, pending = wallet.s["position"], wallet.s["pending"]
                current = p or pending
                if current:
                    sym = current["symbol"]
                    active[sym] = True
                    if p:
                        spec = Contract(**p["contract"])
                        if sym in saved and spec != saved[sym]:
                            self._connection(False, "Comparison contract snapshots disagree; entries paused.")
                            return QUOTE_INTERVAL
                        saved[sym] = spec
            if active:
                symbol = min(active, key=lambda x: (self.attempted_quotes.get(x, -1),
                                                     x not in saved, x))
            else:
                # When both are flat, keep checking one eligible public market
                # so Start is not possible until quotes really work.
                symbol = next(iter(self.eligible()), None)
            if not symbol:
                return QUOTE_INTERVAL
            spec = self.contracts.get(symbol)
            if symbol in saved:
                if spec is not None and spec != saved[symbol]:
                    self._connection(False, "MEXC contract metadata changed; paper positions require review.")
                    return QUOTE_INTERVAL
                spec = saved[symbol]
            if spec is None:
                self._connection(False, "MEXC contract metadata unavailable; all entries paused.")
                return QUOTE_INTERVAL
            self.attempted_quotes = {k: v for k, v in self.attempted_quotes.items() if k in active}
            self.attempted_quotes[symbol] = now
            self.quote_checks += 1
            start = now
        try:
            q = self.market.quote(symbol, spec)
            if (not isinstance(q, MexcQuote) or q.symbol != symbol or q.spec != spec
                    or not q.fresh(self.clock())):
                raise ValueError("Invalid comparison depth snapshot.")
        except Exception as exc:
            with self.lock:
                if isinstance(exc, HTTPError) and exc.code in (401,403,429,451):
                    self.depth_backoff_until = self.clock()+60
                reason=describe_feed_error(exc)+" All paper entries paused."
                if self._temporary_fault(exc):
                    # Keep trying the same public endpoint; respect rate limits.
                    self.connected=False;self.ws_error=reason
                    self.last_quote_ms.clear()
                    self._begin_recovery(reason,self.clock())
                else:
                    self._connection(False,reason)
                return max(QUOTE_INTERVAL, self.depth_backoff_until-self.clock())
        with self.lock:
            now = self.clock()
            self.run.enforce_end(now)
            self.last_depth_success = now
            self.last_depth_latency = max(0, now-start)
            self._connection(True)
            if q.time_ms > self.last_quote_ms.get(symbol, 0):
                self.last_quote_ms[symbol] = q.time_ms
                changed = False
                ready = (self.run.entries_open(now) and self.scan_ready(now)
                         and not self.run.storage_error and self.recovery is None)
                for mode,wallet in self.run.engines.items():
                    p, pending = wallet.s["position"], wallet.s["pending"]
                    current = p or pending
                    if not current or current["symbol"] != symbol:
                        continue
                    if p:
                        self.exit_checks += 1
                    if wallet.on_quote(q, now, ready):
                        changed = True
                    if (self.recovery and mode in self.recovery["wallets"]
                            and (wallet.s["position"] or {}).get("exit_requested")):
                        self.recovery["wallets"].remove(mode)
                        wallet.event("Paper auto-recovery refused: unresolved paper exit requires review.",int(now))
                        changed=True
                        if not self.recovery["wallets"]:
                            self.cancel_recovery()
                sampled = self.run.sample_equities(now)
                if changed or sampled:
                    self.run.save()
                self._consider_comparison_recovery(q,now)
            self._check_all_stale(now)
            self.run.complete_if_flat(now)
        return QUOTE_INTERVAL


class PaperComparison:
    """Fixed experiment configuration and atomic persistence of both wallets."""
    def __init__(self, path, reward_risk=None, market=None, clock=time.time, enhanced=None, three_way=None, flexible=None, amd_ict=None):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.clock = clock
        self.storage_error = None
        self.alerts=None
        self.alert_error=None
        self.scan_error = None
        self.resume_at = math.inf
        self.engines = {}
        data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None
        if amd_ict and (flexible or three_way or enhanced is not None):
            raise ValueError("AMD/ICT comparison defines its own layout; omit other layout flags.")
        if flexible and (three_way or enhanced is not None):
            raise ValueError("Flexible comparison is a separate layout; omit --three-way and --enhanced-smc.")
        schema=data.get("schema") if data is not None else (4 if amd_ict else 3 if flexible else 2 if three_way else 1)
        if (schema not in (1,2,3,4) or (three_way is not None and bool(three_way)!=(schema==2))
                or (flexible is not None and bool(flexible)!=(schema==3))
                or (amd_ict is not None and bool(amd_ict)!=(schema==4))):
            raise ValueError("Existing wallet layout is fixed. Use a new run ID for a new comparison.")
        self.schema=schema
        self.three_way=schema in (2,3,4)
        self.flexible=schema in (3,4)
        self.amd_ict=schema==4
        if self.three_way and enhanced is not None:
            raise ValueError("Multi-wallet mode defines its own SMC rules; omit --enhanced-smc.")
        self.modes=SEVEN_MODES if self.amd_ict else FIVE_MODES if self.flexible else THREE_MODES if self.three_way else MODES
        self.samples = {mode: [] for mode in self.modes}
        if data is not None:
            if set(data.get("wallets", {})) != set(self.modes):
                raise ValueError("Invalid comparison state; no wallet was reset.")
            self.meta = data["experiment"]
            variant=self.meta.setdefault("smc_variant","classic")
            if (schema==4 and variant!="amd-ict-v1") or (schema==3 and variant!="flexible-v1") or (schema==2 and variant!="three-way") or (schema==1 and variant not in ("classic","enhanced")):
                raise ValueError("Saved comparison layout and strategy mismatch; no reset.")
            if variant not in ("classic","enhanced","three-way","flexible-v1","amd-ict-v1") or (enhanced is not None and enhanced!=(variant=="enhanced")):
                raise ValueError("Existing SMC rules are fixed. Use a new run ID for an enhanced test.")
            self.enhanced=variant=="enhanced"
            self.samples = data.get("equity_samples",self.samples)
            if not isinstance(self.samples,dict) or set(self.samples)!=set(self.modes):
                raise ValueError("Invalid comparison equity samples; no reset.")
            for samples in self.samples.values():
                if (not isinstance(samples,list) or len(samples)>680 or
                    any(not isinstance(p,dict) or set(p)!={"time","value"} or type(p["time"]) is not int
                        or p["time"]<=0 or type(p["value"]) not in (int,float) or not math.isfinite(p["value"])
                        for p in samples) or
                    any(b["time"]<=a["time"] for a,b in zip(samples,samples[1:]))):
                    raise ValueError("Invalid comparison equity history; no reset.")
            rr = self.meta["reward_risk"]
            if rr not in (2,3) or (reward_risk is not None and rr != reward_risk):
                raise ValueError("Existing comparison has fixed reward:risk; choose a new run ID.")
            start, end, stopped, completed = (self.meta[k] for k in ("started_at","ends_at","stopped_at","completed_at"))
            if ((start is None) != (end is None) or
                    (start is not None and (type(start) is not int or end != start+WEEK)) or
                    (stopped is not None and (start is None or type(stopped) is not int or not start <= stopped <= end)) or
                    (completed is not None and (stopped is None or type(completed) is not int or completed < stopped))):
                raise ValueError("Invalid experiment timestamps; no wallet was reset.")
            for mode in self.modes:
                state = data["wallets"][mode]
                if (state.get("chart_mode") != self.engine_mode(mode) or state.get("portfolio_limit") != 1
                        or state["paper_risk"].get("reward_risk") != rr
                        or state["paper_risk"].get("equity_floor") != FLOOR):
                    raise ValueError("Comparison strategies or fixed risk settings mismatch; no reset.")
                e = ComparisonEngine(Rules(starting_balance=BALANCE, reward_risk=rr,
                                              equity_floor=FLOOR), state, enhanced=self.enhanced and mode=="smc", strategy=mode if self.three_way else None)
                if completed is not None and (e.s["position"] or e.s["pending"]):
                    raise ValueError("Completed comparison has unresolved position; no reset.")
                e.pause(True)
                self.engines[mode] = e
        else:
            rr = 2 if reward_risk is None else reward_risk
            if type(rr) is not int or rr not in (2,3):
                raise ValueError("Reward:risk must be 2 or 3.")
            self.enhanced=bool(enhanced)
            self.meta = dict(reward_risk=rr, started_at=None, ends_at=None,
                             stopped_at=None, completed_at=None, stop_reason=None,
                             smc_variant="amd-ict-v1" if self.amd_ict else "flexible-v1" if self.flexible else "three-way" if self.three_way else "enhanced" if self.enhanced else "classic")
            for mode in self.modes:
                e = ComparisonEngine(Rules(starting_balance=BALANCE, reward_risk=rr,
                                              equity_floor=FLOOR), enhanced=self.enhanced and mode=="smc", strategy=mode if self.three_way else None)
                e.configure_risk(rr, FLOOR, chart_mode=self.engine_mode(mode), max_positions=1)
                self.engines[mode] = e
        self.runner = ComparisonRunner(self, market=market, clock=clock)
        self.enforce_end(self.clock())
        self.save()

    def engine_mode(self, mode):
        # Standalone SMC is admitted by its separate gate, not the legacy
        # SMC filter which assumes a baseline signal. Hybrid uses both.
        return ("smc" if mode=="hybrid" else "baseline") if self.three_way else mode

    def save(self):
        # No two-file partial commits: both wallet states and the deadline
        # share one atomic JSON replacement. A write failure freezes entries.
        try:
            atomic_json(self.path, {"schema": self.schema, "experiment": self.meta,
                                   "equity_samples": self.samples,
                                   "wallets": {k: e.s for k, e in self.engines.items()}})
        except OSError:
            self.runner.cancel_recovery()
            self.storage_error = "Could not save comparison state; all entries paused. Check storage and restart."
            for e in self.engines.values():
                if not e.s["paused"] or e.s["pending"]:
                    e.pause(True)
            raise

    def pause_entries(self, reason, now):
        changed = False
        for e in self.engines.values():
            if not e.s["paused"] or e.s["pending"]:
                e.pause(True)
                e.event(reason, int(now))
                changed = True
        if changed:
            self.resume_at = math.inf
            self.save()

    def entries_open(self, now):
        return (self.meta["started_at"] is not None and self.meta["stopped_at"] is None
                and self.meta["started_at"] <= now < self.meta["ends_at"]
                and not self.storage_error)

    def finish(self, now, reason):
        if self.meta["stopped_at"] is not None:
            return
        if self.meta["started_at"] is None:
            raise ValueError("Start the comparison first.")
        self.runner.cancel_recovery()
        self.meta["stopped_at"] = min(int(now), self.meta["ends_at"])
        self.meta["stop_reason"] = reason
        self.resume_at = math.inf
        for e in self.engines.values():
            e.pause(True)
            p = e.s["position"]
            if p and not p.get("exit_requested"):
                p["exit_requested"] = "Comparison window ended"
                e.event("Comparison ending; waiting for valid executable paper exit quote.", int(now))
        self.complete_if_flat(now)
        self.save()

    def complete_if_flat(self, now):
        if (self.meta["stopped_at"] is not None and self.meta["completed_at"] is None
                and all(not (e.s["position"] or e.s["pending"]) for e in self.engines.values())):
            self.meta["completed_at"] = int(now)
            self.record_equities(now)
            self.sample_equities(now,force=True)
            self.save()

    def enforce_end(self, now):
        if (self.meta["ends_at"] is not None and self.meta["stopped_at"] is None
                and now >= self.meta["ends_at"]):
            self.finish(now, "Seven-day comparison window ended")

    def sample_equities(self, now, force=False):
        """Persist at most one fresh mark per 15m bucket, plus final equity.
        This retains a week's curve independently of engine tick-history limits.
        Never synthesize a mark for an open position during an outage.
        """
        if self.meta["started_at"] is None or (self.meta["stopped_at"] is not None and not force):
            return False
        changed = False
        for mode, e in self.engines.items():
            if not self.runner.quote_is_fresh(e,now):
                continue
            samples = self.samples[mode]
            stamp = int(now)
            if samples and stamp == samples[-1]["time"] and force:
                samples[-1]["value"] = e.equity()
                changed = True
                continue
            if samples and (stamp <= samples[-1]["time"] or
                            (not force and stamp//900 == samples[-1]["time"]//900)):
                continue
            samples.append({"time":stamp,"value":e.equity()})
            if len(samples)>680:
                del samples[0]
            changed = True
        return changed

    def record_equities(self, now):
        for e in self.engines.values():
            e._record_equity(now)

    def tick(self):
        try:
            with self.lock:
                self.enforce_end(self.clock())
                if self.meta["stopped_at"] is not None:
                    return
            self.runner.scan()
        except Exception as exc:
            with self.lock:
                self.scan_error = describe_feed_error(exc)+" Comparison candle scan stopped."
                self.runner.scan_error = self.scan_error
                try:self.runner._pause(self.engines["baseline"],self.scan_error,self.clock())
                except OSError:pass

    def control_result(self, action, expected=None):
        def refuse(code, message):
            return code, {"ok": False, "mode": "PAPER", "error": message}
        with self.lock:
            now = self.clock()
            if action == "live":
                return refuse(403, "Live orders are locked.")
            if expected is not None and expected != self.path.stem:
                return refuse(409, "Comparison identity changed. Refresh first.")
            try:
                self.enforce_end(now)
                if self.storage_error:
                    return refuse(503, self.storage_error)
                if action == "pause":
                    if self.runner.recovery:
                        for mode in self.runner.recovery["wallets"]:
                            self.engines[mode].event("Paper auto-recovery cancelled by owner.",int(now))
                        self.runner.cancel_recovery()
                        self.save()
                    self.pause_entries("Comparison manually paused; paper stops stay active.", now)
                elif action == "finish":
                    self.finish(now, "Comparison ended early by owner")
                elif action == "resume":
                    if self.meta["stopped_at"] is not None:
                        return refuse(409, "This comparison has ended. Use a new run ID for another test.")
                    error = self.runner.shared_error(now)
                    if error:
                        return refuse(409, error)
                    eligible = []
                    for mode, e in self.engines.items():
                        e.roll_day(now)
                        if (not e.resume_blocker()
                                and e.s["day_pnl"] > -e.s["day_start"]*e.r.daily_loss_fraction
                                and self.runner.quote_is_fresh(e, now)):
                            eligible.append(mode)
                    if not eligible:
                        return refuse(409, "No wallet can resume within paper risk and data gates.")
                    if self.meta["started_at"] is None:
                        if len(eligible) != len(self.engines):
                            return refuse(409, "All new wallets must be ready before starting the comparison.")
                        self.meta.update(started_at=int(now), ends_at=int(now)+WEEK)
                        self.record_equities(now)
                        self.sample_equities(now,force=True)
                    # Never reset the seven-day window or a halted account on resume.
                    self.runner.cancel_recovery()
                    self.resume_at = now
                    for mode in eligible:
                        e = self.engines[mode]
                        if e.s["paused"]:
                            e.pause(False)
                    for row in self.runner.rows.values():
                        row["fresh"] = False
                    self.save()
                else:
                    return refuse(404, "Unknown comparison control.")
            except ValueError as exc:
                return refuse(409, str(exc))
            except OSError:
                return refuse(503, self.storage_error or "Could not save comparison state.")
            return 200, {"ok": True, "mode": "PAPER"}

    def chart(self,symbol,timeframe=None):
        """Read only the selected cached market; no additional network call."""
        with self.lock:
            if not valid_feed_symbol("mexc",symbol):
                raise ValueError("Select a valid MEXC perpetual market.")
            h=self.runner.histories.get(symbol,[])
            row=self.runner.rows.get(symbol,{})
            a=row.get("analysis",{})
            meta=a.get("timeframes",{})
            # Display settings are read-only; never modify the scanner or gates.
            period=(300 if self.flexible else 900) if timeframe is None else timeframe
            if type(period) is not int or period not in CHART_PERIODS:
                raise ValueError("Unsupported chart timeframe.")
            # Only completed aggregates; never synthesize missing or partial bars.
            bars=h[-60:] if period==300 else aggregate(h,period)[-60:]
            now=self.clock()
            fresh=bool(h and row.get("time")==int(now)//300*300-300 and not row.get("error") and not self.runner.shared_error(now))
            return {"symbol":symbol,"candles":deepcopy(bars),"bar_seconds":period,
                "amd_distribution":display_amd_distribution(h,(meta.get("amd_ict") or {}).get("amd"),bars,period),
                "fresh":fresh,
                "display_fresh":bool(fresh and bars and bars[-1]["time"]==int(now)//period*period-period),
                "signal":row.get("signal","Waiting for candles"),"chart":deepcopy(meta.get("chart_research")),
                "extra":deepcopy(meta.get("chart_extra")),"enhanced_signal":meta.get("enhanced_signal","HOLD"),
                "standalone_signal":meta.get("standalone_signal","HOLD"),"hybrid_signal":meta.get("hybrid_signal","HOLD"),
                "amd_ict":deepcopy(meta.get("amd_ict")), "flexible":deepcopy(meta.get("flexible")),"flex_hybrid_signal":meta.get("flex_hybrid_signal","HOLD"),
                "positions":[{"account":mode,**compact_record(e.s["position"])} for mode,e in self.engines.items()
                             if e.s["position"] and e.s["position"]["symbol"]==symbol]}

    def plan_chart(self,account,symbol,signal):
        with self.lock:
            if account not in self.modes or not valid_feed_symbol("mexc",symbol) or type(signal) is not int:
                raise ValueError("Invalid recorded plan reference.")
            s=self.engines[account].s
            for record in [s["position"],s["pending"],*reversed(s["trades"])]:
                p=(record or {}).get("entry_plan")
                if p and p["symbol"]==symbol and p["signal_time"]==signal and p.get("candles"):
                    # The candles end at the historical signal. Outcome prices
                    # can be shown as labeled levels, never as invented candles.
                    levels={"account":account,"entry":record.get("entry",p["reference_price"]),
                            "stop":record.get("stop",p["estimated_stop"]),
                            "target":record.get("target",p["estimated_target"]),
                            "exit":record.get("exit")}
                    return {"symbol":symbol,"candles":deepcopy(p["candles"]),"archived":True,
                            "bar_seconds":p.get("bar_seconds",900),"flexible":deepcopy(p.get("flexible")), "amd_ict":deepcopy(p.get("amd_ict")),
                            "amd_distribution":display_amd_distribution(p["candles"],(p.get("amd_ict") or {}).get("amd"),p["candles"],300) if p.get("bar_seconds")==300 else {},
                            "signal_time":signal,"signal":p["side"],"chart":deepcopy(p["chart"]),
                            "extra":deepcopy(p["extra"]),"enhanced_signal":"Archived plan",
                            "positions":[levels],"outcome":record.get("pnl")}
            raise ValueError("Recorded plan chart not available.")

    def status(self):
        with self.lock:
            now = self.clock()
            try:self.enforce_end(now)
            except OSError:pass
            wallets = []
            for mode, e in self.engines.items():
                s, trades = e.s, e.s["trades"]
                wins = sum(t["pnl"] > 0 for t in trades)
                losses = sum(t["pnl"] < 0 for t in trades)
                gross_wins = sum(t["pnl"] for t in trades if t["pnl"] > 0)
                gross_losses = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
                realized = sum(t["pnl"] for t in trades)
                wallets.append(dict(id=mode, name=(RESEARCH_NAMES[mode] if mode in RESEARCH_MODES else FLEX_NAMES[mode] if mode in FLEX_MODES else THREE_NAMES[mode] if self.three_way else "Baseline + enhanced SMC" if mode=="smc" and self.enhanced else NAMES[mode]), checks=len(GATE_NAMES[mode]) if mode in RESEARCH_MODES else 4 if mode=="flex_smc" else 13 if mode=="flex_hybrid" else (9 if mode=="baseline" else 6 if mode=="smc" else 15) if self.three_way else 9 if mode=="baseline" else 14 if self.enhanced else 12,
                    supporting_checks=1 if mode=="ict" else 2 if mode in FLEX_MODES else 0, starting_balance=BALANCE,
                    equity=e.equity(), realized_pnl=realized, net_pnl=e.equity()-BALANCE,
                    balance=s["balance"], trade_count=len(trades), wins=wins, losses=losses,
                    breakeven=len(trades)-wins-losses, win_rate=100*wins/len(trades) if trades else None,
                    max_drawdown=100*s["max_drawdown"], avg_trade=realized/len(trades) if trades else None,
                    profit_factor=gross_wins/gross_losses if gross_losses else None,
                    fees=sum(t["fees"] for t in trades)+(s["position"]["entry_fee"] if s["position"] else 0),
                    paused=s["paused"], halted=s["account_halted"],
                    resume_blocker=e.resume_blocker(),
                    daily_blocked=(s["day"]==day_at(now) and s["day_pnl"]<=-s["day_start"]*e.r.daily_loss_fraction),
                    position=compact_record(s["position"]),
                    pending=compact_record(s["pending"]), quote_fresh=self.runner.quote_is_fresh(e, now),
                    last_quote=deepcopy(s.get("live_quote")), trades=[compact_record(t) for t in trades[-100:]],
                    equity_curve=deepcopy(self.samples[mode]), events=deepcopy(s["events"][-10:]),
                    breakdown=breakdown(trades)))
            eligible = self.runner.eligible()
            current = int(now)//300*300-300
            # Only lightweight status, not all 512 market histories.
            return dict(mode="PAPER", live_enabled=False, comparison_id=self.path.stem,
                experiment=dict(self.meta), now=int(now), wallets=wallets,
                markets=sorted(set(eligible)|{p["symbol"] for e in self.engines.values() for p in [e.s["position"],e.s["pending"]] if p}),
                alerts=self.alerts.status() if self.alerts else {"enabled":False,"error":self.alert_error},
                data_error=(self.storage_error if self.meta["completed_at"] is not None else self.runner.shared_error(now)),
                recovery=dict(enabled=True,pending=self.runner.recovery is not None,
                    since=self.runner.recovery["since"] if self.runner.recovery else None,
                    wallets=list(self.runner.recovery["wallets"]) if self.runner.recovery else []),
                scan=dict(eligible=len(eligible), warmed=sum(s in self.runner.histories for s in eligible),
                    current=sum(s in eligible and r.get("time")==current for s,r in self.runner.rows.items()),
                    quote_checks=self.runner.quote_checks, chart_counts=dict(self.runner.chart_counts),enhanced_signals=self.runner.enhanced_signals,standalone_signals=self.runner.smc_signals,hybrid_signals=self.runner.hybrid_signals,
                    flex_smc_signals=self.runner.flex_smc_signals,flex_hybrid_signals=self.runner.flex_hybrid_signals,
                    research_signals=dict(self.runner.research_signals)),
                rules=dict(starting_balance=BALANCE, equity_floor=FLOOR,
                    reward_risk=self.meta["reward_risk"],
                    risk_fraction=self.engines["baseline"].r.risk_fraction,
                    daily_loss_fraction=self.engines["baseline"].r.daily_loss_fraction,
                    leverage=self.engines["baseline"].r.leverage,
                    margin_fraction=self.engines["baseline"].r.margin_fraction,
                    fee=self.engines["baseline"].r.fee, slippage=self.engines["baseline"].r.slippage,
                    max_positions=1, funding_in_pnl=False))


def main():
    parser = argparse.ArgumentParser(description="Futures Sentinel · one-week shared-feed PAPER comparison")
    parser.add_argument("--run-id", default="week1", help="Use the SAME ID to resume; a new ID starts fresh wallets.")
    parser.add_argument("--reward-risk", type=int, choices=(2,3), help="New run only; default 2:1")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--enhanced-smc",action="store_true",default=None,help="NEW run only: require liquidity sweep and order block as well.")
    parser.add_argument("--three-way",action="store_true",default=None,help="NEW run only: standalone SMC, RSI/EMA and hybrid wallets.")
    parser.add_argument("--flexible-smc",action="store_true",default=None,help="NEW run only: five wallets, strict vs flexible 5m FVG retest.")
    parser.add_argument("--amd-ict",action="store_true",default=None,help="NEW run only: seven wallets, including AMD and ICT paper research.")
    parser.add_argument("--telegram",action="store_true",help="Enable local private Telegram notifications.")
    parser.add_argument("--remote-view-host",help="Optional exact PC Tailscale DNS name for a read-only HTTPS mirror.")
    parser.add_argument("--remote-view-port",type=int,default=8082,help="Loopback-only read-only mirror port (default 8082).")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", args.run_id):
        parser.error("Run ID must be 1–48 letters, digits, underscores or hyphens.")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid local port.")
    if not 1 <= args.remote_view_port <= 65535 or (args.remote_view_host and args.remote_view_port==args.port):
        parser.error("Remote view needs a different valid loopback port.")
    if args.remote_view_host is not None:
        try:
            args.remote_view_host=validate_remote_host(args.remote_view_host)
        except ValueError as exc:
            parser.error(str(exc))
    password = os.getenv("DASHBOARD_PASSWORD") or getpass.getpass("Choose dashboard password (16+ characters): ")
    if len(password) < 16:
        parser.error("Password must have at least 16 characters.")
    path = ROOT/"state"/"comparison"/(args.run_id+".json")
    with scope_lease(path):
        run = PaperComparison(path, args.reward_risk, enhanced=args.enhanced_smc,three_way=args.three_way,flexible=args.flexible_smc,amd_ict=args.amd_ict)
        from comparison_alerts import setup_alerts
        setup_alerts(run, args.telegram or os.getenv("BOT_TELEGRAM","0")=="1")
        server = make_server(run, password, args.port, comparison=True)
        viewer=None
        if args.remote_view_host:
            try:
                viewer=make_server(run,password,args.remote_view_port,comparison=True,
                                   remote_host=args.remote_view_host)
            except (OSError,ValueError):
                server.server_close()
                raise
        stop = threading.Event()
        def scan_loop():
            while not stop.is_set():
                run.tick()
                stop.wait(run.runner.scan_interval)
        scanner = threading.Thread(target=scan_loop, daemon=True)
        quotes = threading.Thread(target=run.runner.quote_loop, args=(stop,), daemon=True)
        scanner.start(); quotes.start()
        viewer_thread=threading.Thread(target=viewer.serve_forever,daemon=True) if viewer else None
        if viewer_thread:viewer_thread.start()
        alert_thread=threading.Thread(target=run.alerts.loop,args=(stop,),daemon=True) if run.alerts else None
        if alert_thread:alert_thread.start()
        print(f"Futures Sentinel · PAPER COMPARISON · {args.run_id}", flush=True)
        print(f"Open http://127.0.0.1:{server.server_port} · username owner · no real funds.", flush=True)
        print(f"{len(run.engines)} $100 virtual wallets are separate from regular phone.py accounts. Start via dashboard.", flush=True)
        if viewer:
            print(f"Phone read-only view: https://{args.remote_view_host}/ · configure Tailscale Serve for loopback port {viewer.server_port}.",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping comparison. Restart with the same run ID to resume.")
        finally:
            stop.set()
            if viewer:
                viewer.shutdown()
                viewer.server_close()
                viewer_thread.join()
            server.server_close()
            scanner.join()
            quotes.join()
            if alert_thread:alert_thread.join()
            with run.lock:
                run.pause_entries("Comparison process stopped; explicit resume required.", run.clock())
                run.save()


if __name__ == "__main__":
    main()
