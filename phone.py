"""Android/Termux paper dashboard: standard library only, loopback only."""
import base64
import getpass
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie, CookieError
from urllib.parse import parse_qs, urlsplit
from pathlib import Path

from advisor import make_review
from activity import FeedActivity
from multi import MultiTimeframeEngine
from engine import PaperEngine
from scanner import select_engine, poll_watchlist
from smart import SmartEngine, SmartRunner, MIN_VOLUME
from mexc_smart import MexcSmartRunner
from portfolio import MexcPortfolioEngine, MexcPortfolioRunner, request_paper_close
from paper_alerts import make_alert_worker
from paper_accounts import PaperAccounts, AccountError, scope_path, scope_lease
from market import DEMO_START, demo_candle, mexc_candles, coins_candles, describe_feed_error, MarketCatalog, hyperliquid_candles, HyperliquidReference, valid_feed_symbol

ROOT = Path(__file__).resolve().parent


class PhoneBot:
    def __init__(self, feed="demo", symbol=None, state_dir=None, review=None, strategy="baseline", scanner=False, smart=False, min_volume=MIN_VOLUME, auto_recover=False):
        if feed not in ("demo", "mexc", "coins", "hyperliquid"):
            raise ValueError("Unsupported feed")
        symbol=symbol or ("BTC_PERP" if feed=="hyperliquid" else "BTC_USDT")
        if not valid_feed_symbol(feed,symbol):
            raise ValueError("Invalid symbol")
        if strategy not in ("baseline","multi") or (strategy=="multi" and feed not in ("coins","hyperliquid") and not (feed=="mexc" and smart)):
            raise ValueError("Multi strategy requires Coins.ph, Hyperliquid, or MEXC smart mode")
        self.feed, self.symbol, self.review = feed, symbol, review
        self.strategy=strategy
        self.smart=smart
        if smart and (feed not in ("hyperliquid","mexc") or strategy!="multi" or not scanner):
            raise ValueError("Smart mode requires MEXC or Hyperliquid multi-timeframe scanner.")
        self.scanner=scanner
        self.catalog=MarketCatalog(feed) if scanner and not smart else None
        self.reference=HyperliquidReference() if feed=="hyperliquid" and not smart else None
        if scanner and feed=="demo":raise ValueError("Watchlist requires a real public data feed.")
        engine_class=(MexcPortfolioEngine if feed=="mexc" else SmartEngine) if smart else select_engine(feed,strategy,scanner)
        self.seconds=engine_class.bar_seconds
        self.lock = threading.RLock()
        self.state = scope_path(state_dir or ROOT / "state" / "phone", feed, symbol, strategy, "smart" if smart else scanner)
        self.accounts = PaperAccounts(self.state, engine_class)
        self.engine = self.accounts.engine
        self.error = "Waiting for first market-data check." if scanner or feed=="hyperliquid" else None
        self.last_poll = None
        self.activity = FeedActivity(candle_minutes=self.seconds//60)
        self.runner=(MexcPortfolioRunner if feed=="mexc" else SmartRunner)(self.lock,lambda:self.engine,self.save,review,min_volume,
            **({"auto_recover":auto_recover} if feed=="mexc" else {})) if smart else None
        self.alerts=None
        if feed == "demo" and not self.engine.s["history"]:
            for i in range(40):
                self.engine.process(demo_candle(i), allow_entries=False)
        self.save()

    def save(self):
        self.accounts.save()

    def create_account(self, body):
        with self.lock:
            if set(body)!={"name","starting_balance"}:raise AccountError("Invalid account fields.")
            return {"id":self.accounts.create(body["name"],body["starting_balance"]),"mode":"PAPER"}

    def select_account(self, body):
        with self.lock:
            if set(body)!={"id","expected_id"}:raise AccountError("Invalid selection fields.")
            before=self.accounts.active_id
            self.accounts.select(body["id"],body["expected_id"])
            self.engine=self.accounts.engine
            if before!=self.accounts.active_id:
                if self.runner:self.runner.reset()
                self.activity=FeedActivity(candle_minutes=self.seconds//60)
                self.last_poll=None
                if self.scanner or self.reference:self.error="Account changed; waiting for new market data."
            return {"ok":True,"mode":"PAPER"}

    def configure(self, body, watchlist=False):
        with self.lock:
            keys={"expected_id","symbols"} if watchlist else {"expected_id","reward_risk","equity_floor","acknowledge"}
            extra=set(body)-keys
            portfolio = not watchlist and isinstance(self.engine, MexcPortfolioEngine) and keys<=set(body) and extra<={"max_positions","chart_mode"}
            if set(body)!=keys and not portfolio:raise AccountError("Invalid settings fields.")
            if body["expected_id"]!=self.accounts.active_id:raise AccountError("Active account changed. Refresh.",409)
            try:
                if watchlist:
                    if self.smart:raise ValueError("Smart mode automatically discovers markets; no manual watchlist.")
                    if not self.scanner:raise ValueError("Start in watchlist mode first.")
                    self.engine.configure_watchlist(body["symbols"])
                    self.activity=FeedActivity(candle_minutes=self.seconds//60)
                    self.last_poll=None
                    self.error="Watchlist changed; waiting for new market data."
                else:
                    before=(self.engine.chart_mode,self.engine.r.reward_risk) if portfolio else None
                    self.engine.configure_risk(body["reward_risk"],body["equity_floor"],body["acknowledge"],
                                               **({k:body[k] for k in extra} if portfolio else {}))
                    if portfolio and before!=(self.engine.chart_mode,self.engine.r.reward_risk):
                        self.runner.invalidate_chart_rows()
                    if isinstance(self.runner,MexcSmartRunner):self.runner.cancel_recovery()
            except ValueError as exc:raise AccountError(str(exc),409) from exc
            self.save()
            return {"ok":True,"mode":"PAPER"}

    def close_positions(self, body):
        with self.lock:
            result=request_paper_close(self.engine,self.accounts.active_id,body,time.time())
            if isinstance(self.runner,MexcSmartRunner):self.runner.cancel_recovery()
            self.save()
            return result

    def tick(self, count=1):
        if self.runner:
            with self.lock:
                engine=self.engine;activity=self.activity;activity.begin()
            try:processed,error=self.runner.scan()
            except Exception as exc:
                processed=0;error=describe_feed_error(exc)+" Smart scanner paused."
                with self.lock:
                    if self.engine is engine:self.runner.scan_error=error;self.runner._pause(engine,error,time.time())
            with self.lock:
                if self.engine is engine:
                    self.error=self.runner.error()
                    activity.finish(processed,error=error)
                    if not error and self.runner.last_success is not None:self.last_poll=int(time.time())
            return
        with self.lock:
            self.activity.begin()
            processed=0
            try:
                last = self.engine.s["last_time"]
                if self.scanner:
                    def fetch(symbol,last,now):
                        if self.feed=="hyperliquid":return hyperliquid_candles(symbol,last,now=now,interval="5m" if self.strategy=="multi" else "15m")
                        if self.strategy=="multi":return coins_candles(symbol,last,now=now,interval="5m")
                        return (mexc_candles if self.feed=="mexc" else coins_candles)(symbol,last,now=now)
                    processed,self.error=poll_watchlist(self.engine,fetch,int(time.time()),self.review)
                    self.save()
                    if not self.error:self.last_poll=int(time.time())
                    self.activity.finish(processed,error=self.error)
                    self.catalog.refresh()
                    if self.reference:self.reference.refresh()
                    return
                if self.feed == "demo":
                    i = (last - DEMO_START) // 900 + 1 if last else 0
                    for j in range(count):
                        processed+=int(self.engine.process(demo_candle(i + j), self.review))
                        self.save()
                else:
                    if self.feed=="hyperliquid":
                        bars=hyperliquid_candles(self.symbol,last,interval="5m" if self.strategy=="multi" else "15m")
                    elif self.strategy=="multi":
                        bars=coins_candles(self.symbol,last,interval="5m")
                    else:
                        bars=(mexc_candles if self.feed=="mexc" else coins_candles)(self.symbol,last)
                    now = int(time.time())
                    if not bars and (not last or now - last > self.seconds*2):
                        raise RuntimeError("No fresh closed candles")
                    if bars and (now - bars[-1].time > self.seconds*2
                        or any(b.time - a.time != self.seconds for a, b in zip(bars, bars[1:]))
                        or (last and bars[0].time - last != self.seconds)):
                        raise RuntimeError("Stale or missing market candles")
                    for c in bars:
                        processed+=int(self.engine.process(c, self.review, allow_entries=bool(last and len(bars) == 1)))
                        if last:self.save()
                    if not last and bars:self.save()
                self.error = None
                self.last_poll = int(time.time())
                self.activity.finish(processed)
                if self.reference:self.reference.refresh()
            except Exception as exc:
                self.error = describe_feed_error(exc) + " New paper entries paused."
                self.activity.finish(processed,error=self.error)
                self.engine.pause(True)
                self.save()

    def status(self):
        with self.lock:
            data = self.engine.status()
            data.update(feed=self.feed, symbol=self.engine.s["focus_symbol"] if self.scanner else self.symbol if self.feed != "demo" else "DEMO_USDT",
                        error=self.error, ai_review=bool(self.review), last_poll=self.last_poll,
                        activity=self.activity.status(),server_time=int(time.time()),poll_interval=self.runner.scan_interval if self.smart else 4 if self.feed=='demo' else 30)
            data.update(self.accounts.status_fields())
            if self.runner:
                data.update(self.runner.status());data["error"]=self.runner.error()
            if self.catalog:data["market_catalog"]=self.catalog.status()
            if self.reference:data["perpetual_reference"]=self.reference.status(self.engine.s["watchlist"] if self.scanner else [self.symbol])
            data["price_unit"]="USD" if self.feed=="hyperliquid" else "USDT"
            data["paper_alerts"]=self.alerts.status() if self.alerts else {"enabled":False}
            data["resume_blocker"]=self.engine.resume_blocker() or data["error"]
            return data

    def control(self, action, expected=None):
        # Preserve the original internal/test integer-code interface.
        return self.control_result(action,expected)[0]

    def control_result(self, action, expected=None):
        def refused(code,reason):
            return code,{"ok":False,"mode":"PAPER","error":reason}

        with self.lock:
            if expected is not None and expected!=self.accounts.active_id:
                return refused(409,"Active paper account changed. Refresh and try again.")
            if action == "live":
                return refused(403,"Live orders are locked.")
            if action == "step":
                if self.feed != "demo":
                    return refused(400,"Accelerated steps are demo only.")
                self.tick(30)
            elif action == "pause":
                if isinstance(self.runner,MexcSmartRunner):self.runner.cancel_recovery()
                self.engine.pause(True)
            elif action == "resume":
                blocker=self.engine.resume_blocker() or (self.runner.error() if self.runner else self.error)
                if blocker:return refused(409,blocker)
                try:self.engine.pause(False)
                except ValueError as exc:return refused(409,str(exc))
                if isinstance(self.runner,MexcSmartRunner):self.runner.cancel_recovery()
            else:
                return refused(404,"Unknown bot control.")
            try:self.save()
            except OSError:
                # Do not silently leave new entries running if saving the
                # control change failed. No state file is deleted or reset.
                self.engine.pause(True)
                if isinstance(self.runner,MexcSmartRunner):self.runner.cancel_recovery()
                return refused(503,"Could not save the paper control change. Entries paused; check state folder permissions and disk space.")
            return 200,{"ok":True,"mode":"PAPER"}


def validate_remote_host(value):
    """Only accept an exact personal Tailscale HTTPS DNS name, not a URL."""
    if not isinstance(value,str):
        raise ValueError("Specify the exact PC Tailscale DNS name.")
    host=value.lower().removesuffix(".")
    label=r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(host)>253 or not re.fullmatch(r"(?:"+label+r"\.){2,}ts\.net",host):
        raise ValueError("Use the PC's full Tailscale name, e.g. pc.example.ts.net.")
    return host


def make_server(bot, password, port=8080, *, comparison=False, remote_host=None):
    # A separate, read-only listener is deliberately used for remote viewing.
    # Both listeners reference the same bot object; no second worker or state.
    remote_host=validate_remote_host(remote_host) if remote_host is not None else None
    if remote_host and not comparison:
        raise ValueError("Remote viewing is supported only for the paper comparison.")
    if len(password) < 16:
        raise ValueError("Choose at least 16 password characters.")
    expected = base64.b64encode(("owner:" + password).encode()).decode()
    session_token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never log headers, query strings or credentials.

        def respond(self, status, body, content_type="application/json", headers=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def local_host(self):
            # Reject DNS-rebinding/non-local Host headers before serving data.
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            hosts=self.headers.get_all("Host",[])
            host=hosts[0].lower() if len(hosts)==1 else ""
            if remote_host:
                # Only the loopback HTTPS Serve proxy for the explicitly
                # configured tailnet name is supported. Identity headers are
                # additional admission checks, never a substitute for login.
                external={remote_host,remote_host+":443"}
                forwarded=self.headers.get_all("X-Forwarded-Host",[])
                proto=self.headers.get_all("X-Forwarded-Proto",[])
                identity=self.headers.get_all("Tailscale-User-Login",[])
                if (host not in allowed|external or len(forwarded)!=1
                        or forwarded[0].lower() not in external or proto!=["https"]
                        or len(identity)!=1 or not identity[0].strip()):
                    self.respond(403, {"error": "Open the private Tailscale Serve HTTPS URL."})
                    return False
                expected_origin="https://"+remote_host
            else:
                # Do not accept HTTP reverse-proxy traffic on the control port,
                # even if a proxy rewrites Host to the backend address.
                proxy_headers=("Forwarded","X-Forwarded-Host","X-Forwarded-Proto",
                               "X-Forwarded-For","Tailscale-User-Login")
                if host not in allowed or any(self.headers.get_all(n) for n in proxy_headers):
                    self.respond(403, {"error": "Use the local dashboard address"})
                    return False
                expected_origin="http://"+hosts[0]
            origins=self.headers.get_all("Origin",[])
            if len(origins)>1 or (origins and origins[0]!=expected_origin):
                self.respond(403, {"error": "Cross-origin request refused"})
                return False
            return True

        def cookie_name(self):
            return f"sentinel_{'view_' if remote_host else ''}session_{self.server.server_port}"

        def authenticated(self):
            try:
                cookie = SimpleCookie(self.headers.get("Cookie", ""))
                session = cookie.get(self.cookie_name())
                if session and secrets.compare_digest(session.value.encode(), session_token.encode()):
                    return True
            except (CookieError, ValueError):
                pass
            # Remote access uses the separate Secure cookie from form login.
            if remote_host:
                return False
            # Keep compatibility for explicitly authenticated local API clients.
            supplied = self.headers.get("Authorization", "")
            return secrets.compare_digest(supplied.encode(), ("Basic " + expected).encode())

        def permitted(self):
            if not self.authenticated():
                # Never issue a browser Basic-Auth challenge: background polls
                # would otherwise reopen the modal repeatedly on Android.
                self.respond(401, {"error": "Sign in required"})
                return False
            return True

        def login_page(self, error=False):
            html = (ROOT / "static" / "login.html").read_text(encoding="utf-8")
            if error:
                html = html.replace('id="login-error" hidden', 'id="login-error"')
            self.respond(401 if error else 200, html.encode(), "text/html; charset=utf-8")

        def do_GET(self):
            if not self.local_host():
                return
            if self.path == "/":
                if self.authenticated():
                    self.respond(200, (ROOT / "static" / ("compare.html" if comparison else "index.html")).read_bytes(), "text/html; charset=utf-8")
                else:
                    self.login_page()
                return
            if not self.permitted():
                return
            if self.path == "/api/status":
                status=bot.status()
                if remote_host:
                    status={**status,"read_only":True}
                self.respond(200, status)
            elif comparison and urlsplit(self.path).path=="/api/comparison/chart":
                try:
                    query=parse_qs(urlsplit(self.path).query,strict_parsing=True,keep_blank_values=True,max_num_fields=2)
                    if set(query) not in ({"symbol"},{"symbol","timeframe"}) or any(len(v)!=1 for v in query.values()):raise ValueError()
                    period=int(query["timeframe"][0]) if "timeframe" in query else None
                    self.respond(200,bot.chart(query["symbol"][0],period))
                except ValueError:
                    self.respond(400,{"error":"Select a valid MEXC perpetual market and chart timeframe."})
            elif comparison and urlsplit(self.path).path=="/api/comparison/plan":
                try:
                    query=parse_qs(urlsplit(self.path).query,strict_parsing=True,max_num_fields=3)
                    if set(query)!={"account","symbol","signal"} or any(len(v)!=1 for v in query.values()):raise ValueError()
                    self.respond(200,bot.plan_chart(query["account"][0],query["symbol"][0],int(query["signal"][0])))
                except ValueError:
                    self.respond(400,{"error":"Recorded plan chart unavailable."})
            else:
                self.respond(404, {"error": "Not found"})

        def login(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if (not 0 < length <= 8192 or self.headers.get("Transfer-Encoding")
                    or self.headers.get("Content-Type", "").split(";")[0].strip() != "application/x-www-form-urlencoded"):
                    raise ValueError("Invalid form")
                fields = parse_qs(self.rfile.read(length).decode("utf-8"), strict_parsing=True,
                                  keep_blank_values=True, errors="strict", max_num_fields=2)
                if set(fields) != {"username", "password"} or any(len(v) != 1 for v in fields.values()):
                    raise ValueError("Invalid fields")
            except (ValueError, UnicodeError):
                self.respond(400, {"error": "Invalid login form. Reload the dashboard."})
                return
            user_ok = secrets.compare_digest(fields["username"][0].encode(), b"owner")
            password_ok = secrets.compare_digest(fields["password"][0].encode(), password.encode())
            if not (user_ok and password_ok):
                self.login_page(error=True)
                return
            self.respond(303, b"", "text/plain", headers={
                "Location": "/",
                "Set-Cookie": f"{self.cookie_name()}={session_token}; Path=/; HttpOnly; SameSite=Strict"+("; Secure" if remote_host else ""),
            })

        def do_POST(self):
            if not self.local_host():
                return
            if self.path == "/login":
                self.login()
                return
            if not self.permitted():
                return
            if remote_host:
                self.respond(403, {"error":"Remote view is read-only. Use the PC dashboard for controls."})
                return
            if self.headers.get("X-Bot-Action") != "1":
                self.respond(403, {"error": "Action header required"})
                return
            if self.path in ("/api/paper/accounts","/api/paper/select","/api/paper/risk","/api/paper/watchlist","/api/paper/close"):
                if comparison:
                    self.respond(404, {"error": "Regular paper accounts are separate from the comparison."})
                    return
                try:
                    length=int(self.headers.get("Content-Length","0"))
                    if not 0<length<=8192 or self.headers.get("Transfer-Encoding") or self.headers.get("Content-Type","").split(";")[0].strip()!="application/json":
                        raise ValueError("Invalid JSON request")
                    body=json.loads(self.rfile.read(length))
                    if type(body) is not dict:raise ValueError("Invalid JSON object")
                    if self.path.endswith("accounts"):result=bot.create_account(body)
                    elif self.path.endswith("select"):result=bot.select_account(body)
                    elif self.path.endswith("close"):result=bot.close_positions(body)
                    else:result=bot.configure(body,watchlist=self.path.endswith("watchlist"))
                    self.respond(200,result)
                except AccountError as exc:
                    self.respond(exc.status,{"error":str(exc)})
                except (ValueError,UnicodeError):
                    self.respond(400,{"error":"Invalid account request"})
                return
            # No request bodies are required or accepted by these local controls.
            if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
                self.respond(400, {"error": "No body expected"})
                return
            if not self.path.startswith("/api/control/"):
                self.respond(404, {"error": "Not found"})
                return
            code, result = bot.control_result(self.path.removeprefix("/api/control/"), self.headers.get("X-Paper-Account"))
            self.respond(code, result)

    # Both listeners remain on loopback; only the viewer may sit behind Serve.
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    password = os.getenv("DASHBOARD_PASSWORD") or getpass.getpass("Choose dashboard password (16+ characters): ")
    if len(password) < 16:
        raise SystemExit("Password must have at least 16 characters. Run again.")
    feed=os.getenv("MARKET_FEED", "demo").lower()
    symbol=os.getenv("HL_SYMBOL" if feed=="hyperliquid" else "COINS_SYMBOL" if feed=="coins" else "MEXC_SYMBOL", "BTC_PERP" if feed=="hyperliquid" else "BTC_USDT")
    strategy=os.getenv("BOT_STRATEGY","baseline").lower()
    if feed not in ("demo","mexc","coins","hyperliquid") or not valid_feed_symbol(feed,symbol) or strategy not in ("baseline","multi"):
        raise SystemExit("Invalid paper configuration.")
    scanner=os.getenv("BOT_SCANNER","0")=="1"
    smart=os.getenv("BOT_SMART","0")=="1"
    if smart and (feed not in ("hyperliquid","mexc") or strategy!="multi" or not scanner):
        raise SystemExit("BOT_SMART=1 requires BOT_SCANNER=1 MARKET_FEED=mexc or hyperliquid, BOT_STRATEGY=multi")
    if smart and feed=="hyperliquid":
        try:import websocket
        except ImportError:raise SystemExit("Install websocket-client: python -m pip install websocket-client")
    min_volume=float(os.getenv("BOT_SMART_MIN_VOLUME",str(MIN_VOLUME)))
    with scope_lease(scope_path(ROOT / "state" / "phone",feed,symbol,strategy,"smart" if smart else scanner)):
        bot = PhoneBot(feed, symbol,
                       review=make_review(),strategy=strategy,scanner=scanner,smart=smart,min_volume=min_volume,
                       auto_recover=os.getenv("BOT_AUTO_RECOVER","0")=="1")
        # Explicit Telegram setup happens locally before worker startup.
        bot.alerts=make_alert_worker(bot.lock,lambda:bot.engine,bot.state,interactive=True)
        server = make_server(bot, password, int(os.getenv("BOT_PORT", "8080")))
        stop = threading.Event()

        def worker():
            while not stop.is_set():
                bot.tick()
                stop.wait(bot.runner.scan_interval if bot.smart else 4 if bot.feed == "demo" else 30)

        thread = threading.Thread(target=worker, daemon=True)
        alert_thread=threading.Thread(target=bot.alerts.loop,args=(stop,),daemon=True) if bot.alerts else None
        if alert_thread:alert_thread.start()
        thread.start()
        quote_thread=threading.Thread(target=bot.runner.quote_loop,args=(stop,),daemon=True) if bot.runner else None
        if quote_thread:quote_thread.start()
        print("Futures Sentinel · PAPER ONLY", flush=True)
        print(f"Open http://127.0.0.1:{server.server_port} in your local browser.", flush=True)
        print("Username: owner | password: the one you chose. Keep this terminal running. Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping paper bot.")
        finally:
            stop.set()
            server.server_close()
            thread.join()
            if quote_thread:quote_thread.join()
            if alert_thread:alert_thread.join()

if __name__ == "__main__":
    main()
