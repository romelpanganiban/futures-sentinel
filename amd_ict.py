"""Closed-candle AMD and ICT-inspired paper-entry models.

These are price-pattern heuristics, not proof of deliberate manipulation.
All sequences end at a completed five-minute bar. No network or orders.
"""
import math

from chart_research import market_structure
from flexible_smc import gap_retest, MAX_ENTRY_DISTANCE_ATR

MODES = ("amd", "ict")
NAMES = {"amd": "AMD / accumulation, sweep, distribution",
         "ict": "ICT / liquidity, structure shift, FVG"}
AMD_GATES = ("AMD accumulation range", "AMD range sweep", "AMD expansion confirmation",
             "AMD 5m FVG retest", "AMD premium / discount")
ICT_GATES = ("ICT swing liquidity sweep", "ICT market structure shift",
             "ICT 5m FVG retest", "ICT premium / discount")
COMMON_GATES = ("15m structure bias", "15m opposing level room", "5m directional close")
OTE = "ICT OTE 62–79% (optional)"
GATE_NAMES = {"amd": (*AMD_GATES, *COMMON_GATES), "ict": (*ICT_GATES, *COMMON_GATES)}
RESEARCH_FLAGS = (*AMD_GATES, *ICT_GATES, OTE)
RANGE_BARS = 12
SWEEP_LOOKBACK = 16
DISPLACEMENT_WINDOW = 6


def _sweep_context(h, i, side, mode, atr, structure):
    """Levels must exist before the sweep opens."""
    b = h[i]
    d = 1 if side == "long" else -1
    if mode == "amd":
        prior = h[i-RANGE_BARS:i]
        high, low = max(x["high"] for x in prior), min(x["low"] for x in prior)
        if high-low > 3.0*atr:
            return None
        # Distinct contacts at each side of the range, not one outsized wick.
        if (sum(x["high"] >= high-.35*atr for x in prior) < 2 or
                sum(x["low"] <= low+.35*atr for x in prior) < 2):
            return None
        level = low if d == 1 else high
        shift = b["high"] if d == 1 else b["low"]
        accumulation = dict(low=low, high=high, start=prior[0]["time"], end=b["time"])
    else:
        def confirmed(kind):
            return [p for p in structure[kind] if p["confirmed"] <= b["time"]]
        swept = confirmed("lows" if d == 1 else "highs")
        opposite = confirmed("highs" if d == 1 else "lows")
        if not swept or not opposite:
            return None
        level, shift = swept[-1]["price"], opposite[-1]["price"]
        accumulation = None
    extreme = b["low"] if d == 1 else b["high"]
    reclaimed = d*(level-extreme) > .05*atr and d*(b["close"]-level)>0
    if mode == "amd":
        reclaimed = reclaimed and low < b["close"] < high
    if mode == "ict":
        # Require the structure-shift level still ahead at sweep close.
        reclaimed = reclaimed and d*(shift-b["close"]) > 0
    return dict(accumulation=accumulation, sweep=dict(level=level, extreme=extreme,
                time=b["time"]) if reclaimed else None, shift_level=shift)


