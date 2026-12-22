"""Deterministic futures paper engine. All prices and fills are simulated."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import math

@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    def valid(self):
        return (isinstance(self.time, int) and self.time > 0
                and all(math.isfinite(x) for x in (self.open,self.high,self.low,self.close,self.volume))
                and min(self.open,self.high,self.low,self.close)>0 and self.volume>=0
                and self.low <= min(self.open,self.close) <= max(self.open,self.close) <= self.high)

@dataclass(frozen=True)
class Rules:
    starting_balance: float = 100.0
    risk_fraction: float = .01
    daily_loss_fraction: float = .03
    leverage: int = 2
    margin_fraction: float = .35
    fee: float = .0005
    slippage: float = .0005
    reward_risk: float = 2.0

    def __post_init__(self):
        if not (0 < self.starting_balance <= 1e6 and 0 < self.risk_fraction <= .01
                and 0 < self.daily_loss_fraction <= .03 and 1 <= self.leverage <= 2
                and 0 < self.margin_fraction <= .5 and 0 <= self.fee <= .01
                and 0 <= self.slippage <= .02 and self.reward_risk >= 1):
            raise ValueError("Risk configuration exceeds paper safety bounds.")

def day_at(t):
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()

def ema(values,n):
    value=sum(values[:n])/n
    for p in values[n:]: value += (p-value)*2/(n+1)
    return value

def analyze_features(history):
    """Same baseline entry rules, plus an explanation of every filter."""
    if len(history)<32:return None, []
    closes=[c["close"] for c in history]
    fast, slow=ema(closes,9), ema(closes,21)
    prevfast, prevslow=ema(closes[:-1],9),ema(closes[:-1],21)
    tr=[max(c["high"]-c["low"],abs(c["high"]-p["close"]),abs(c["low"]-p["close"]))
        for p,c in zip(history[:-1],history[1:])]
    atr=sum(tr[-14:])/14
    changes=[b-a for a,b in zip(closes[-15:-1],closes[-14:])]
    gain=sum(max(x,0) for x in changes); loss=sum(max(-x,0) for x in changes)
    rsi=100*gain/(gain+loss) if gain+loss else 50
    vol_avg=sum(c["volume"] for c in history[-21:-1])/20
    volume_ratio=history[-1]["volume"]/vol_avg if vol_avg else 0
    # Trend entry after price crosses its fast average, not continuous chasing.
    prior_close=closes[-2]
    conditions={
        "long_trend":fast>slow,
        "short_trend":fast<slow,
        "long_cross":prior_close<=prevfast and closes[-1]>fast,
        "short_cross":prior_close>=prevfast and closes[-1]<fast,
        "long_rsi":48<rsi<72,
        "short_rsi":28<rsi<52,
        "atr_ok":.001<=atr/closes[-1]<=.025,
        "volume_ok":volume_ratio>=.7,
    }
    long=conditions["long_trend"] and conditions["long_cross"] and conditions["long_rsi"]
    short=conditions["short_trend"] and conditions["short_cross"] and conditions["short_rsi"]
    side="LONG" if long else "SHORT" if short else "HOLD"
    if not conditions["atr_ok"] or not conditions["volume_ok"]:side="HOLD"
    result=dict(side=side,ema9=fast,ema21=slow,atr=atr,rsi=rsi,volume_ratio=volume_ratio,price=closes[-1])
    # The model-facing feature vector remains unchanged.
    checks=[
      {"name":"Trend · EMA 9 vs EMA 21","long":conditions["long_trend"],"short":conditions["short_trend"]},
      {"name":"Fresh EMA 9 price crossover","long":conditions["long_cross"],"short":conditions["short_cross"]},
      {"name":"RSI · long (48,72), short (28,52)","long":conditions["long_rsi"],"short":conditions["short_rsi"]},
      {"name":"ATR / price · 0.1–2.5%","long":conditions["atr_ok"],"short":conditions["atr_ok"]},
      {"name":"Volume · ≥0.7× prior average","long":conditions["volume_ok"],"short":conditions["volume_ok"]},
    ]
    return result, checks

def features(history):
    return analyze_features(history)[0]

class PaperEngine:
    strategy_id="baseline"
    bar_seconds=900
    history_limit=240

    def analyze(self):
        f,checks=analyze_features(self.s["history"])
        return f,checks,{}

    def candidate_accepted(self,f):
        pass

    def warmup_reason(self,meta):
        return f"Warm-up: {len(self.s['history'])}/32 candles available."

    def __init__(self,rules=Rules(),state=None):
        self.r=rules
        self.s=state or dict(balance=rules.starting_balance,position=None,pending=None,history=[],trades=[],
            equity_curve=[],events=[],last_time=0,paused=True,day="",day_start=rules.starting_balance,
            day_pnl=0,peak=rules.starting_balance,max_drawdown=0,last_signal="Waiting for candles")
        self.s.setdefault("analysis_log", [])

    def event(self,message,t=None):
        self.s["events"]=(self.s["events"]+[{"time":t or self.s["last_time"],"message":message}])[-100:]

    def pause(self,paused=True):
        self.s["paused"]=paused
        self.s["pending"]=None
        self.event("New entries paused; existing paper stops remain active." if paused else "New paper entries enabled.")

    def equity(self,price=None):
        p=self.s["position"]
        if not p:return self.s["balance"]
        price=price or self.s["history"][-1]["close"]
        return self.s["balance"]+p["direction"]*p["qty"]*(price-p["entry"])-p["qty"]*price*self.r.fee

    def _open(self,c,signal):
        r=self.r; s=self.s; direction=1 if signal["side"]=="LONG" else -1
        entry=c.open*(1+direction*r.slippage)
        # Ignore large opening gaps from the signal; never chase stale signals.
        if abs(entry-signal["price"])>2*signal["atr"]:
            self.event("Skipped opening gap.",c.time); return
        distance=max(signal["atr"]*1.5,entry*.003)
        stop=entry-direction*distance
        target=entry+direction*r.reward_risk*distance
        if min(stop,target)<=0:return
        budget=min(s["balance"]*r.risk_fraction,
                   max(0,s["day_start"]*r.daily_loss_fraction+s["day_pnl"]))
        # Budget includes estimated adverse slippage and both taker fees.
        stop_fill=stop*(1-direction*r.slippage)
        unit_loss=abs(entry-stop_fill)+(entry+stop_fill)*r.fee
        qty=min(budget/unit_loss, s["balance"]*r.margin_fraction*r.leverage/entry)
        if qty<=0 or qty*entry<1: return
        entry_fee=qty*entry*r.fee
        s["balance"]-=entry_fee
        s["day_pnl"]-=entry_fee
        s["position"]=dict(side=signal["side"],direction=direction,entry=entry,stop=stop,target=target,
            qty=qty,margin=qty*entry/r.leverage,entry_fee=entry_fee,opened=c.time,risk=qty*unit_loss)
        self.event(f"Paper {signal['side']} opened; planned loss {qty*unit_loss:.2f} USDT.",c.time)

    def _close(self,c,raw,reason):
        s=self.s;p=s["position"];r=self.r
        exit_price=raw*(1-p["direction"]*r.slippage)
        gross=p["direction"]*p["qty"]*(exit_price-p["entry"])
        fee=p["qty"]*exit_price*r.fee
        net=gross-fee-p["entry_fee"]
        s["balance"]+=gross-fee
        s["day_pnl"]+=gross-fee
        s["trades"].append(dict(side=p["side"],entry=p["entry"],exit=exit_price,qty=p["qty"],
             opened=p["opened"],closed=c.time,pnl=net,fees=fee+p["entry_fee"],reason=reason,balance=s["balance"]))
        s["position"]=None
        self.event(f"Paper position closed: {reason}, net {net:+.2f} USDT.",c.time)

    def process(self,c,review=None,allow_entries=True):
        s=self.s;r=self.r
        if not c.valid():raise ValueError("Invalid OHLCV candle")
        if c.time<=s["last_time"]:return False
        day=day_at(c.time)
        if day!=s["day"]:
            s["day"]=day;s["day_start"]=max(0,self.equity(c.open));s["day_pnl"]=0
        pending,s["pending"]=s["pending"],None
        halt=s["day_pnl"]<=-s["day_start"]*r.daily_loss_fraction or s["balance"]<=0
        had_position=s["position"] is not None
        if pending and not had_position and not halt and not s["paused"] and allow_entries:
            if c.time-pending["time"]==self.bar_seconds:self._open(c,pending)
            else:self.event("Skipped non-contiguous entry candle.",c.time)
        p=s["position"]
        if p:
            d=p["direction"]
            stop_gap=c.open<=p["stop"] if d==1 else c.open>=p["stop"]
            target_gap=c.open>=p["target"] if d==1 else c.open<=p["target"]
            stop_hit=c.low<=p["stop"] if d==1 else c.high>=p["stop"]
            target_hit=c.high>=p["target"] if d==1 else c.low<=p["target"]
            # If both levels are touched with unknown intrabar order, assume the loss first.
            if stop_gap:self._close(c,c.open,"Stop gap")
            elif target_gap:self._close(c,p["target"],"Take profit")
            elif stop_hit:self._close(c,p["stop"],"Stop loss")
            elif target_hit:self._close(c,p["target"],"Take profit")
        s["last_time"]=c.time
        s["history"]=(s["history"]+[asdict(c)])[-self.history_limit:]
        eq=self.equity(c.close)
        s["peak"]=max(s["peak"],eq)
        s["max_drawdown"]=max(s["max_drawdown"],(s["peak"]-eq)/max(s["peak"],.01))
        s["equity_curve"]=(s["equity_curve"]+[{"time":c.time,"value":eq}])[-500:]
        f,checks,meta=self.analyze()
        s["last_signal"]=f["side"] if f else "Warm-up"
        # Explain the original strategy gate order without changing any threshold.
        if not f:
            reason=self.warmup_reason(meta)
        elif s["position"]:
            reason="Existing paper position; stop and target evaluated. No additional entry."
        elif f["side"]=="HOLD":
            direction="LONG" if f["ema9"]>f["ema21"] else "SHORT" if f["ema9"]<f["ema21"] else None
            if direction:
                blocked=[check["name"] for check in checks if not check[direction.lower()]]
                reason=f"HOLD: {direction} filters not met — "+", ".join(blocked)+"."
            else:
                reason="HOLD: EMA trend is neutral."
        elif s["paused"]:
            reason="Candidate observed; new entries are paused."
        elif not allow_entries:
            reason="Candidate observed in warm-up or catch-up history; new entries disabled for this candle."
        elif s["balance"]<=0 or s["day_pnl"]<=-s["day_start"]*r.daily_loss_fraction:
            reason="Candidate blocked by balance or daily loss cutoff."
        elif review is None or review(f):
            s["pending"]={**f,"time":c.time}
            self.candidate_accepted(f)
            self.event(f"{f['side']} candidate queued for next candle.",c.time)
            reason=f"{f['side']} candidate accepted. Await next completed candle for simulated entry evaluation."
        else:
            self.event("AI review vetoed or unavailable; entry skipped.",c.time)
            reason="AI review vetoed or unavailable; entry skipped."
        s["analysis_log"]=(s["analysis_log"]+[{"time":c.time,"signal":s["last_signal"],
            "price":c.close,"indicators":f,"checks":checks,"reason":reason,"entry_eligible":allow_entries,"timeframes":meta}])[-120:]
        return True

    def status(self):
        s=self.s; n=len(s["trades"]); wins=sum(t["pnl"]>0 for t in s["trades"])
        return {**s,"equity":self.equity(),"win_rate":wins/n*100 if n else None,"trade_count":n,
                "net_pnl":self.equity()-self.r.starting_balance,
                "rules":asdict(self.r),"mode":"PAPER","live_enabled":False,
                "strategy":self.strategy_id,"bar_seconds":self.bar_seconds}
