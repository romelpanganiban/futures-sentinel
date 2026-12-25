"""Opt-in closed-5m entry research. No orders, network or look-ahead.

The existing 15m structure and target-room gates remain mandatory. A fresh
5m gap must be tapped from the trend side and rejected on the latest closed
bar; sweeps and order blocks are evidence only, not entry gates.
"""
import math
from chart_research import market_structure

GAP_LOOKBACK = 24
MIN_GAP_ATR = .10
MAX_ENTRY_DISTANCE_ATR = .50
REQUIRED_NAMES = ("15m structure bias", "5m FVG retest", "15m opposing level room",
                  "5m directional close")


def gap_retest(history, atr):
    """Three-bar FVG, then a subsequent partial retest and rejection.

    A touch of the far edge after formation invalidates the gap. Do not
    accept a formation candle, an old retest, or a chased entry.
    """
    result = {"long": None, "short": None}
    bar, prev = history[-1], history[-2]
    for i in range(max(2, len(history)-GAP_LOOKBACK-1), len(history)-1):
        a, c = history[i-2], history[i]
        if c["low"] > a["high"]:
            side, lower, upper = "long", a["high"], c["low"]
        elif c["high"] < a["low"]:
            side, lower, upper = "short", c["high"], a["low"]
        else:
            continue
        if upper-lower < MIN_GAP_ATR*atr:
            continue
        after = history[i+1:]
        if any(b["low"] <= lower if side=="long" else b["high"] >= upper for b in after):
            continue
        if side=="long":
            retest = prev["close"] >= upper and bar["low"] <= upper < bar["close"]
            distance = bar["close"]-upper
        else:
            retest = prev["close"] <= lower and bar["high"] >= lower > bar["close"]
            distance = lower-bar["close"]
        if not retest or not 0 <= distance <= MAX_ENTRY_DISTANCE_ATR*atr:
            continue
        zone = dict(lower=lower, upper=upper, formed=c["time"]+300,
                    retest_time=bar["time"]+300, distance=distance, near=True, retested=True)
        existing = result[side]
        if existing is None or (distance, -zone["formed"]) < (existing["distance"], -existing["formed"]):
            result[side] = zone
    return result


def context_5m(history, atr):
    """Supporting evidence only: closed 5m swing sweep and active order block."""
    h = history[-48:]
    structure = market_structure(h, period=300)
    sweeps, blocks = {"long": None, "short": None}, {"long": None, "short": None}
    for side, levels in (("long",structure["lows"]),("short",structure["highs"])):
        for i in range(len(h)-1,max(-1,len(h)-9),-1):
            b=h[i]
            prior=[p for p in levels if p["confirmed"]<=b["time"]]
            if not prior: continue
            level=prior[-1]["price"]
            swept=(b["low"]<level-.05*atr and b["close"]>level if side=="long"
                   else b["high"]>level+.05*atr and b["close"]<level)
            if not swept: continue
            if any(x["close"]<=level if side=="long" else x["close"]>=level for x in h[i+1:]):
                continue
            sweeps[side] = dict(level=level,time=b["time"],extreme=b["low"] if side=="long" else b["high"])
            break
    br=structure["last_break"]
    if br and h[-1]["time"]+300-br["time"]<=12*300:
        side=br["side"].lower()
        prior=[b for b in h if b["time"]+300<br["time"]][-4:]
        source=next((b for b in reversed(prior) if
                     (b["close"]<b["open"] if side=="long" else b["close"]>b["open"])),None)
        if source:
            lower,upper=source["low"],source["high"]
            after=[b for b in h if b["time"]>=br["time"]]
            if not any(b["low"]<=lower if side=="long" else b["high"]>=upper for b in after):
                distance=max(lower-h[-1]["close"],h[-1]["close"]-upper,0)
                blocks[side]=dict(lower=lower,upper=upper,formed=br["time"],
                                  distance=distance,near=distance<=.5*atr)
    return sweeps,blocks


def analyze_flexible(history, chart):
    result = dict(ready=False, signal="HOLD", gaps={"long":None,"short":None},
                  sweeps={"long":None,"short":None}, blocks={"long":None,"short":None},
                  checks=[dict(name=name,long=False,short=False) for name in REQUIRED_NAMES],
                  supporting=[])
    if not chart.get("ready") or len(history)<48 or any(
            b["time"]-a["time"]!=300 for a,b in zip(history[-48:],history[-47:])):
        return result
    h=history[-48:]
    tr=[max(c["high"]-c["low"],abs(c["high"]-p["close"]),abs(c["low"]-p["close"]))
        for p,c in zip(h[:-1],h[1:])]
    atr=sum(tr[-14:])/14
    if not math.isfinite(atr) or atr<=0: return result
    gaps=gap_retest(h,atr)
    sweeps,blocks=context_5m(h,atr)
    prev,bar = h[-2:]
    checks=[chart["checks"][0],
            dict(name=REQUIRED_NAMES[1],long=bool(gaps["long"]),short=bool(gaps["short"])),
            chart["checks"][2],
            dict(name=REQUIRED_NAMES[3],long=bar["close"]>max(bar["open"],prev["close"]),
                 short=bar["close"]<min(bar["open"],prev["close"]))]
    supporting=[dict(name="5m liquidity sweep",long=bool(sweeps["long"]),short=bool(sweeps["short"])),
                dict(name="5m order block nearby",long=bool(blocks["long"] and blocks["long"]["near"]),
                     short=bool(blocks["short"] and blocks["short"]["near"]))]
    side="LONG" if all(c["long"] for c in checks) else "SHORT" if all(c["short"] for c in checks) else "HOLD"
    return dict(ready=True, signal=side, gaps=gaps, sweeps=sweeps, blocks=blocks,
                checks=checks, supporting=supporting, atr_5m=atr)
