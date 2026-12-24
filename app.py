"""Run one worker only. Dashboard is loopback-only unless explicitly configured."""
import asyncio, os, secrets, threading, time, re
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from engine import PaperEngine
from scanner import select_engine, poll_watchlist
from smart import SmartEngine, SmartRunner, MIN_VOLUME
from mexc_smart import MexcSmartRunner
from portfolio import MexcPortfolioEngine, MexcPortfolioRunner, request_paper_close
from paper_alerts import make_alert_worker
from market import demo_candle, DEMO_START, mexc_candles, coins_candles, describe_feed_error, MarketCatalog, hyperliquid_candles, HyperliquidReference, valid_feed_symbol
from advisor import make_review
from activity import FeedActivity
from multi import MultiTimeframeEngine
from paper_accounts import PaperAccounts, AccountError, scope_path, scope_lease

ROOT=Path(__file__).resolve().parent
MODE=os.getenv("MARKET_FEED","demo").lower()
if MODE not in ("demo","mexc","coins","hyperliquid"):raise RuntimeError("MARKET_FEED must be demo, mexc, coins or hyperliquid")
SYMBOL=os.getenv("HL_SYMBOL" if MODE=="hyperliquid" else "COINS_SYMBOL" if MODE=="coins" else "MEXC_SYMBOL","BTC_PERP" if MODE=="hyperliquid" else "BTC_USDT")
if not valid_feed_symbol(MODE,SYMBOL):raise RuntimeError("Invalid market symbol")
PASSWORD=os.getenv("DASHBOARD_PASSWORD","")
if len(PASSWORD)<16:raise RuntimeError("Set DASHBOARD_PASSWORD to at least 16 characters.")
STRATEGY=os.getenv("BOT_STRATEGY","baseline").lower()
SMART=os.getenv("BOT_SMART","0")=="1"
if STRATEGY not in ("baseline","multi") or (STRATEGY=="multi" and MODE not in ("coins","hyperliquid") and not (MODE=="mexc" and SMART)):
    raise RuntimeError("Multi strategy requires Coins.ph, Hyperliquid, or MEXC smart mode")
SCANNER=os.getenv("BOT_SCANNER","0")=="1"
if SMART and (MODE not in ("hyperliquid","mexc") or STRATEGY!="multi" or not SCANNER):
    raise RuntimeError("Smart mode requires MEXC or Hyperliquid multi-timeframe scanner")
if SMART and MODE=="hyperliquid":
    try:import websocket
    except ImportError:raise RuntimeError("Install websocket-client before starting smart mode")
