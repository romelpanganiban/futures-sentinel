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


def parse_coins_candles(rows, now, seconds=900):
    """Coins.ph spot OHLCV uses millisecond timestamps and positional fields."""
    if not isinstance(rows, list):
        raise ValueError("Coins.ph returned an invalid candle response")
    bars = []
    for row in rows:
        if not isinstance(row, list) or len(row)<7:
            raise ValueError("Coins.ph candle shape invalid")
        opened, closed = int(row[0]), int(row[6])
        if opened%(seconds*1000) or closed not in (opened+seconds*1000-1, opened+seconds*1000):
            raise ValueError("Coins.ph candle timestamps not aligned to interval")
        c=Candle(opened//1000, *(float(x) for x in row[1:6]))
        if not c.valid():raise ValueError("Invalid Coins.ph candle")
        if c.time+seconds<=now:bars.append(c)
    bars.sort(key=lambda c:c.time)
    if len({c.time for c in bars})!=len(bars):raise ValueError("Duplicate Coins.ph candle")
    return bars


def coins_candles(symbol,last=0,now=None,interval="15m"):
    """Read-only SPOT prices for paper futures research; no exchange account."""
    if not re.fullmatch(r"[A-Z0-9]{2,20}_USDT",symbol):
        raise ValueError("Expected an underscore-separated USDT spot pair")
    seconds={"5m":300,"15m":900}.get(interval)
    if seconds is None:raise ValueError("Unsupported spot interval")
    now=int(time.time()) if now is None else now
    initial=720 if interval=="5m" else 85
    start=last+seconds if last else now-seconds*initial
    if start>=now:return []
    if last and now-start>seconds*980:
        raise RuntimeError("Data gap exceeds recoverable window; halt and review")
    params={"symbol":symbol.replace("_",""),"interval":interval,"startTime":start*1000,
            "endTime":now*1000,"limit":1000 if last else initial+15}
    url="https://api.pro.coins.ph/openapi/quote/v1/klines?"+urlencode(params)
    req=Request(url,headers={"Accept":"application/json","User-Agent":"FuturesSentinel/0.2"})
    with urlopen(req,timeout=12) as response: data=json.load(response)
    return [c for c in parse_coins_candles(data,now,seconds) if c.time>last]


def describe_feed_error(exc):
    """User-safe diagnostics: never output request headers, keys or raw exceptions."""
    import ssl
    from urllib.error import HTTPError, URLError
    if isinstance(exc, HTTPError):
        if exc.code in (401,403,451):
            return f"HTTP {exc.code}: market-data access refused. Do not bypass access controls."
        if exc.code==429:return "HTTP 429: provider rate limit reached."
        return f"Market-data provider returned HTTP {exc.code}."
    reason=exc.reason if isinstance(exc,URLError) else exc
    if isinstance(reason,ssl.SSLCertVerificationError):
        return "TLS certificate verification failed. Connection refused; do not disable verification."
    if isinstance(reason,(TimeoutError,OSError)):
        return "Market-data network connection unavailable or timed out."
    if isinstance(exc,(ValueError,KeyError,TypeError)):
        return "Market-data response was invalid; verify pair, format and timestamps."
    return "Market-data feed unavailable, stale or incomplete. Check provider status."

# Read-only listing discovery, separate from candle health. Never changes feeds.
STARTER_SYMBOLS=["BTC_USDT","ETH_USDT","SOL_USDT","XRP_USDT","PEPE_USDT","DOGE_USDT","SUI_USDT","STRK_USDT","INIT_USDT","ZEC_USDT"]

def parse_coins_catalog(data):
    if not isinstance(data,dict) or not isinstance(data.get("symbols"),list):
        raise ValueError("Invalid Coins.ph market catalog")
    symbols=set()
    for row in data["symbols"]:
        if not isinstance(row,dict) or row.get("status")!="TRADING" or row.get("quoteAsset")!="USDT":continue
        base=row.get("baseAsset")
        if isinstance(base,str) and re.fullmatch(r"[A-Z0-9]{2,20}",base) and row.get("symbol")==base+"USDT":
            symbols.add(base+"_USDT")
    return sorted(symbols)

def parse_mexc_catalog(data):
    if not isinstance(data,list):raise ValueError("Invalid MEXC market catalog")
    symbols=set()
    for row in data:
        if not isinstance(row,dict) or row.get("state")!=0 or row.get("futureType")!=1 or row.get("quoteCoin")!="USDT" or row.get("settleCoin")!="USDT" or row.get("isHidden") is True:continue
        symbol=row.get("symbol")
        if isinstance(symbol,str) and re.fullmatch(r"[A-Z0-9]{2,20}_USDT",symbol):symbols.add(symbol)
    return sorted(symbols)

def list_public_markets(feed):
    if feed=="coins":
        url="https://api.pro.coins.ph/openapi/v1/exchangeInfo"
        req=Request(url,headers={"Accept":"application/json","User-Agent":"FuturesSentinel/0.3"})
        with urlopen(req,timeout=12) as response:data=json.load(response)
        symbols=parse_coins_catalog(data)
    elif feed=="mexc":
        symbols=parse_mexc_catalog(public_json("/api/v1/contract/detail"))
    elif feed=="hyperliquid":
        symbols=parse_hyperliquid_catalog(hyperliquid_info({"type":"meta"}))
    else:raise ValueError("Market listing not supported for this feed")
    if not symbols:raise ValueError("No active markets returned")
    return symbols

class MarketCatalog:
    """Session-only listing cache. Unknown/stale suggestions are clearly labeled."""
    def __init__(self,feed):
        self.feed=feed
        self.symbols=list(HL_STARTERS if feed=="hyperliquid" else STARTER_SYMBOLS)
        self.last_attempt=None
        self.last_success=None
        self.error=None

    def refresh(self, now=None):
        now=int(time.time()) if now is None else now
        if self.last_attempt is not None and now-self.last_attempt<300:return
        self.last_attempt=now
        try:
            self.symbols=list_public_markets(self.feed)
            self.last_success=now
            self.error=None
        except Exception as exc:
            self.error=describe_feed_error(exc)

    def status(self):
        return {"symbols":self.symbols,"verified":self.last_success is not None and self.error is None,
                "last_success":self.last_success,"error":self.error}

# Independent public perpetual market data. These POSTs query information only;
# no wallet, credentials, signing, private account or order endpoint is used.
HYPERLIQUID_INFO="https://api.hyperliquid.xyz/info"
HL_SYMBOL_PATTERN=r"[A-Za-z0-9]{2,20}_PERP"
HL_STARTERS=["BTC_PERP","ETH_PERP","SOL_PERP","STRK_PERP","INIT_PERP","ZEC_PERP"]

def valid_feed_symbol(feed,symbol):
    pattern=HL_SYMBOL_PATTERN if feed=="hyperliquid" else r"[A-Z0-9]{2,20}_USDT"
    return isinstance(symbol,str) and re.fullmatch(pattern,symbol) is not None

def hyperliquid_info(payload):
    if payload.get("type") not in ("meta","metaAndAssetCtxs","candleSnapshot"):
        raise ValueError("Only public perpetual market-data queries are allowed.")
    req=Request(HYPERLIQUID_INFO,data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type":"application/json","Accept":"application/json","User-Agent":"FuturesSentinel/0.4"})
    with urlopen(req,timeout=12) as response:return json.load(response)

def parse_hyperliquid_catalog(data):
    if not isinstance(data,dict) or not isinstance(data.get("universe"),list):
        raise ValueError("Invalid perpetual market catalog")
    symbols=set()
    for item in data["universe"]:
        if not isinstance(item,dict) or item.get("isDelisted") is True:continue
        name=item.get("name")
        if isinstance(name,str) and valid_feed_symbol("hyperliquid",name+"_PERP"):
            symbols.add(name+"_PERP")
    return sorted(symbols)

def parse_hyperliquid_candles(rows,coin,now,interval="15m"):
    seconds={"5m":300,"15m":900}.get(interval)
    if seconds is None or not isinstance(rows,list):raise ValueError("Invalid perpetual candle response")
    bars=[]
    for row in rows:
        if not isinstance(row,dict) or row.get("s")!=coin or row.get("i")!=interval:
            raise ValueError("Candle symbol or interval mismatch")
        opened,closed=row.get("t"),row.get("T")
        if type(opened) is not int or type(closed) is not int or opened%(seconds*1000) or closed!=opened+seconds*1000-1:
            raise ValueError("Misaligned perpetual candle timestamps")
        c=Candle(opened//1000,*(float(row[k]) for k in ("o","h","l","c","v")))
        if not c.valid():raise ValueError("Invalid perpetual candle")
        if c.time+seconds<=now:bars.append(c)
    bars.sort(key=lambda c:c.time)
    if len({c.time for c in bars})!=len(bars):raise ValueError("Duplicate perpetual candle")
    return bars

def hyperliquid_candles(symbol,last=0,now=None,interval="15m"):
    if not valid_feed_symbol("hyperliquid",symbol):raise ValueError("Expected a perpetual symbol, e.g. STRK_PERP.")
    seconds={"5m":300,"15m":900}.get(interval)
    if seconds is None:raise ValueError("Unsupported perpetual interval")
    now=int(time.time()) if now is None else now
    end=now//seconds*seconds
    initial=720 if interval=="5m" else 85
    start=last+seconds if last else end-seconds*initial
    # Recheck the last completed candle between candle closes for feed health.
    if start>=end:start=end-seconds
    if end-start>seconds*980:raise RuntimeError("Data gap exceeds recoverable window; halt and review")
    coin=symbol.removesuffix("_PERP")
    rows=hyperliquid_info({"type":"candleSnapshot","req":{"coin":coin,"interval":interval,
                             "startTime":start*1000,"endTime":end*1000-1}})
    bars=parse_hyperliquid_candles(rows,coin,now,interval)
    if not bars or bars[-1].time!=end-seconds:raise RuntimeError("Latest completed perpetual candle unavailable")
    return [c for c in bars if c.time>last]

def parse_hyperliquid_reference(data):
    if not isinstance(data,list) or len(data)!=2 or not isinstance(data[0],dict):
        raise ValueError("Invalid perpetual reference response")
    universe,ctxs=data[0].get("universe"),data[1]
    if not isinstance(universe,list) or not isinstance(ctxs,list) or len(universe)!=len(ctxs):
        raise ValueError("Mismatched perpetual context arrays")
    result={}
    for item,ctx in zip(universe,ctxs):
        if not isinstance(item,dict) or not isinstance(ctx,dict) or item.get("isDelisted") is True:continue
        name=item.get("name")
        if not isinstance(name,str) or not valid_feed_symbol("hyperliquid",name+"_PERP"):continue
        try:
            mark,oracle,funding=(float(ctx[k]) for k in ("markPx","oraclePx","funding"))
            if not all(math.isfinite(v) for v in (mark,oracle,funding)) or mark<=0 or oracle<=0:continue
            result[name+"_PERP"]={"mark":mark,"oracle":oracle,"funding":funding}
        except (TypeError,ValueError,KeyError):continue
    if not result:raise ValueError("No valid perpetual reference prices")
    return result

class HyperliquidReference:
    """Read-only current mark/oracle/funding; never used to fabricate fills."""
    def __init__(self):
        self.rows={};self.last_attempt=None;self.last_success=None;self.error=None

    def refresh(self,now=None):
        now=int(time.time()) if now is None else now
        if self.last_attempt is not None and now-self.last_attempt<60:return
        self.last_attempt=now
        try:
            self.rows=parse_hyperliquid_reference(hyperliquid_info({"type":"metaAndAssetCtxs"}))
            self.last_success=now;self.error=None
        except Exception as exc:self.error=describe_feed_error(exc)

    def status(self,symbols):
        fresh=self.last_success is not None and self.error is None and int(time.time())-self.last_success<=120
        return {"time":self.last_success,"fresh":fresh,"error":self.error,
                "markets":{s:self.rows[s] for s in symbols if fresh and s in self.rows},
                "funding_in_pnl":False,"mark_triggers_stops":False}
