"""Experimental closed-candle market structure, FVG and level checks.

Definitions are explicit research heuristics, not institutional order-flow
evidence. No network I/O, order submission, future candles or look-ahead.
"""
import math
from multi import aggregate

CHART_MODES = ("baseline", "smc")
PIVOT_RIGHT = 2
STRUCTURE_BARS = 48
BREAK_MAX_BARS = 12
FVG_BARS = 12
FVG_MIN_ATR = .10
FVG_NEAR_ATR = .50


def market_structure(bars, period=900):
    """Consume complete bars chronologically. A swing can only be used
    after two right-hand bars have closed; a level breaks once on a close.
    CHoCH is an opposite confirmed break; BOS is a same-direction break.
    """
    highs, lows = [], []
    broken = set()
    last_break = None
    for i, b in enumerate(bars):
        center = i-PIVOT_RIGHT
        if center >= PIVOT_RIGHT:
            pivot = bars[center]
            peers = bars[center-PIVOT_RIGHT:center]+bars[center+1:i+1]
            for key, levels, comparison in (
                    ("high", highs, lambda x,y:x>y),
                    ("low", lows, lambda x,y:x<y)):
                if all(comparison(pivot[key], other[key]) for other in peers):
                    levels.append({"price":pivot[key],"time":pivot["time"],
                                   "confirmed":b["time"]+period})
        if i==0:continue
        for side, levels in (("LONG", highs),("SHORT", lows)):
            if not levels:continue
            level=levels[-1]
            key=(side,level["time"])
            crossed=(bars[i-1]["close"]<=level["price"]<b["close"] if side=="LONG"
                     else bars[i-1]["close"]>=level["price"]>b["close"])
            if key in broken or not crossed:continue
            broken.add(key)
            kind=("Initial break" if last_break is None else
                  "BOS" if last_break["side"]==side else "CHoCH")
            last_break={"side":side,"kind":kind,"level":level["price"],
                        "time":b["time"]+period}
    swings="NEUTRAL"
    if len(highs)>=2 and len(lows)>=2:
        dh=highs[-1]["price"]-highs[-2]["price"]
        dl=lows[-1]["price"]-lows[-2]["price"]
        swings="LONG" if dh>0 and dl>0 else "SHORT" if dh<0 and dl<0 else "NEUTRAL"
    recent=bool(last_break and bars and
                0<=bars[-1]["time"]+period-last_break["time"]<=BREAK_MAX_BARS*period)
    bias=last_break["side"] if recent else swings
    return {"bias":bias,"swing_trend":swings,"last_break":last_break,
            "highs":highs,"lows":lows}


def active_gaps(bars15,bars5,price,atr):
    """Find nearest active 15m three-candle gaps. A gap is considered fully
    crossed on any subsequent closed 5m bar touching its far edge.
    The formation candle cannot retrospectively count as a retest.
    """
    best={}
    for i in range(max(2,len(bars15)-FVG_BARS),len(bars15)):
        a,c=bars15[i-2],bars15[i]
        if c["low"]>a["high"]:
            side,lower,upper="LONG",a["high"],c["low"]
        elif c["high"]<a["low"]:
            side,lower,upper="SHORT",c["high"],a["low"]
        else:continue
        if upper-lower < FVG_MIN_ATR*atr:continue
        formed=c["time"]+900
        after=[b for b in bars5 if b["time"]>=formed]
        if any(b["low"]<=lower if side=="LONG" else b["high"]>=upper for b in after):
            continue
        distance=max(lower-price,price-upper,0)
        zone={"lower":lower,"upper":upper,"formed":formed,"distance":distance,
              "near":distance<=FVG_NEAR_ATR*atr,
              "retested":any(b["low"]<=upper and b["high"]>=lower for b in after)}
        if side not in best or (distance,-formed)<(best[side]["distance"],-best[side]["formed"]):
            best[side]=zone
    return {"long":best.get("LONG"),"short":best.get("SHORT")}


def analyze_chart(history,features,reward_risk):
    """Compare existing nine-condition signal with three extra checks.
    Only call on completed contiguous 5m candles. Any missing inputs block
    the experimental variant, but do not change the baseline signal.
    """
    side=features.get("side","HOLD") if features else "HOLD"
    names=("15m structure bias","15m active FVG proximity","15m opposing level room")
    result={"ready":False,"baseline_signal":side,"experimental_signal":"HOLD",
            "structure":None,"gaps":{"long":None,"short":None},"support":None,
            "resistance":None,"target_room":None,
            "checks":[{"name":name,"long":False,"short":False} for name in names]}
    if not features or not history:return result
    h=history[-(STRUCTURE_BARS*3+6):]
    if any(b["time"]-a["time"]!=300 for a,b in zip(h,h[1:])):return result
    h15=aggregate(h,900)[-STRUCTURE_BARS:]
    if len(h15)<32 or any(b["time"]-a["time"]!=900 for a,b in zip(h15,h15[1:])):
        return result
    price=h[-1]["close"];atr=features.get("atr")
    if (not isinstance(atr,(int,float)) or not math.isfinite(atr) or atr<=0 or
            not math.isfinite(price) or price<=0 or reward_risk not in (2,3)):
        return result
    structure=market_structure(h15)
    gaps=active_gaps(h15,h,price,atr)
    levels=[p["price"] for p in structure["highs"]+structure["lows"]]
    support=max((v for v in levels if v<=price),default=None)
    resistance=min((v for v in levels if v>=price),default=None)
    # Estimated target distance; actual quote entry/exit and fees still use engine.
    room=reward_risk*max(1.5*atr,.003*price)
    checks=[
        {"name":names[0],"long":structure["bias"]=="LONG","short":structure["bias"]=="SHORT"},
        {"name":names[1],"long":bool(gaps["long"] and gaps["long"]["near"]),
         "short":bool(gaps["short"] and gaps["short"]["near"])},
        {"name":names[2],"long":resistance is None or resistance-price>=room,
         "short":support is None or price-support>=room},
    ]
    experimental=side if side in ("LONG","SHORT") and all(c[side.lower()] for c in checks) else "HOLD"
    result.update(ready=True,experimental_signal=experimental,checks=checks,
                  structure={k:v for k,v in structure.items() if k not in ("highs","lows")},
                  support=support,resistance=resistance,target_room=room,gaps=gaps)
    return result
