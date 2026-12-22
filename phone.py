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
from pathlib import Path

from advisor import make_review
from activity import FeedActivity
from multi import MultiTimeframeEngine
from engine import PaperEngine, Rules
from market import DEMO_START, demo_candle, mexc_candles, coins_candles, describe_feed_error

ROOT = Path(__file__).resolve().parent


class PhoneBot:
    def __init__(self, feed="demo", symbol="BTC_USDT", state_dir=None, review=None, strategy="baseline"):
        if feed not in ("demo", "mexc", "coins"):
            raise ValueError("Unsupported feed")
        if not re.fullmatch(r"[A-Z0-9]{2,20}_USDT", symbol):
            raise ValueError("Invalid symbol")
        if strategy not in ("baseline","multi") or (strategy=="multi" and feed!="coins"):
            raise ValueError("Multi strategy is available only with Coins.ph spot-proxy paper data")
        self.feed, self.symbol, self.review = feed, symbol, review
        self.strategy=strategy
        engine_class=MultiTimeframeEngine if strategy=="multi" else PaperEngine
        self.seconds=engine_class.bar_seconds
        self.lock = threading.RLock()
        self.state = Path(state_dir or ROOT / "state" / "phone") / (
            f"{feed}_{symbol if feed != 'demo' else 'DEMO'}" + ("_multi" if strategy=="multi" else "") + ".json"
        )
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.engine = engine_class(Rules(), json.loads(self.state.read_text()) if self.state.exists() else None)
        self.engine.pause(True)
        self.error = None
        self.last_poll = None
        self.activity = FeedActivity(candle_minutes=self.seconds//60)
        if feed == "demo" and not self.engine.s["history"]:
            for i in range(40):
                self.engine.process(demo_candle(i), allow_entries=False)
        self.save()

    def save(self):
        temp = self.state.with_suffix(".tmp")
        temp.write_text(json.dumps(self.engine.s, allow_nan=False), encoding="utf-8")
        os.replace(temp, self.state)

    def tick(self, count=1):
        with self.lock:
            self.activity.begin()
            processed=0
            try:
                last = self.engine.s["last_time"]
                if self.feed == "demo":
                    i = (last - DEMO_START) // 900 + 1 if last else 0
                    for j in range(count):
                        processed+=int(self.engine.process(demo_candle(i + j), self.review))
                        self.save()
                else:
                    if self.strategy=="multi":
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
            except Exception as exc:
                self.error = describe_feed_error(exc) + " New paper entries paused."
                self.activity.finish(processed,error=self.error)
                self.engine.pause(True)
                self.save()

    def status(self):
        with self.lock:
            data = self.engine.status()
            data.update(feed=self.feed, symbol=self.symbol if self.feed != "demo" else "DEMO_USDT",
                        error=self.error, ai_review=bool(self.review), last_poll=self.last_poll,
                        activity=self.activity.status(),server_time=int(time.time()),poll_interval=4 if self.feed=='demo' else 30)
            return data

    def control(self, action):
        with self.lock:
            if action == "live":
                return 403
            if action == "step":
                if self.feed != "demo":
                    return 400
                self.tick(30)
            elif action == "pause":
                self.engine.pause(True)
            elif action == "resume":
                if self.error:
                    return 409
                self.engine.pause(False)
            else:
                return 404
            self.save()
            return 200


def make_server(bot, password, port=8080):
    if len(password) < 16:
        raise ValueError("Choose at least 16 password characters.")
    expected = base64.b64encode(("owner:" + password).encode()).decode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never log headers, query strings or credentials.

        def respond(self, status, body, content_type="application/json", challenge=False):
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
                "connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
            if challenge:
                self.send_header("WWW-Authenticate", 'Basic realm="Futures Sentinel", charset="UTF-8"')
            self.end_headers()
            self.wfile.write(body)

        def permitted(self):
            supplied = self.headers.get("Authorization", "")
            # Compare bytes so malformed non-ASCII values cannot crash the request.
            if not secrets.compare_digest(supplied.encode(), ("Basic " + expected).encode()):
                self.respond(401, {"error": "Sign in required"}, challenge=True)
                return False
            return True

        def do_GET(self):
            if not self.permitted():
                return
            if self.path == "/":
                self.respond(200, (ROOT / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/status":
                self.respond(200, bot.status())
            else:
                self.respond(404, {"error": "Not found"})

        def do_POST(self):
            if not self.permitted():
                return
            if self.headers.get("X-Bot-Action") != "1":
                self.respond(403, {"error": "Action header required"})
                return
            # No request bodies are required or accepted by these local controls.
            if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
                self.respond(400, {"error": "No body expected"})
                return
            if not self.path.startswith("/api/control/"):
                self.respond(404, {"error": "Not found"})
                return
            code = bot.control(self.path.removeprefix("/api/control/"))
            self.respond(code, {"ok": code == 200, "mode": "PAPER"})

    # Never expose phone mode on a LAN or public network.
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    password = os.getenv("DASHBOARD_PASSWORD") or getpass.getpass("Choose dashboard password (16+ characters): ")
    if len(password) < 16:
        raise SystemExit("Password must have at least 16 characters. Run again.")
    feed=os.getenv("MARKET_FEED", "demo").lower()
    symbol=os.getenv("COINS_SYMBOL" if feed=="coins" else "MEXC_SYMBOL", "BTC_USDT")
    bot = PhoneBot(feed, symbol,
                   review=make_review(),strategy=os.getenv("BOT_STRATEGY","baseline").lower())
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
        thread.join(timeout=15)


if __name__ == "__main__":
    main()