catalog=MarketCatalog(MODE) if SCANNER and not SMART else None
reference=HyperliquidReference() if MODE=="hyperliquid" and not SMART else None
if SCANNER and MODE=="demo":raise RuntimeError("Watchlist requires a real public data feed.")
ENGINE=(MexcPortfolioEngine if MODE=="mexc" else SmartEngine) if SMART else select_engine(MODE,STRATEGY,SCANNER)
SECONDS=ENGINE.bar_seconds
STATE=scope_path(os.getenv("BOT_STATE_DIR",str(ROOT/"state")),MODE,SYMBOL,STRATEGY,"smart" if SMART else SCANNER)
REVIEW=make_review()
LOCK=threading.RLock()
accounts=PaperAccounts(STATE,ENGINE)
engine=accounts.engine
error="Waiting for first market-data check." if SCANNER or reference else None
last_poll=None
activity=FeedActivity(candle_minutes=SECONDS//60)

def save():
    accounts.save()

runner=(MexcPortfolioRunner if MODE=="mexc" else SmartRunner)(LOCK,lambda:engine,save,REVIEW,float(os.getenv("BOT_SMART_MIN_VOLUME",str(MIN_VOLUME))),
    **({"auto_recover":os.getenv("BOT_AUTO_RECOVER","0")=="1"} if MODE=="mexc" else {})) if SMART else None
alerts=None

def tick(count=1):
    global error,last_poll
    if runner:
        with LOCK:
            before=engine;a=activity;a.begin()
        try:processed,err=runner.scan()
        except Exception as exc:
            processed=0;err=describe_feed_error(exc)+" Smart scanner paused."
            with LOCK:
                if engine is before:runner.scan_error=err;runner._pause(engine,err,time.time())
        with LOCK:
            if engine is before:
                error=runner.error();a.finish(processed,error=err)
                if not err and runner.last_success is not None:last_poll=int(time.time())
            return error
    with LOCK:
        activity.begin()
        processed=0
        try:
            if SCANNER:
                def fetch(symbol,last,now):
                    if MODE=="hyperliquid":return hyperliquid_candles(symbol,last,now=now,interval="5m" if STRATEGY=="multi" else "15m")
                    if STRATEGY=="multi":return coins_candles(symbol,last,now=now,interval="5m")
                    return (mexc_candles if MODE=="mexc" else coins_candles)(symbol,last,now=now)
                processed,error=poll_watchlist(engine,fetch,int(time.time()),REVIEW)
                save()
                if not error:last_poll=int(time.time())
                activity.finish(processed,error=error)
                catalog.refresh()
                if reference:reference.refresh()
                return error
            if MODE=="demo":
                i=(engine.s["last_time"]-DEMO_START)//900+1 if engine.s["last_time"] else 0
                for j in range(count):
                    processed+=int(engine.process(demo_candle(i+j), REVIEW));save()
            else:
                last=engine.s["last_time"]
                bars=hyperliquid_candles(SYMBOL,last,interval="5m" if STRATEGY=="multi" else "15m") if MODE=="hyperliquid" else coins_candles(SYMBOL,last,interval="5m") if STRATEGY=="multi" else (mexc_candles if MODE=="mexc" else coins_candles)(SYMBOL,last)
                now=int(time.time())
                if not bars and (not last or now-last>SECONDS*2):
                    raise RuntimeError("No fresh completed candles")
                if bars and (now-bars[-1].time>SECONDS*2 or any(b.time-a.time!=SECONDS for a,b in zip(bars,bars[1:])) or (last and bars[0].time-last!=SECONDS)):
                    raise RuntimeError("Stale or missing market candles; review data before resuming")
                for i,c in enumerate(bars):
                    # Only the freshest closed bar may generate a candidate; never trade backlog.
                    processed+=int(engine.process(c, REVIEW, allow_entries=bool(last and len(bars)==1 and i==len(bars)-1)))
                    if last:save()
                if not last and bars:save()
            error=None
            last_poll=int(time.time())
            activity.finish(processed)
            if reference:reference.refresh()
        except Exception as exc:
            error=describe_feed_error(exc)+" New paper entries paused."
            activity.finish(processed,error=error)
            engine.pause(True); save()
            # Don't return raw HTTP request errors, which may contain sensitive data.
        return error

@asynccontextmanager
async def lifespan(app):
    global engine,alerts
    with scope_lease(STATE):
        with LOCK:
            accounts.reload()
            engine=accounts.engine
            if runner:runner.reset()
            if not engine.s["history"] and MODE=="demo":
                for i in range(40):engine.process(demo_candle(i),allow_entries=False)
            save()
        alerts=make_alert_worker(LOCK,lambda:engine,STATE)
        stop=asyncio.Event()
        quote_stop=threading.Event()
        alert_thread=threading.Thread(target=alerts.loop,args=(quote_stop,),daemon=True) if alerts else None
        if alert_thread:alert_thread.start()
        quote_thread=threading.Thread(target=runner.quote_loop,args=(quote_stop,),daemon=True) if runner else None
        if quote_thread:quote_thread.start()
        async def loop():
            while not stop.is_set():
                await asyncio.to_thread(tick)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=runner.scan_interval if SMART else 4 if MODE=="demo" else 30)
                except asyncio.TimeoutError:
                    pass
        task=asyncio.create_task(loop())
        try:yield
        finally:
            stop.set();quote_stop.set()
            await task
            if quote_thread:await asyncio.to_thread(quote_thread.join)
            if alert_thread:await asyncio.to_thread(alert_thread.join)
            alerts=None
