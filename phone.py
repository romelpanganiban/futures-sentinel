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
from urllib.parse import parse_qs
from pathlib import Path

from advisor import make_review
from activity import FeedActivity
from multi import MultiTimeframeEngine
from engine import PaperEngine
from scanner import select_engine, poll_watchlist
from paper_accounts import PaperAccounts, AccountError, scope_path, scope_lease
from market import DEMO_START, demo_candle, mexc_candles, coins_candles, describe_feed_error, MarketCatalog, hyperliquid_candles, HyperliquidReference, valid_feed_symbol

ROOT = Path(__file__).resolve().parent


class PhoneBot:
    def __init__(self, feed="demo", symbol=None, state_dir=None, review=None, strategy="baseline", scanner=False):
        if feed not in ("demo", "mexc", "coins", "hyperliquid"):
            raise ValueError("Unsupported feed")
        symbol=symbol or ("BTC_PERP" if feed=="hyperliquid" else "BTC_USDT")
        if not valid_feed_symbol(feed,symbol):
            raise ValueError("Invalid symbol")
        if strategy not in ("baseline","multi") or (strategy=="multi" and feed not in ("coins","hyperliquid")):
            raise ValueError("Multi strategy requires Coins.ph spot proxy or Hyperliquid perpetual candles")
        self.feed, self.symbol, self.review = feed, symbol, review
        self.strategy=strategy
        self.scanner=scanner
        self.catalog=MarketCatalog(feed) if scanner else None
        self.reference=HyperliquidReference() if feed=="hyperliquid" else None
        if scanner and feed=="demo":raise ValueError("Watchlist requires a real public data feed.")
        engine_class=select_engine(feed,strategy,scanner)
        self.seconds=engine_class.bar_seconds
        self.lock = threading.RLock()
        self.state = scope_path(state_dir or ROOT / "state" / "phone", feed, symbol, strategy, scanner)
        self.accounts = PaperAccounts(self.state, engine_class)
        self.engine = self.accounts.engine
        self.error = "Waiting for first market-data check." if scanner or feed=="hyperliquid" else None
        self.last_poll = None
        self.activity = FeedActivity(candle_minutes=self.seconds//60)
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
                self.activity=FeedActivity(candle_minutes=self.seconds//60)
                self.last_poll=None
                if self.scanner or self.reference:self.error="Account changed; waiting for new market data."
            return {"ok":True,"mode":"PAPER"}

    def configure(self, body, watchlist=False):
        with self.lock:
            keys={"expected_id","symbols"} if watchlist else {"expected_id","reward_risk","equity_floor","acknowledge"}
            if set(body)!=keys:raise AccountError("Invalid settings fields.")
            if body["expected_id"]!=self.accounts.active_id:raise AccountError("Active account changed. Refresh.",409)
            try:
                if watchlist:
                    if not self.scanner:raise ValueError("Start in watchlist mode first.")
                    self.engine.configure_watchlist(body["symbols"])
                    self.activity=FeedActivity(candle_minutes=self.seconds//60)
                    self.last_poll=None
                    self.error="Watchlist changed; waiting for new market data."
                else:
                    self.engine.configure_risk(body["reward_risk"],body["equity_floor"],body["acknowledge"])
            except ValueError as exc:raise AccountError(str(exc),409) from exc
            self.save()
            return {"ok":True,"mode":"PAPER"}

    def tick(self, count=1):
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
                        activity=self.activity.status(),server_time=int(time.time()),poll_interval=4 if self.feed=='demo' else 30)
            data.update(self.accounts.status_fields())
            if self.catalog:data["market_catalog"]=self.catalog.status()
            if self.reference:data["perpetual_reference"]=self.reference.status(self.engine.s["watchlist"] if self.scanner else [self.symbol])
            data["price_unit"]="USD" if self.feed=="hyperliquid" else "USDT"
            return data

    def control(self, action, expected=None):
        with self.lock:
            if expected is not None and expected!=self.accounts.active_id:return 409
            if action == "live":
                return 403
            if action == "step":
                if self.feed != "demo":
                    return 400
                self.tick(30)
            elif action == "pause":
                self.engine.pause(True)
            elif action == "resume":
                if self.error or self.engine.s["account_halted"]:
                    return 409
                try:self.engine.pause(False)
                except ValueError:return 409
            else:
                return 404
            self.save()
            return 200


def make_server(bot, password, port=8080):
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
            if self.headers.get("Host", "").lower() not in allowed:
                self.respond(403, {"error": "Use the local dashboard address"})
                return False
            origin = self.headers.get("Origin")
            if origin is not None and origin != "http://" + self.headers["Host"]:
                self.respond(403, {"error": "Cross-origin request refused"})
                return False
            return True

        def cookie_name(self):
            return f"sentinel_session_{self.server.server_port}"

        def authenticated(self):
            try:
                cookie = SimpleCookie(self.headers.get("Cookie", ""))
                session = cookie.get(self.cookie_name())
                if session and secrets.compare_digest(session.value.encode(), session_token.encode()):
                    return True
            except (CookieError, ValueError):
                pass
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
                    self.respond(200, (ROOT / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
                else:
                    self.login_page()
                return
            if not self.permitted():
                return
            if self.path == "/api/status":
                self.respond(200, bot.status())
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
                "Set-Cookie": f"{self.cookie_name()}={session_token}; Path=/; HttpOnly; SameSite=Strict",
            })

        def do_POST(self):
            if not self.local_host():
                return
            if self.path == "/login":
                self.login()
                return
            if not self.permitted():
                return
            if self.headers.get("X-Bot-Action") != "1":
                self.respond(403, {"error": "Action header required"})
                return
            if self.path in ("/api/paper/accounts","/api/paper/select","/api/paper/risk","/api/paper/watchlist"):
                try:
                    length=int(self.headers.get("Content-Length","0"))
                    if not 0<length<=8192 or self.headers.get("Transfer-Encoding") or self.headers.get("Content-Type","").split(";")[0].strip()!="application/json":
                        raise ValueError("Invalid JSON request")
                    body=json.loads(self.rfile.read(length))
                    if type(body) is not dict:raise ValueError("Invalid JSON object")
                    if self.path.endswith("accounts"):result=bot.create_account(body)
                    elif self.path.endswith("select"):result=bot.select_account(body)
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
            code = bot.control(self.path.removeprefix("/api/control/"), self.headers.get("X-Paper-Account"))
            self.respond(code, {"ok": code == 200, "mode": "PAPER"})

    # Never expose phone mode on a LAN or public network.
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
    with scope_lease(scope_path(ROOT / "state" / "phone",feed,symbol,strategy,scanner)):
        bot = PhoneBot(feed, symbol,
                       review=make_review(),strategy=strategy,scanner=scanner)
        server = make_server(bot, password, int(os.getenv("BOT_PORT", "8080")))
        stop = threading.Event()

        def worker():
            while not stop.is_set():
                bot.tick()
                stop.wait(4 if bot.feed == "demo" else 30)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        print("Futures Sentinel · PAPER ONLY", flush=True)
        print(f"Open http://127.0.0.1:{server.server_port} in Chrome on this phone.", flush=True)
        print("Username: owner | password: the one you chose. Keep Termux running. Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping paper bot.")
        finally:
            stop.set()
            server.server_close()
            thread.join()

if __name__ == "__main__":
    main()
