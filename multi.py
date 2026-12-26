"""Experimental 1h/15m/5m spot-proxy paper strategy; no live execution.

Every higher-timeframe price bar is built from already closed, contiguous 5m
bars. The original 15m setup thresholds and paper risk model are reused.
"""
from engine import PaperEngine, Rules, analyze_features, ema


def aggregate(history, period):
    if period not in (900,1800,3600,14400):
        raise ValueError("Aggregate period must be 15m, 30m, 1h or 4h")
    groups={}
    for bar in history:
        bucket=bar["time"]//period*period
        groups.setdefault(bucket,[]).append(bar)
    output=[]
    for start, bars in sorted(groups.items()):
        expected=list(range(start,start+period,300))
        if [b["time"] for b in bars]!=expected:
            continue # No partial or missing-data aggregate.
        output.append({"time":start,"open":bars[0]["open"],
            "high":max(b["high"] for b in bars),"low":min(b["low"] for b in bars),
            "close":bars[-1]["close"],"volume":sum(b["volume"] for b in bars)})
    return output


class MultiTimeframeEngine(PaperEngine):
    strategy_id="multi"
    bar_seconds=300
    history_limit=900

    def __init__(self,rules=Rules(),state=None):
        super().__init__(rules,state)
        self.s.setdefault("multi_consumed_setup",None)

    def warmup_reason(self,meta):
        if meta.get("gap"):
            return "Multi-timeframe history has gaps; no signal until contiguous history is available."
        return (f"Multi-timeframe warm-up: 1h {meta.get('hour_bars',0)}/32, "
                f"15m {meta.get('setup_bars',0)}/32, 5m {meta.get('entry_bars',0)}/32 complete candles.")

    def candidate_accepted(self,f):
        self.s["multi_consumed_setup"]=f["setup_time"]

    def analyze(self):
        h5=self.s["history"]
        h15=aggregate(h5,900)[-240:]
        h60=aggregate(h5,3600)[-240:]
        meta={"hour_bars":len(h60),"setup_bars":len(h15),"entry_bars":len(h5)}
        if min(len(h5),len(h15),len(h60))<32:
            return None,[],meta
        # Reject gaps in the lookback rather than silently mixing disconnected series.
        for history, seconds in ((h5,300),(h15,900),(h60,3600)):
            if any(b["time"]-a["time"]!=seconds for a,b in zip(history,history[1:])):
                meta["gap"]=True
                return None,[],meta
        setup,checks=analyze_features(h15)
        entry,_=analyze_features(h5[-240:])
        hclose=[b["close"] for b in h60]
        hfast,hslow=ema(hclose,9),ema(hclose,21)
        direction="LONG" if hfast>hslow else "SHORT" if hfast<hslow else "HOLD"
        setup_time=h15[-1]["time"]
        # A setup is valid only until the following 15m candle closes.
        valid_setup=h5[-1]["time"]+300 < setup_time+1800
        available=valid_setup and setup_time!=self.s["multi_consumed_setup"]
        meta.update(hour={"time":h60[-1]["time"],"trend":direction,"ema9":hfast,"ema21":hslow},
                    setup={"time":setup_time,**setup},
                    entry={"time":h5[-1]["time"],**entry},
                    setup_available=available)
        checks=[
            {"name":"1h trend · EMA 9 vs EMA 21","long":direction=="LONG","short":direction=="SHORT"},
            *[dict(c,name="15m "+c["name"]) if not c["name"].startswith("RSI")
              else dict(c,name="RSI · 15m long (48,72), short (28,52)") for c in checks],
            {"name":"5m price vs EMA 9","long":entry["price"]>entry["ema9"],"short":entry["price"]<entry["ema9"]},
            {"name":"5m RSI · long (48,72), short (28,52)","long":48<entry["rsi"]<72,"short":28<entry["rsi"]<52},
            {"name":"15m setup is fresh and unused","long":available,"short":available},
        ]
        side="LONG" if all(x["long"] for x in checks) else "SHORT" if all(x["short"] for x in checks) else "HOLD"
        # Risk uses 15m ATR as in the baseline; price for next-bar gap check is the recent 5m close.
        f={**setup,"side":side,"price":entry["price"],"setup_time":setup_time,"setup_price":setup["price"],
            "rsi_5m":entry["rsi"],"ema9_1h":hfast,"ema21_1h":hslow}
        return f, checks, meta
