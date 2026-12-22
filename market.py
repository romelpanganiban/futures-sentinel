"""Public MEXC candles plus a reproducible, explicitly synthetic demo."""
import math, random, re, time, json
from urllib.request import urlopen, Request
from urllib.parse import urlencode
from engine import Candle

BASE="https://api.mexc.com"

def public_json(path,params=None):
    url=BASE+path+("?" + urlencode(params) if params else "")
    req=Request(url,headers={"Accept":"application/json","User-Agent":"FuturesSentinel/0.1"})
    with urlopen(req,timeout=12) as response: data=json.load(response)
    if data.get("success") is not True or data.get("code")!=0:
        raise RuntimeError("MEXC API rejected public request")
    return data["data"]

def parse_candles(data, now):
    fields=("time","open","high","low","close","vol")
    if len({len(data[f]) for f in fields})!=1:raise ValueError("Mismatched candle arrays")
    bars=[]
    for row in zip(*(data[f] for f in fields)):
        c=Candle(int(row[0]),*(float(x) for x in row[1:]))
        if not c.valid():raise ValueError("Invalid exchange candle")
        if c.time%900:raise ValueError("Misaligned exchange candle")
        if c.time+900<=now:bars.append(c)
    bars.sort(key=lambda c:c.time)
    if len({c.time for c in bars})!=len(bars):raise ValueError("Duplicate exchange candle")
    return bars

def mexc_candles(symbol,last=0,now=None):
    if not re.fullmatch(r"[A-Z0-9]{2,20}_USDT",symbol):raise ValueError("Invalid MEXC symbol")
    now=int(time.time()) if now is None else now
    start=last+900 if last else now-900*85
    if start>=now:return []
    if last and now-start>900*1900:raise RuntimeError("Data gap exceeds recoverable window; halt and review")
    data=public_json("/api/v1/contract/kline/"+symbol,{"interval":"Min15","start":start,"end":now})
    return parse_candles(data,now)

DEMO_START=1735689600
def demo_candle(i):
    def close(k):
        return 100+0.025*k+4.5*math.sin(k/17)+1.15*math.sin(k/2.7)+.3*random.Random(k).uniform(-1,1)
    o=close(i-1); c=close(i)
    rand=random.Random(i+911)
    return Candle(DEMO_START+i*900,o,max(o,c)+rand.uniform(.09,.55),
                  min(o,c)-rand.uniform(.09,.55),c,rand.uniform(70,170))