def _setup(h, side, mode, atr, structure):
    """Best coherent sequence, never mix evidence from unrelated setups."""
    d = 1 if side == "long" else -1
    best = None
    for i in range(len(h)-1, max(RANGE_BARS-1, len(h)-SWEEP_LOOKBACK-1), -1):
        setup = _sweep_context(h, i, side, mode, atr, structure)
        if setup is None:
            continue
        setup.update(displacement=None, gap=None, dealing_range=None, premium_discount=False,
                     ote=False, entry_band=None, phase="Accumulation" if mode=="amd" else "Watching liquidity")
        sweep = setup["sweep"]
        if sweep:
            setup["phase"] = "Liquidity sweep"
            # A later breach of the sweep extreme invalidates this sequence.
            invalid = any(d*((b["low"] if d==1 else b["high"])-sweep["extreme"]) <= 0
                          for b in h[i+1:])
            if invalid:
                continue
            level = setup["shift_level"]
            for j in range(i+1, min(i+1+DISPLACEMENT_WINDOW, len(h)-1)):
                b = h[j]
                if (d*(b["close"]-b["open"]) >= .5*atr and
                        d*(h[j-1]["close"]-level) <= 0 < d*(b["close"]-level)):
                    setup["displacement"] = dict(time=b["time"], close=b["close"], level=level)
                    setup["phase"] = "Expansion confirmed" if mode=="amd" else "Structure shift confirmed"
                    # Gap must originate with/after this displacement, then
                    # be retested on the current closed bar, not formation.
                    gap = gap_retest(h[max(i,j-2):], atr)[side]
                    if gap and gap["formed"] >= b["time"]+300:
                        setup["gap"] = gap
                        expansion = h[i+1:-1]
                        low = sweep["extreme"] if d==1 else min(x["low"] for x in expansion)
                        high = max(x["high"] for x in expansion) if d==1 else sweep["extreme"]
                        if high > low:
                            eq = (low+high)/2
                            price = h[-1]["close"]
                            retracement = (high-price)/(high-low) if d==1 else (price-low)/(high-low)
                            setup["dealing_range"] = dict(low=low, high=high, equilibrium=eq,
                                retracement=retracement, start=h[i]["time"])
                            setup["premium_discount"] = low < price < high and d*(eq-price)>=0
                            setup["ote"] = .62 <= retracement <= .79
                            edge = gap["upper"] if d==1 else gap["lower"]
                            near, far = (edge, min(eq,edge+MAX_ENTRY_DISTANCE_ATR*atr)) if d==1 else (
                                         max(eq,edge-MAX_ENTRY_DISTANCE_ATR*atr),edge)
                            if near <= far:
                                setup["entry_band"] = dict(lower=near,upper=far)
                            setup["phase"] = "Entry zone confirmed" if setup["premium_discount"] else "Retest outside entry half"
                    break
        score = sum(bool(setup[k]) for k in ("sweep","displacement","gap","premium_discount"))
        if best is None or score > best[0]:
            best = (score,setup)
    return best[1] if best else None


def analyze_amd_ict(history, chart):
    """Two distinct models, same 15m directional and target-room filters."""
    def empty(mode):
        return dict(ready=False, signal="HOLD", checks=[dict(name=n,long=False,short=False)
                    for n in GATE_NAMES[mode]], supporting=[], setups=dict(long=None,short=None))
    result = {mode: empty(mode) for mode in MODES}
    h = history[-64:]
    if not chart.get("ready") or len(h)<48 or any(b["time"]-a["time"]!=300 for a,b in zip(h,h[1:])):
        return result
    tr = [max(b["high"]-b["low"],abs(b["high"]-a["close"]),abs(b["low"]-a["close"]))
          for a,b in zip(h,h[1:])]
    atr = sum(tr[-14:])/14
    if not math.isfinite(atr) or atr<=0:
        return result
    structure = market_structure(h,period=300)
    bar, prev = h[-1], h[-2]
    for mode in MODES:
        setups = {side:_setup(h,side,mode,atr,structure) for side in ("long","short")}
        fields = ("accumulation","sweep","displacement","gap","premium_discount") if mode=="amd" else (
                  "sweep","displacement","gap","premium_discount")
        checks = [dict(name=name,**{s:bool((setups[s] or {}).get(field)) for s in setups})
                  for name,field in zip(GATE_NAMES[mode],fields)]
        checks.extend([chart["checks"][0],chart["checks"][2],
            dict(name=COMMON_GATES[-1],long=bar["close"]>max(bar["open"],prev["close"]),
                 short=bar["close"]<min(bar["open"],prev["close"]))])
        supporting = [dict(name=OTE,**{s:bool((setups[s] or {}).get("ote")) for s in setups})] if mode=="ict" else []
        sides = [s.upper() for s in setups if all(c[s] for c in checks)]
        result[mode] = dict(ready=True,signal=sides[0] if len(sides)==1 else "HOLD",
                            checks=checks,supporting=supporting,setups=setups,atr_5m=atr)
    return result


def entry_context(model, side, chart):
    setup = model["setups"][side.lower()]
    return dict(zone=setup["gap"], atr_5m=model["atr_5m"],
                dealing_range=setup["dealing_range"],
                opposing=chart["resistance" if side=="LONG" else "support"])


def quote_valid(context, side, fill, atr, reward_risk):
    """Reject stale/chased modeled fills, wrong range half or lost target room."""
    if not context:
        return False
    d = 1 if side=="LONG" else -1
    edge = context["zone"]["upper" if d==1 else "lower"]
    room = reward_risk*max(1.5*atr,fill*.003)
    r = context["dealing_range"]
    opposing = context["opposing"]
    return (0 <= d*(fill-edge) <= MAX_ENTRY_DISTANCE_ATR*context["atr_5m"] and
            r["low"] < fill < r["high"] and d*(r["equilibrium"]-fill)>=0 and
            (opposing is None or d*(opposing-fill)>=room))
