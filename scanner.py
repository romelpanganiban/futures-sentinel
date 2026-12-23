"""Opt-in multi-market paper watchlist: one wallet, one position, no live orders."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import re
from engine import PaperEngine, day_at
from multi import MultiTimeframeEngine
from market import describe_feed_error, valid_feed_symbol

MAX_WATCHLIST=10

def validate_watchlist(symbols,feed="coins"):
    if not isinstance(symbols,list) or not 1<=len(symbols)<=MAX_WATCHLIST:
        raise ValueError("Enter 1–10 unique market symbols.")
    if any(not valid_feed_symbol(feed,x) for x in symbols):
        raise ValueError("Use symbols such as BTC_PERP, ETH_PERP." if feed=="hyperliquid" else "Use symbols such as BTC_USDT, ETH_USDT.")
    if len(set(symbols))!=len(symbols):raise ValueError("Remove duplicate symbols.")
    return list(symbols)

class WatchlistMixin:
    scanner_enabled=True
    symbol_feed="coins"
    default_watchlist=("BTC_USDT",)

    def __init__(self,rules=None,state=None):
        if rules is None:
            from engine import Rules
            rules=Rules()
        super().__init__(rules,state)
        self.s.setdefault("watchlist",list(self.default_watchlist))
        self.s.setdefault("markets",{})
        self.s.setdefault("focus_symbol",self.s["watchlist"][0])
        self.s.setdefault("scan_rows",[])
        validate_watchlist(self.s["watchlist"],self.symbol_feed)
        for symbol in self.s["watchlist"]:
            self.s["markets"].setdefault(symbol,{"history":[],"consumed":None})
        if any(p and p.get("symbol") not in self.s["watchlist"] for p in (self.s["position"],self.s["pending"])):
            raise ValueError("Saved watchlist position has no valid market; review state.")

    def configure_watchlist(self,symbols):
        if not self.s["paused"] or self.s["position"] or self.s["pending"]:
            raise ValueError("Pause entries and wait until flat before editing the watchlist.")
        symbols=validate_watchlist(symbols,self.symbol_feed)
        self.s["markets"]={x:self.s["markets"].get(x,{"history":[],"consumed":None}) for x in symbols}
        self.s["watchlist"]=symbols
        self.s["scan_rows"]=[]
        self.focus(symbols[0])
        self.event("Watchlist saved; entries remain paused.")

    def focus(self,symbol):
        market=self.s["markets"][symbol]
        self.s["focus_symbol"]=symbol
        self.s["history"]=market["history"]
        self.s["last_time"]=market["history"][-1]["time"] if market["history"] else 0
        if self.strategy_id=="multi":self.s["multi_consumed_setup"]=market["consumed"]

    def _open(self,c,signal):
        if signal.get("symbol")!=self.s["focus_symbol"]:
            raise ValueError("Pending paper order belongs to another market.")
        super()._open(c,signal)
        if self.s["position"]:self.s["position"]["symbol"]=signal["symbol"]

    def _close(self,c,raw,reason):
        symbol=self.s["position"]["symbol"]
        if symbol!=self.s["focus_symbol"]:raise ValueError("Position belongs to another market.")
        super()._close(c,raw,reason)
        self.s["trades"][-1]["symbol"]=symbol

    def status(self):
        result=super().status()
        symbol=self.s["focus_symbol"]
        market=self.s["markets"][symbol]
        latest=market.get("analysis")
        result.update(scanner_enabled=True,watchlist=self.s["watchlist"],scan_rows=self.s["scan_rows"],focus_symbol=symbol)
        # Do not send ten large historical series to the phone on every refresh.
        result.pop("markets",None)
        # A read-only view for each selected market, never changes execution focus.
        rows={r["symbol"]:r for r in self.s["scan_rows"]}
        result["market_details"]={}
        for name in self.s["watchlist"]:
            m=self.s["markets"][name]; row=rows.get(name,{})
            healthy=bool(row and not row.get("error"))
            result["market_details"][name]={"latest":m.get("analysis") if healthy else None,
                "candle":m["history"][-1] if healthy and m["history"] else None,
                "error":row.get("error"),"signal":row.get("signal","Waiting for candles")}
        result["history"]=market["history"]
        result["last_time"]=market["history"][-1]["time"] if market["history"] else 0
        if latest:
            result["analysis_log"]=[latest]
            result["last_signal"]=latest["signal"]
        else:
            result["analysis_log"]=[];result["last_signal"]="Waiting for candles"
        return result

class BaselineWatchlist(WatchlistMixin,PaperEngine):
    pass

class MultiWatchlist(WatchlistMixin,MultiTimeframeEngine):
    pass


class HyperliquidPaperEngine(PaperEngine):
    wallet_currency="USDC"

class HyperliquidMultiEngine(MultiTimeframeEngine):
    wallet_currency="USDC"

class HyperliquidBaselineWatchlist(BaselineWatchlist):
    wallet_currency="USDC"
    symbol_feed="hyperliquid"
    default_watchlist=("STRK_PERP","INIT_PERP","ZEC_PERP")

class HyperliquidMultiWatchlist(MultiWatchlist):
    wallet_currency="USDC"
    symbol_feed="hyperliquid"
    default_watchlist=("STRK_PERP","INIT_PERP","ZEC_PERP")

def select_engine(feed,strategy,scanner):
    if feed=="hyperliquid":
        if scanner:return HyperliquidMultiWatchlist if strategy=="multi" else HyperliquidBaselineWatchlist
        return HyperliquidMultiEngine if strategy=="multi" else HyperliquidPaperEngine
    if scanner:return MultiWatchlist if strategy=="multi" else BaselineWatchlist
    return MultiTimeframeEngine if strategy=="multi" else PaperEngine


def _validated_fetch(fetch,symbol,last,now,seconds):
    expected=now//seconds*seconds-seconds
    bars=fetch(symbol,last,now)
    if any(not c.valid() or c.time%seconds or c.time>expected for c in bars):
        raise ValueError("Invalid or incomplete market candles")
    if bars and (bars[-1].time!=expected or any(b.time-a.time!=seconds for a,b in zip(bars,bars[1:]))
                 or (last and bars[0].time!=last+seconds)):
        raise ValueError("Stale or missing market candles")
    if not bars and last!=expected:raise ValueError("No fresh completed candle")
    return bars


def poll_watchlist(engine,fetch,now,review=None):
    """Fetch bounded parallel requests; only a fresh, fully passing symbol may enter.

    The active position is processed only with its own candles, before searching
    for a new entry. Missed candles cannot open a new position. Healthy symbols
    remain usable when an unrelated market fails; an active-market outage pauses.
    """
    s=engine.s; seconds=engine.bar_seconds; markets=s["markets"]; symbols=s["watchlist"]
    held=s["position"] or s["pending"]
    held_symbol=held["symbol"] if held else None
    lasts={x:m["history"][-1]["time"] if m["history"] else 0 for x,m in markets.items()}
    bars_by={};errors={}
    with ThreadPoolExecutor(max_workers=min(5,len(symbols))) as pool:
        futures={x:pool.submit(_validated_fetch,fetch,x,lasts[x],now,seconds) for x in symbols}
        for x,future in futures.items():
            try:bars_by[x]=future.result()
            except Exception as exc:errors[x]=describe_feed_error(exc)
    fatal=not bars_by or (held_symbol in errors)
    if fatal:engine.pause(True)
    processed=0
    trade_count_before=len(s["trades"])
    # Update open exposure or a queued candidate before changing the display focus.
    if held_symbol in bars_by:
        engine.focus(held_symbol)
        bars=bars_by[held_symbol]
        for c in bars:
            engine.process(c,allow_entries=bool(lasts[held_symbol] and len(bars)==1 and not fatal),queue_entries=False)
        processed+=len(bars)
        if engine.strategy_id=="multi":markets[held_symbol]["consumed"]=s.get("multi_consumed_setup")
    elif held_symbol:
        engine.focus(held_symbol)
    # Independent, bounded history per market. No per-market wallet or orders.
    candidates=[];rows=[]
    market_class=MultiTimeframeEngine if engine.strategy_id=="multi" else PaperEngine
    for symbol in symbols:
        market=markets[symbol]
        if symbol in errors:
            rows.append({"symbol":symbol,"signal":"Unavailable","error":errors[symbol]})
            continue
        bars=bars_by[symbol]
        market["history"]=(market["history"]+[asdict(c) for c in bars])[-engine.history_limit:]
        if symbol!=held_symbol:processed+=len(bars)
        analyzer=market_class(engine.r)
        analyzer.s["history"]=market["history"]
        if engine.strategy_id=="multi":analyzer.s["multi_consumed_setup"]=market["consumed"]
        f,checks,meta=analyzer.analyze()
        stamp=market["history"][-1]["time"]
        signal=f["side"] if f else "Warm-up"
        passes=max((sum(x[side] for x in checks) for side in ("long","short")),default=0)
        fresh=bool(lasts[symbol] and len(bars)==1)
        reason=analyzer.warmup_reason(meta) if not f else ("All entry filters pass." if signal!="HOLD" else "One or more entry filters are not met.")
        if not fresh and f and signal!="HOLD":reason="Candidate on warm-up/catch-up or previously evaluated candle; no new entry."
        market["analysis"]={"time":stamp,"signal":signal,"price":market["history"][-1]["close"],"indicators":f,"checks":checks,"reason":reason,"entry_eligible":fresh,"timeframes":meta}
        rows.append({"symbol":symbol,"signal":signal,"passes":passes,"total":len(checks),"price":market["history"][-1]["close"],"rsi":f["rsi"] if f else None,"time":stamp,"fresh":fresh,"reason":reason})
        if fresh and f and signal in ("LONG","SHORT"):
            candidates.append((symbol,f,stamp))
    s["scan_rows"]=rows
    # Maintain the shared UTC day/equity ledger even when flat. No replay trades.
    if not held and bars_by:
        fresh_symbols=[x for x in symbols if bars_by.get(x)]
        if fresh_symbols:
            x=fresh_symbols[0]; c=bars_by[x][-1]
            # Focus only on the chosen market; its history already includes c.
            if day_at(c.time)!=s["day"]:
                s.update(day=day_at(c.time),day_start=max(0,s["balance"]),day_pnl=0)
            if engine.floor_reached(s["balance"]):engine.halt_account(c.time)
            if not s["equity_curve"] or s["equity_curve"][-1]["time"]<c.time:
                eq=s["balance"]
                s["peak"]=max(s["peak"],eq)
                s["max_drawdown"]=max(s["max_drawdown"],(s["peak"]-eq)/max(s["peak"],.01))
                s["equity_curve"]=(s["equity_curve"]+[{"time":c.time,"value":eq}])[-500:]
    # Volume ratio is a transparent tie-break heuristic, not a proven predictor.
    if (not fatal and not s["paused"] and not s["account_halted"] and not s["position"] and not s["pending"]
        and s["balance"]>0 and s["day_pnl"]>-s["day_start"]*engine.r.daily_loss_fraction):
        # After a close, prefer another still-qualifying market over immediately
        # re-entering the just-closed symbol. Never revive an old candidate.
        just_closed=held_symbol if len(s["trades"])>trade_count_before else None
        candidates.sort(key=lambda item:(item[0]==just_closed,-item[1]["volume_ratio"],item[0]))
        for symbol,f,stamp in candidates:
            if review is not None and not review(f):
                engine.event(f"{symbol}: AI veto; candidate skipped.",stamp)
                # Bound optional model cost: at most one review per scan.
                break
            engine.focus(symbol)
            s["pending"]={**f,"symbol":symbol,"time":stamp}
            engine.candidate_accepted(f)
            if engine.strategy_id=="multi":markets[symbol]["consumed"]=s["multi_consumed_setup"]
            engine.event(f"{symbol} {f['side']} selected from watchlist; queued for next candle.",stamp)
            break
    active=s["position"] or s["pending"]
    if active:engine.focus(active["symbol"])
    elif bars_by:engine.focus(next(x for x in symbols if x in bars_by))
    # Keep the real marked equity from the held market, even on a failed poll.
    return processed, ("Active market data unavailable; paper entries paused. Existing position awaits valid candles." if held_symbol in errors else
                       "All watchlist markets unavailable; new paper entries paused." if fatal else None)
