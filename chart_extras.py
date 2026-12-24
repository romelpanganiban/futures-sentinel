"""Closed-candle experimental liquidity sweep and order block heuristics.

These price-action definitions are not evidence of institutional order flow.
They only use confirmed 15m swings, completed 15m bars and subsequent closed 5m
bars. This module does not modify the original twelve-check strategy.
"""
from multi import aggregate
from chart_research import market_structure

LOOKBACK = 48
SWEEP_BARS = 8
BLOCK_BARS = 12
EXTRA_NAMES = ("15m liquidity sweep", "15m active order block proximity")


def extra_analysis(history, features):
    result = {"ready": False, "sweeps": {"long": None, "short": None},
              "blocks": {"long": None, "short": None},
              "checks": [{"name": n, "long": False, "short": False} for n in EXTRA_NAMES]}
    if not features or not history or not features.get("atr",0)>0:
        return result
    h = history[-(LOOKBACK*3+6):]
    if any(b["time"]-a["time"]!=300 for a,b in zip(h,h[1:])):
        return result
    bars = aggregate(h,900)[-LOOKBACK:]
    if len(bars)<32 or any(b["time"]-a["time"]!=900 for a,b in zip(bars,bars[1:])):
        return result
    atr, price = features["atr"], h[-1]["close"]
    structure = market_structure(bars)
    result["ready"] = True
    # A bullish sweep pierces a swing low and closes back above it; bearish
    # is the inverse. The swing must have been confirmed before the sweep
    # bar opens, and no later closed 5m price may break back through it.
    for side, levels in (("long",structure["lows"]),("short",structure["highs"])):
        for b in reversed(bars[-SWEEP_BARS:]):
            prior = [p for p in levels if p["confirmed"]<=b["time"]]
            if not prior:
                continue
            level = prior[-1]["price"]
            swept = (b["low"]<level-.05*atr and b["close"]>level if side=="long"
                     else b["high"]>level+.05*atr and b["close"]<level)
            if not swept:
                continue
            after = [x for x in h if x["time"]>=b["time"]+900]
            if any(x["close"]<=level if side=="long" else x["close"]>=level for x in after):
                continue
            result["sweeps"][side] = {"level":level,"time":b["time"],"extreme":b["low"] if side=="long" else b["high"],
                                       "confirmed":b["time"]+900}
            break
    # Last opposing candle among four candles before the most recent
    # confirmed break. Full wick range is a reproducible zone definition.
    br = structure["last_break"]
    if br and bars[-1]["time"]+900-br["time"]<=BLOCK_BARS*900:
        side = br["side"].lower()
        prior = [b for b in bars if b["time"]+900<br["time"]][-4:]
        source = next((b for b in reversed(prior) if
                       (b["close"]<b["open"] if side=="long" else b["close"]>b["open"])),None)
        if source:
            lower,upper=source["low"],source["high"]
            after=[x for x in h if x["time"]>=br["time"]]
            if not any(x["low"]<=lower if side=="long" else x["high"]>=upper for x in after):
                distance=max(lower-price,price-upper,0)
                result["blocks"][side]={"lower":lower,"upper":upper,"time":source["time"],
                    "formed":br["time"],"distance":distance,"near":distance<=.5*atr,
                    "retested":any(x["low"]<=upper and x["high"]>=lower for x in after)}
    for side in ("long","short"):
        result["checks"][0][side]=result["sweeps"][side] is not None
        result["checks"][1][side]=bool(result["blocks"][side] and result["blocks"][side]["near"])
    return result
