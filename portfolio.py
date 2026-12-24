"""Opt-in two-position MEXC paper portfolio; one wallet, no private endpoints.

The legacy position field remains an occupancy/primary-position projection for
account switching and existing UI/API clients. Portfolio positions and marks
are saved atomically with the wallet; no second wallet or per-symbol balance.
"""
from dataclasses import asdict
from decimal import Decimal, ROUND_DOWN
import math
from urllib.error import HTTPError

from paper_accounts import AccountError

from market import valid_feed_symbol
from mexc_smart import (Contract, MexcQuote, MexcSmartEngine, MexcSmartRunner,
                        QUOTE_INTERVAL)
from smart import MAX_SPREAD, QUOTE_AGE
from chart_research import CHART_MODES, analyze_chart

MARGIN_PER_POSITION = .32
TOTAL_MARGIN = .64
TOTAL_RISK = .02
_UNCHANGED = object()


class MexcPortfolioEngine(MexcSmartEngine):
    def __init__(self, rules=None, state=None):
        # Check the persisted occupancy projection BEFORE parent floor logic.
        if state and state.get("portfolio_limit", 1) == 2:
            positions = state.get("portfolio_positions")
            if (not isinstance(positions, dict) or len(positions) > 2 or
                    any(not isinstance(p, dict) or p.get("symbol") != symbol
                        or not valid_feed_symbol("mexc", symbol)
                        for symbol, p in positions.items()) or
                    state.get("position") != next(iter(positions.values()), None)):
                raise ValueError("Inconsistent saved paper portfolio; no state reset.")
        # Make older, single-position-only releases fail closed rather than
        # silently reading just the primary position of a multi-position wallet.
        if state and (state.get("portfolio_limit")==2 or state.get("chart_mode")=="smc"):
            state=dict(state)
            state["paper_risk"]=dict(state["paper_risk"])
            state["paper_risk"].pop("portfolio_schema",None)
            state["paper_risk"].pop("chart_schema",None)
        super().__init__(rules, state)
        limit = self.s.setdefault("portfolio_limit", 1)
        if type(limit) is not int or limit not in (1, 2):
            raise ValueError("Invalid saved portfolio limit.")
        mode=self.s.setdefault("chart_mode","baseline")
        if mode not in CHART_MODES:raise ValueError("Invalid saved paper chart mode.")
        if mode=="smc":self.s["paper_risk"]["chart_schema"]=1
        self.s.setdefault("portfolio_positions", {})
        self.s.setdefault("portfolio_marks", {})
        if not self.multi and self.s["portfolio_positions"]:
            raise ValueError("Cannot ignore saved portfolio positions.")
        if self.multi:
            if self.r.equity_floor is None:raise ValueError("Saved portfolio requires an equity floor.")
            self._sync_primary()
            self.s["paper_risk"]["portfolio_schema"]=2

    @property
    def multi(self):
        return self.s.get("portfolio_limit", 1) == 2

    @property
    def positions(self):
        return self.s["portfolio_positions"]

    @property
    def marks(self):
        return self.s["portfolio_marks"]

    def _sync_primary(self):
        self.s["position"] = next(iter(self.positions.values()), None)
        p = self.s["position"]
        self.s["live_quote"] = self.marks.get(p["symbol"]) if p else None

    @property
    def chart_mode(self):
        return self.s["chart_mode"]

    def configure_risk(self, reward_risk, equity_floor, acknowledge=False, max_positions=_UNCHANGED,
                       chart_mode=_UNCHANGED):
        mode=self.chart_mode if chart_mode is _UNCHANGED else chart_mode
        if mode not in CHART_MODES:raise ValueError("Paper chart mode must be baseline or smc.")
        limit = self.s["portfolio_limit"] if max_positions is _UNCHANGED else max_positions
        if type(limit) is not int or limit not in (1, 2):
            raise ValueError("Maximum simultaneous positions must be 1 or 2.")
        if limit == 2 and equity_floor is None:
            raise ValueError("Set an account equity floor before enabling two-position mode.")
        super().configure_risk(reward_risk, equity_floor, acknowledge)
        if limit != self.s["portfolio_limit"]:
            self.s.update(portfolio_limit=limit, portfolio_positions={}, portfolio_marks={}, live_quote=None)
            self.event(f"Paper portfolio limit set to {limit}; entries remain paused.")
        if self.multi:self.s["paper_risk"]["portfolio_schema"]=2
        if mode!=self.chart_mode:
            self.s["chart_mode"]=mode
            self.event("Paper chart mode set to "+mode+"; entries remain paused.")
        if mode=="smc":self.s["paper_risk"]["chart_schema"]=1

    def _raw(self, p):
        q = self.marks.get(p["symbol"])
        return (q["bid"] if p["direction"] == 1 else q["ask"]) if q else p["entry"]

    def _exit_value(self, p, raw):
        fill = raw*(1-p["direction"]*self.r.slippage)
        return p["direction"]*p["qty"]*(fill-p["entry"])-p["qty"]*fill*self.r.fee

    def equity(self, price=None):
        if not self.multi:
            return super().equity(price)
        return self.s["balance"] + sum(self._exit_value(p, self._raw(p)) for p in self.positions.values())

    def used_margin(self):
        return sum(p["margin"] for p in self.positions.values())

    def reserved_risk(self):
        # Never release original risk merely because an unrealized gain appeared.
        return sum(max(p["risk"], self._exit_value(p,self._raw(p))-self._exit_value(p,p["stop"]))
                   for p in self.positions.values())

    def _basis(self):
        return max(0, min(self.s["balance"], self.equity()))

    def _daily_room(self):
        s = self.s
        return min(s["day_pnl"], self.equity()-s["day_start"], 0) + s["day_start"]*self.r.daily_loss_fraction

    def _fresh_marks(self, now):
        return all(symbol in self.marks and -2 <= now-self.marks[symbol]["time_ms"]/1000 <= QUOTE_AGE
                   for symbol in self.positions)

    def halt_account(self, t=None):
        super().halt_account(t)
        if self.multi:
            for p in self.positions.values():
                p["exit_requested"] = "Account equity floor"

    def open_positions(self):
        return list(self.positions.values()) if self.multi else ([self.s["position"]] if self.s["position"] else [])

    def resume_blocker(self):
        if any(p.get("exit_requested") for p in self.open_positions()):
            return "Wait for requested paper exits before starting."
        return super().resume_blocker()

    def request_close(self, targets, all_positions, now):
        """Latch a paper-only exit request; the quote worker, not the HTTP
        handler, determines the modeled fill. Validate the entire snapshot first.
        """
        if type(all_positions) is not bool or not isinstance(targets, list) or not 1<=len(targets)<=2:
            raise ValueError("Select one or both open paper positions.")
        selected=set()
        for target in targets:
            if (not isinstance(target,dict) or set(target)!={"symbol","opened"}
                    or not valid_feed_symbol("mexc",target["symbol"])
                    or type(target["opened"]) is not int or target["opened"]<=0):
                raise ValueError("Invalid paper position reference.")
            key=(target["symbol"],target["opened"])
            if key in selected:raise ValueError("Duplicate paper position reference.")
            selected.add(key)
        current={(p["symbol"],p["opened"]):p for p in self.open_positions()}
        if (not selected.issubset(current) or (all_positions and selected!=set(current))
                or (not all_positions and len(selected)!=1)):
            raise ValueError("Open paper positions changed. Refresh and confirm again.")
        # Cancel any queued entry, including while a scanner review is in flight.
        if not self.s["paused"] or self.s["pending"]:self.pause(True)
        for key,p in current.items():
            if key in selected and not p.get("exit_requested"):
                p["exit_requested"]="Manual paper close"
                self._position_event(p["symbol"],"Paper exit triggered by manual close request; awaiting a valid quote and sufficient displayed liquidity.",now)
        return len(selected)

    def allowed(self, now):
        if not self.multi:
            return super().allowed(now)
        self.roll_day(now)
        s = self.s
        if self.floor_reached(self.equity()):
            self.halt_account(int(now))
        return (not s["paused"] and not s["account_halted"] and not s["pending"]
                and len(self.positions)<2 and self._fresh_marks(now)
                and not any(p.get("exit_requested") for p in self.positions.values())
                and self._basis()>0 and self._daily_room()>self.reserved_risk()
                and self.reserved_risk()<self._basis()*TOTAL_RISK
                and self.used_margin()<self._basis()*TOTAL_MARGIN)

    def queue(self, symbol, features, stamp, history, now):
        if self.chart_mode=="smc":
            # Recheck the experimental filter at admission, not only in the
            # displayed scanner row. No warm-up/stale or future-candle entries.
            if (not history or history[-1]["time"]!=stamp or stamp+300>now or
                    stamp!=int(now)//300*300-300 or features.get("side") not in ("LONG","SHORT")):
                return False
            if analyze_chart(history,features,self.r.reward_risk)["experimental_signal"]!=features["side"]:
                return False
        features={**features,"chart_mode":self.chart_mode}
        if not self.multi:
            return super().queue(symbol, features, stamp, history, now)
        if (symbol in self.positions or not self.allowed(now) or not valid_feed_symbol("mexc", symbol)
                or features["side"] not in ("LONG","SHORT") or stamp!=int(now)//300*300-300
                or self.s["smart_used"].get(symbol)==features["setup_time"]):
            return False
        self.s.update(focus_symbol=symbol, history=history, last_time=stamp,
                      pending={**features,"symbol":symbol,"time":stamp,"queued_at":int(now)},
                      last_signal=features["side"])
        self.s["smart_used"][symbol]=features["setup_time"]
        self.event(f"{symbol} {features['side']} confirmed; awaiting fresh quote.",int(now))
        return True

    def _open_quote(self,q,now,pending,entry,size):
        super()._open_quote(q,now,pending,entry,size)
        if self.s["position"]:self.s["position"]["chart_mode"]=pending.get("chart_mode","baseline")

    def _exit_quote(self,q,c,raw,reason):
        mode=self.s["position"].get("chart_mode","baseline")
        closed=super()._exit_quote(q,c,raw,reason)
        if closed:self.s["trades"][-1]["chart_mode"]=mode
        return closed

    def _open_portfolio(self,q,now,pending):
        r,s=self.r,self.s
        d=1 if pending["side"]=="LONG" else -1
        entry=(q.ask if d==1 else q.bid)*(1+d*r.slippage)
        if abs(entry-pending["price"])>2*pending["atr"]:
            return
        distance=max(pending["atr"]*1.5,entry*.003)
        stop=entry-d*distance
        target=entry+d*r.reward_risk*distance
        if min(stop,target)<=0:return
        stop_fill=stop*(1-d*r.slippage)
        unit_loss=abs(entry-stop_fill)+(entry+stop_fill)*r.fee
        basis=self._basis()
        margin_unit=entry/r.leverage
        used=self.used_margin()
        reserve=self.reserved_risk()
        # Use post-planned-loss headroom, not leveraged notional or unrealized gains.
        # These caps shrink quantity instead of rounding up to a minimum order.
        budget=min(basis*r.risk_fraction, self._daily_room()-reserve,
                   self.equity()-r.equity_floor-reserve)
        qty=min(budget/unit_loss,
                (basis*TOTAL_RISK-reserve)/(unit_loss*(1+TOTAL_RISK)),
                basis*MARGIN_PER_POSITION/(margin_unit+MARGIN_PER_POSITION*unit_loss),
                (basis*TOTAL_MARGIN-used)/(margin_unit+TOTAL_MARGIN*unit_loss),
                (basis-used)/(margin_unit+unit_loss),
                q.ask_size if d==1 else q.bid_size,q.spec.base_maximum)
        if not math.isfinite(qty) or qty<=0:return
        step=Decimal(str(q.spec.base_step))
        qty=float((Decimal(str(qty))/step).to_integral_value(rounding=ROUND_DOWN)*step)
        if qty<q.spec.base_minimum or qty*entry<1:return
        fee=qty*entry*r.fee
        p=dict(symbol=q.symbol,side=pending["side"],direction=d,entry=entry,stop=stop,target=target,
               qty=qty,margin=qty*margin_unit,entry_fee=fee,opened=int(now),risk=qty*unit_loss,
               contract=asdict(q.spec),modeled_fee=r.fee,chart_mode=pending.get("chart_mode","baseline"))
        # Spread can be wider than the planned stop distance; don't enter in that case.
        raw=q.bid if d==1 else q.ask
        if (raw<=stop if d==1 else raw>=stop):return
        s["balance"]-=fee;s["day_pnl"]-=fee
        self.positions[q.symbol]=p;self.marks[q.symbol]=asdict(q)
        self._sync_primary()
        self._position_event(q.symbol,f"Paper {p['side']} opened; planned loss {p['risk']:.2f} USDT.",now)

    def _position_event(self,symbol,message,now):
        self.event(f"{message} [{symbol}]",int(now))
        self.s["events"][-1]["symbol"]=symbol

    def _close_portfolio(self,q,now,p,reason):
        size=q.bid_size if p["direction"]==1 else q.ask_size
        if size<p["qty"]:
            if not p.get("exit_requested"):
                self._position_event(q.symbol,"Paper exit triggered but insufficient displayed liquidity; awaiting full-size quote.",now)
            p["exit_requested"]=reason
            if not self.s["paused"] or self.s["pending"]:self.pause(True)
            return
        s=self.s
        raw=q.bid if p["direction"]==1 else q.ask
        fill=raw*(1-p["direction"]*self.r.slippage)
        fee=p["qty"]*fill*self.r.fee
        change=p["direction"]*p["qty"]*(fill-p["entry"])-fee
        net=change-p["entry_fee"]
        s["balance"]+=change;s["day_pnl"]+=change
        s["trades"].append(dict(symbol=q.symbol,side=p["side"],entry=p["entry"],exit=fill,
            qty=p["qty"],opened=p["opened"],closed=int(now),pnl=net,fees=fee+p["entry_fee"],
            reason=reason+" · live quote",balance=s["balance"],chart_mode=p.get("chart_mode","baseline")))
        self.positions.pop(q.symbol);self.marks.pop(q.symbol,None);self._sync_primary()
        self._position_event(q.symbol,f"Paper position closed: {reason}, net {net:+.2f} USDT.",now)

    def on_quote(self,q,now,entries_ready):
        if not self.multi:
            return super().on_quote(q,now,entries_ready)
        if not isinstance(q,MexcQuote) or not q.fresh(now):return False
        s=self.s; p=self.positions.get(q.symbol); pending=s["pending"]
        if not p and (not pending or pending["symbol"]!=q.symbol):return False
        if q.time_ms/1000 < (p["opened"] if p else pending["queued_at"]):return False
        old=self.marks.get(q.symbol)
        if old and old["time_ms"]>=q.time_ms:return False
        if p and p["contract"]!=asdict(q.spec):
            self.pause(True);return False
        self.roll_day(now)
        if p:
            self.marks[q.symbol]=asdict(q);self._sync_primary()
        if self.floor_reached(self.equity()):
            self.halt_account(int(now))
        if not p:
            s["pending"]=None
            if (entries_ready and self.allowed(now) and pending["time"]==int(now)//300*300-300
                    and now-pending["queued_at"]<=QUOTE_AGE and q.spread<=MAX_SPREAD):
                self._open_portfolio(q,now,pending)
            p=self.positions.get(q.symbol)
        if self.floor_reached(self.equity()):
            self.halt_account(int(now))
        if self._daily_room()<=0 and not s["paused"]:
            self.pause(True);self.event("Combined paper daily loss cutoff; entries paused.",int(now))
        if p:
            raw=q.bid if p["direction"]==1 else q.ask
            stop=raw<=p["stop"] if p["direction"]==1 else raw>=p["stop"]
            target=raw>=p["target"] if p["direction"]==1 else raw<=p["target"]
            reason=p.get("exit_requested") or ("Stop loss" if stop else "Take profit" if target else None)
            if reason:self._close_portfolio(q,now,p,reason)
        if self.floor_reached(self.equity()):
            self.halt_account(int(now))
        self._record_equity(now)
        return True

    def status(self):
        data=super().status()
        ps=self.open_positions()
        used=sum(p["margin"] for p in ps)
        stats={}
        for mode in CHART_MODES:
            trades=[t for t in self.s["trades"] if t.get("chart_mode","baseline")==mode]
            wins=sum(t["pnl"]>0 for t in trades)
            stats[mode]={"trades":len(trades),"net_pnl":sum(t["pnl"] for t in trades),
                         "win_rate":wins/len(trades)*100 if trades else None}
        data["chart_test"]={"mode":self.chart_mode,"performance":stats}
        data["portfolio"]={"manual_close_enabled":True,"max_positions":self.s["portfolio_limit"],"positions":ps,"used_margin":used,
                           "available_margin_estimate":max(0,min(self.s["balance"],self.equity())-used),
                           "reserved_risk":self.reserved_risk() if self.multi else sum(p["risk"] for p in ps),
                           "margin_per_position":MARGIN_PER_POSITION if self.multi else self.r.margin_fraction,
                           "total_margin_fraction":TOTAL_MARGIN if self.multi else self.r.margin_fraction,
                           "total_risk_fraction":TOTAL_RISK if self.multi else self.r.risk_fraction}
        return data


def request_paper_close(engine, active_id, body, now):
    """Shared local API validation for both server entrypoints (under lock)."""
    if not isinstance(body,dict) or set(body)!={"expected_id","positions","all_positions"}:
        raise AccountError("Invalid paper close fields.")
    if body["expected_id"]!=active_id:
        raise AccountError("Active account changed. Refresh and confirm again.",409)
    if not isinstance(engine,MexcPortfolioEngine):
        raise AccountError("Manual paper close is available only in MEXC smart mode.",409)
    try:
        count=engine.request_close(body["positions"],body["all_positions"],now)
    except ValueError as exc:
        raise AccountError(str(exc),409) from exc
    return {"ok":True,"mode":"PAPER","requested":count,"filled":False}


class MexcPortfolioRunner(MexcSmartRunner):
    """Keep the upstream scan and single-position behavior; rotate quote checks
    across every held market and the single queued candidate in portfolio mode.
    """
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.attempted_quotes={}
        self._reset_chart_counts()

    def _reset_chart_counts(self):
        self.chart_seen={}
        self.chart_counts={"evaluated":0,"baseline_long":0,"baseline_short":0,
                           "smc_long":0,"smc_short":0,"blocked":0}

    def reset(self):
        super().reset()
        self.attempted_quotes.clear()
        self._reset_chart_counts()

    def invalidate_chart_rows(self):
        # Keep warmed candle histories; discard rows evaluated under old settings.
        self.rows.clear()
        self._reset_chart_counts()

    def _chart_analysis(self,e,symbol,history,f,checks,meta,fresh,now):
        if not f:return f,checks,meta
        chart=analyze_chart(history,f,e.r.reward_risk)
        chart["mode"]=e.chart_mode
        stamp=history[-1]["time"]
        # Count unique fresh symbol/candle observations, not fills or profits.
        if fresh and stamp==int(now)//300*300-300 and stamp>self.chart_seen.get(symbol,0):
            self.chart_seen[symbol]=stamp
            if len(self.chart_seen)>4096:
                oldest=min(self.chart_seen,key=self.chart_seen.get)
                self.chart_seen.pop(oldest,None)
            self.chart_counts["evaluated"]+=1
            for key,signal in (("baseline",chart["baseline_signal"]),("smc",chart["experimental_signal"])):
                if signal in ("LONG","SHORT"):self.chart_counts[key+"_"+signal.lower()]+=1
            if chart["baseline_signal"] in ("LONG","SHORT") and chart["experimental_signal"]=="HOLD":
                self.chart_counts["blocked"]+=1
        meta={**meta,"chart_research":chart}
        if e.chart_mode=="smc":
            return {**f,"side":chart["experimental_signal"]},checks+chart["checks"],meta
        return f,checks,meta

    def _marks_ready(self,e,now):
        return all(symbol in e.marks and self.last_quote_ms.get(symbol)==e.marks[symbol]["time_ms"]
                   and -2<=now-e.marks[symbol]["time_ms"]/1000<=QUOTE_AGE
                   for symbol in e.positions)

    def _valid_candidate(self,e,row,now):
        chart=row.get("analysis",{}).get("timeframes",{}).get("chart_research")
        if chart and (chart["mode"]!=e.chart_mode or self.rows.get(row["symbol"]) is not row):return False
        if e.chart_mode=="smc" and not chart:return False
        return (not e.multi or (row["symbol"] not in e.positions and self._marks_ready(e,now))) and super()._valid_candidate(e,row,now)

    def _candidate(self,e,now):
        if e.multi and not self._marks_ready(e,now):return None
        return super()._candidate(e,now)

    def error(self,now=None):
        e=self.get_engine()
        if not e.multi:return super().error(now)
        now=self.clock() if now is None else now
        if not self.connected or self.last_depth_success is None or not 0<=now-self.last_depth_success<=QUOTE_AGE:
            return self.ws_error or "Waiting for portfolio quote polling."
        if not self._marks_ready(e,now):
            return "One or more paper position quotes unavailable or stale; entries paused."
        if any(p.get("exit_requested") for p in e.positions.values()):
            return "Paper portfolio exit requested; awaiting a valid quote and sufficient displayed liquidity."
        if not self.scan_ready(now):return self.scan_error or "Waiting for automatic perpetual candle scan."
        if e._daily_room()<=0:return "Combined paper daily loss cutoff; entries paused."
        return None

    def _poll_once(self):
        with self.lock:
            e=self.get_engine()
            if not e.multi or not (e.positions or e.s["pending"]):
                multi_active=False
            else:
                multi_active=True
                now=self.clock()
                if now<self.depth_backoff_until:return max(QUOTE_INTERVAL,self.depth_backoff_until-now)
                if e.s["pending"] and now-e.s["pending"]["queued_at"]>QUOTE_AGE:
                    self._pause(e,"Portfolio candidate quote expired; entries paused.",now)
                active=set(e.positions)
                if e.s["pending"]:active.add(e.s["pending"]["symbol"])
                if active:
                    symbol=min(active,key=lambda x:(self.attempted_quotes.get(x,-1),x not in e.positions,x))
                    self.attempted_quotes={k:v for k,v in self.attempted_quotes.items() if k in active}
                    self.attempted_quotes[symbol]=now
                    spec=self.contracts.get(symbol)
                    if symbol in e.positions:
                        saved=Contract(**e.positions[symbol]["contract"])
                        if spec is not None and spec!=saved:
                            self._connection(False,"MEXC contract metadata changed; paper position requires review.")
                            return QUOTE_INTERVAL
                        spec=saved
                    if spec is None:
                        self._connection(False,"MEXC contract metadata unavailable; paper entries paused.")
                        return QUOTE_INTERVAL
                    self.quote_checks+=1;start=now
                else:multi_active=False
        if not multi_active:return super()._poll_once()
        try:
            q=self.market.quote(symbol,spec)
            if not isinstance(q,MexcQuote) or q.symbol!=symbol or q.spec!=spec or not q.fresh(self.clock()):
                raise ValueError("Invalid portfolio depth snapshot.")
        except Exception as exc:
            with self.lock:
                if self.get_engine() is not e:return QUOTE_INTERVAL
                if isinstance(exc,HTTPError) and exc.code in (401,403,429,451):
                    self.depth_backoff_until=self.clock()+60
                self._depth_fault(e,exc,self.clock())
                return max(QUOTE_INTERVAL,self.depth_backoff_until-self.clock())
        with self.lock:
            if self.get_engine() is not e or not e.multi:return QUOTE_INTERVAL
            now=self.clock()
            self.last_depth_success=now;self.last_depth_latency=max(0,now-start)
            self._connection(True)
            if q.time_ms>self.last_quote_ms.get(symbol,0):
                if symbol in e.positions:self.exit_checks+=1
                ready=self.scan_ready(now) and self._marks_ready(e,now)
                if e.on_quote(q,now,ready):
                    self.last_quote_ms[symbol]=q.time_ms
                    self.save()
            if not self._marks_ready(e,now):
                self._pause(e,"Portfolio position quote stale; new paper entries paused.",now)
            if e.s["pending"] and now-e.s["pending"]["queued_at"]>QUOTE_AGE:
                self._pause(e,"Portfolio candidate quote expired; entries paused.",now)
        return QUOTE_INTERVAL

    def status(self,now=None):
        data=super().status(now)
        data["chart_counts"]=dict(self.chart_counts)
        e=self.get_engine()
        if not e.multi:return data
        now=self.clock() if now is None else now
        rows={}
        for symbol,p in e.positions.items():
            q=e.marks.get(symbol)
            rows[symbol]={"quote":q,"quote_fresh":bool(self.connected and q and
                self.last_quote_ms.get(symbol)==q["time_ms"] and -2<=now-q["time_ms"]/1000<=QUOTE_AGE),
                "position_pnl":e._exit_value(p,e._raw(p))-p["entry_fee"]}
        data["smart_scan"].update(position_quotes=rows,quote_fresh=bool(rows) and all(x["quote_fresh"] for x in rows.values()),
                                  quote_transport="MEXC order book · rotating REST polling")
        return data
