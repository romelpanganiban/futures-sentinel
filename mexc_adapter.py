"""Live integration boundary: build and sign dry-run requests only.
No network write method exists in this release. Do not put API keys in this project.
"""
import json, hmac, hashlib, re
from decimal import Decimal, ROUND_DOWN, ROUND_UP
PLACE_ORDER="/api/v1/private/order/create"

def D(n):return Decimal(str(n))
def floor_step(n,step):
    return (D(n)/D(step)).to_integral_value(rounding=ROUND_DOWN)*D(step)
def ceil_step(n,step):
    return (D(n)/D(step)).to_integral_value(rounding=ROUND_UP)*D(step)

def build_order(symbol,side,base_qty,reference,stop,target,contract,oid,leverage=2):
    if not re.fullmatch(r"[A-Z0-9]{2,20}_USDT",symbol) or side not in ("LONG","SHORT"):
        raise ValueError("Unsupported symbol or direction")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",oid):raise ValueError("Invalid order ID")
    if (contract.get("symbol")!=symbol or contract.get("state")!=0 or contract.get("apiAllowed") is not True
        or contract.get("settleCoin")!="USDT" or contract.get("futureType")!=1 or contract.get("positionOpenType") not in (1,3)):
        raise ValueError("Contract not verified for isolated USDT perpetual API trading")
    if isinstance(leverage,bool) or not isinstance(leverage,int) or not 1<=leverage<=2 or not contract["minLeverage"]<=leverage<=contract["maxLeverage"]:
        raise ValueError("Leverage outside approved range")
    country_limit=contract.get("countryConfigContractMaxLeverage")
    if not country_limit or leverage>country_limit:raise ValueError("Country-specific limit not verified")
    size,step,tick=map(D,(contract["contractSize"],contract["volUnit"],contract["priceUnit"]))
    nums=list(map(D,(base_qty,reference,stop,target)))
    if not all(n.is_finite() and n>0 for n in [*nums,size,step,tick]):raise ValueError("Invalid order values")
    qty,ref,sl,tp=nums
    vol=floor_step(qty/size,step)
    if not D(contract["minVol"])<=vol<=D(contract["maxVol"]):raise ValueError("Size not orderable; never round up")
    # Round protective stop and target toward entry conservatively.
    sl=ceil_step(sl,tick) if side=="LONG" else floor_step(sl,tick)
    tp=floor_step(tp,tick) if side=="LONG" else ceil_step(tp,tick)
    if not (0<sl<ref<tp if side=="LONG" else 0<tp<ref<sl):raise ValueError("Invalid protective prices")
    return {"symbol":symbol,"price":0,"vol":float(vol),"leverage":leverage,"side":1 if side=="LONG" else 3,
        "type":5,"openType":1,"externalOid":oid,"stopLossPrice":float(sl),"takeProfitPrice":float(tp),
        "lossTrend":1,"profitTrend":1,"positionMode":2}

def signed_preview(payload,access_key,secret, timestamp_ms):
    body=json.dumps(payload,separators=(",",":"),allow_nan=False)
    signature=hmac.new(secret.encode(),(access_key+str(timestamp_ms)+body).encode(),hashlib.sha256).hexdigest()
    return body,{"ApiKey":access_key,"Request-Time":str(timestamp_ms),"Signature":signature,"Content-Type":"application/json"}

class LiveExecutionLocked:
    def submit(self,*args,**kwargs):
        raise RuntimeError("LIVE LOCKED: paper validation, account authorization and execution reconciliation integration required")
