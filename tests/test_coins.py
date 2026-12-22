import ssl, unittest
from urllib.error import URLError, HTTPError
from unittest.mock import patch
from market import parse_coins_candles, describe_feed_error, coins_candles
from phone import PhoneBot
from tempfile import TemporaryDirectory
import json

T=1735689600
def row(t, close=101):
    return [t*1000,"100","102","99",str(close),"4",(t+900)*1000-1]

class CoinsTests(unittest.TestCase):
    def test_completed_and_alignment(self):
        self.assertEqual(len(parse_coins_candles([row(T),row(T+900)],T+901)),1)
        with self.assertRaises(ValueError):parse_coins_candles([row(T+1)],T+1800)
        with self.assertRaises(ValueError):parse_coins_candles([row(T),row(T)],T+1800)
    def test_http_parses_valid_fixture_and_url(self):
        with patch("market.urlopen") as open_url:
            from io import BytesIO
            open_url.return_value.__enter__.return_value=BytesIO(json.dumps([row(T),row(T+900)]).encode())
            bars=coins_candles("BTC_USDT",0,T+901)
            self.assertEqual(len(bars),1)
            request=open_url.call_args.args[0]
            self.assertIn("https://api.pro.coins.ph/openapi/quote/v1/klines?",request.full_url)
            self.assertIn("symbol=BTCUSDT",request.full_url)
            self.assertIn("interval=15m",request.full_url)
            self.assertNotIn("Authorization",request.headers)
    def test_tls_is_not_bypassed(self):
        error=URLError(ssl.SSLCertVerificationError("test hostname mismatch"))
        self.assertIn("TLS certificate",describe_feed_error(error))
        with TemporaryDirectory() as path:
            bot=PhoneBot("coins",state_dir=path)
            bot.engine.pause(False)
            with patch("phone.coins_candles", side_effect=error):bot.tick()
            self.assertTrue(bot.status()["paused"])
            self.assertIn("TLS certificate",bot.status()["error"])
    def test_state_separate(self):
        with TemporaryDirectory() as path:
            a=PhoneBot("demo",state_dir=path)
            b=PhoneBot("coins",state_dir=path)
            self.assertNotEqual(a.state,b.state)
            self.assertEqual(b.status()["equity"],100)
            self.assertEqual(b.status()["feed"],"coins")