app=FastAPI(title="Futures Sentinel",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
security=HTTPBasic()
def require(credentials:HTTPBasicCredentials=Depends(security)):
    if not(secrets.compare_digest(credentials.username.encode(),b"owner") and secrets.compare_digest(credentials.password.encode(),PASSWORD.encode())):
        raise HTTPException(401,"Invalid login",headers={"WWW-Authenticate":"Basic"})
def action_guard(request:Request):
    if request.headers.get("X-Bot-Action")!="1":raise HTTPException(403,"Action header required")
    origin=request.headers.get("Origin")
    if origin is not None and origin!=f"{request.url.scheme}://{request.headers.get('host')}":
        raise HTTPException(403,"Cross-origin request refused")
@app.middleware("http")
async def secure_headers(request,call_next):
    result=await call_next(request)
    result.headers["Cache-Control"]="no-store"
    result.headers["X-Content-Type-Options"]="nosniff"
    result.headers["X-Frame-Options"]="DENY"
    result.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'"
    return result

@app.get("/",response_class=HTMLResponse,dependencies=[Depends(require)])
def index():return (ROOT/"static/index.html").read_text(encoding="utf-8")

@app.get("/api/status",dependencies=[Depends(require)])
def status():
    with LOCK:
        data=engine.status()
        data.update(feed=MODE,symbol=engine.s["focus_symbol"] if SCANNER else SYMBOL if MODE!="demo" else "DEMO_USDT",
                    error=error,ai_review=bool(REVIEW),last_poll=last_poll, activity=activity.status(),
                    server_time=int(time.time()),poll_interval=runner.scan_interval if SMART else 4 if MODE=='demo' else 30)
        data.update(accounts.status_fields())
        if runner:
            data.update(runner.status());data["error"]=runner.error()
        if catalog:data["market_catalog"]=catalog.status()
        if reference:data["perpetual_reference"]=reference.status(engine.s["watchlist"] if SCANNER else [SYMBOL])
        data["price_unit"]="USD" if MODE=="hyperliquid" else "USDT"
        data["paper_alerts"]=alerts.status() if alerts else {"enabled":False}
        data["resume_blocker"]=engine.resume_blocker() or data["error"]
        return JSONResponse(data)

@app.post("/api/paper/accounts",dependencies=[Depends(require),Depends(action_guard)])
def create_account(body:dict):
    with LOCK:
        try:
            if set(body)!={"name","starting_balance"}:raise AccountError("Invalid account fields.")
            return {"id":accounts.create(body["name"],body["starting_balance"]),"mode":"PAPER"}
        except AccountError as exc:
            raise HTTPException(exc.status,str(exc))

@app.post("/api/paper/select",dependencies=[Depends(require),Depends(action_guard)])
def select_account(body:dict):
    global engine, activity, last_poll, error
    with LOCK:
        try:
            if set(body)!={"id","expected_id"}:raise AccountError("Invalid selection fields.")
            before=accounts.active_id
            accounts.select(body["id"],body["expected_id"])
            engine=accounts.engine
            if before!=accounts.active_id:
                if runner:runner.reset()
                activity=FeedActivity(candle_minutes=SECONDS//60)
                last_poll=None
                if SCANNER or reference:error="Account changed; waiting for new market data."
            return {"ok":True,"mode":"PAPER"}
        except AccountError as exc:
            raise HTTPException(exc.status,str(exc))

@app.post("/api/paper/risk",dependencies=[Depends(require),Depends(action_guard)])
def configure_risk(body:dict):
    with LOCK:
        keys={"expected_id","reward_risk","equity_floor","acknowledge"}
        extra=set(body)-keys
        portfolio=isinstance(engine,MexcPortfolioEngine) and keys<=set(body) and extra<={"max_positions","chart_mode"}
        if set(body)!=keys and not portfolio:raise HTTPException(400,"Invalid risk fields")
        if body["expected_id"]!=accounts.active_id:raise HTTPException(409,"Active account changed")
        before=(engine.chart_mode,engine.r.reward_risk) if portfolio else None
        try:engine.configure_risk(body["reward_risk"],body["equity_floor"],body["acknowledge"],
                                  **({k:body[k] for k in extra} if portfolio else {}))
        except ValueError as exc:raise HTTPException(409,str(exc))
        if portfolio and before!=(engine.chart_mode,engine.r.reward_risk):runner.invalidate_chart_rows()
        if isinstance(runner,MexcSmartRunner):runner.cancel_recovery()
        save()
        return {"ok":True,"mode":"PAPER"}

@app.post("/api/paper/close",dependencies=[Depends(require),Depends(action_guard)])
def close_positions(body:dict):
    with LOCK:
        try:result=request_paper_close(engine,accounts.active_id,body,time.time())
        except AccountError as exc:raise HTTPException(exc.status,str(exc))
        if isinstance(runner,MexcSmartRunner):runner.cancel_recovery()
        save()
        return result

@app.post("/api/paper/watchlist",dependencies=[Depends(require),Depends(action_guard)])
def configure_watchlist(body:dict):
    global activity,last_poll,error
    with LOCK:
        if set(body)!={"expected_id","symbols"}:raise HTTPException(400,"Invalid watchlist fields")
        if body["expected_id"]!=accounts.active_id:raise HTTPException(409,"Active account changed")
        if SMART:raise HTTPException(409,"Smart mode automatically discovers markets")
        if not SCANNER:raise HTTPException(409,"Start in watchlist mode first")
        try:engine.configure_watchlist(body["symbols"])
        except ValueError as exc:raise HTTPException(409,str(exc))
        activity=FeedActivity(candle_minutes=SECONDS//60);last_poll=None
        error="Watchlist changed; waiting for new market data."
        save()
        return {"ok":True,"mode":"PAPER"}

@app.post("/api/control/{action}",dependencies=[Depends(require),Depends(action_guard)])
def control(action:str,request:Request):
    with LOCK:
        expected=request.headers.get("X-Paper-Account")
        if expected is not None and expected!=accounts.active_id:raise HTTPException(409,"Active account changed")
        if action=="step":
            if MODE!="demo":raise HTTPException(400,"Accelerated steps are demo only")
            tick(30)
        else:
            if action=="pause":
                if isinstance(runner,MexcSmartRunner):runner.cancel_recovery()
                engine.pause(True)
            elif action=="resume":
                blocker=engine.resume_blocker() or (runner.error() if runner else error)
                if blocker:raise HTTPException(409,blocker)
                try:engine.pause(False)
                except ValueError as exc:raise HTTPException(409,str(exc))
                if isinstance(runner,MexcSmartRunner):runner.cancel_recovery()
            elif action=="live":raise HTTPException(403,"Live execution unavailable in this release")
            else:raise HTTPException(404,"Unknown action")
            try:save()
            except OSError:
                engine.pause(True)
                if isinstance(runner,MexcSmartRunner):runner.cancel_recovery()
                raise HTTPException(503,"Could not save the paper control change. Entries paused; check state folder permissions and disk space.")
    return {"ok":True,"mode":"PAPER"}

if __name__=="__main__":
    import uvicorn
    host=os.getenv("BOT_HOST","127.0.0.1")
    if host!="127.0.0.1" and os.getenv("ALLOW_PRIVATE_NETWORK")!="yes":
        raise RuntimeError("Use loopback or explicitly allow a trusted private network.")
    uvicorn.run(app,host=host,port=int(os.getenv("BOT_PORT","8080")),workers=1)
