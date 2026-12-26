"""Immutable comparison entry plans and closed-trade outcome attribution."""
from copy import deepcopy
from multi import aggregate
from amd_ict import RESEARCH_FLAGS

GROUPS = ("FVG nearby", "Structure bias", "Target room", "Liquidity sweep", "Order block nearby")
FLEX_GROUPS = ("5m FVG retest", "5m liquidity sweep", "5m order block nearby")
# Existing chart check names are in fixed documented order.
def entry_plan(symbol, row, mode, enhanced, extra, reward_risk, history=None):
    a=row["analysis"]
    f=a["indicators"];side=f["side"];key=side.lower()
    chart=a.get("timeframes",{}).get("chart_research",{})
    chart_checks=chart.get("checks",[])
    extra_checks=extra.get("checks",[])
    def flag(checks,index,ready):
        return bool(checks[index][key]) if ready and len(checks)>index else None
    flags=dict(zip(GROUPS,[
        flag(chart_checks,1,chart.get("ready")),
        flag(chart_checks,0,chart.get("ready")),
        flag(chart_checks,2,chart.get("ready")),
        flag(extra_checks,0,extra.get("ready")),
        flag(extra_checks,1,extra.get("ready")),
    ]))
    direction=1 if side=="LONG" else -1
    distance=max(f["atr"]*1.5,f["price"]*.003)
    return {"symbol":symbol,"side":side,"signal_time":row["time"]+300,"strategy":mode,
        "variant":"enhanced" if mode=="smc" and enhanced else "classic",
        "reference_price":f["price"],"estimated_stop":f["price"]-direction*distance,
        "estimated_target":f["price"]+direction*distance*reward_risk,"reward_risk":reward_risk,
        "rsi":f.get("rsi"),"atr":f["atr"],"flags":flags,
        "checks":deepcopy(a.get("checks",[])),
        "chart":deepcopy(chart),"extra":deepcopy(extra),
        "candles":aggregate((history or [])[-(48*3+3):],900)[-48:]}


def stats(trades):
    wins=sum(t["pnl"]>0 for t in trades)
    losses=sum(t["pnl"]<0 for t in trades)
    return {"trades":len(trades),"wins":wins,"losses":losses,"breakeven":len(trades)-wins-losses,
        "win_rate":100*wins/len(trades) if trades else None,"net_pnl":sum(t["pnl"] for t in trades)}


def breakdown(trades):
    """Actual outcomes only. Unknown pre-upgrade plans stay unknown."""
    directions=[{"label":side,**stats([t for t in trades if t.get("side")==side])}
                for side in ("LONG","SHORT")]
    symbols=sorted({t.get("symbol") or "Unknown" for t in trades})
    markets=[{"label":symbol,**stats([t for t in trades if (t.get("symbol") or "Unknown")==symbol])}
             for symbol in symbols]
    markets.sort(key=lambda x:(-x["trades"],x["label"]))
    conditions=[]
    for name in (*GROUPS, *(name for name in (*FLEX_GROUPS,*RESEARCH_FLAGS) if any(name in (t.get("entry_plan") or {}).get("flags",{}) for t in trades))):
        for label,value in (("Pass",True),("Fail",False),("Unknown",None)):
            rows=[t for t in trades if (t.get("entry_plan") or {}).get("flags",{}).get(name) is value]
            conditions.append({"label":name,"result":label,**stats(rows)})
    return {"directions":directions,"markets":markets[:50],"market_count":len(markets),
            "conditions":conditions,"recorded_plans":sum(bool(t.get("entry_plan")) for t in trades)}


def compact_record(record):
    """Keep status polling small; archived candles are fetched on demand."""
    if record is None:return None
    result=deepcopy(record)
    if result.get("entry_plan"):
        plan=result["entry_plan"]
        plan["chart_saved"]=bool(plan.pop("candles",None))
    return result
