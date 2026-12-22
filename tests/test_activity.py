from unittest.mock import patch
import ssl
import unittest
import tempfile
import json
import time
from urllib.error import URLError
from engine import PaperEngine, features, analyze_features
from market import demo_candle
from phone import PhoneBot
from activity import FeedActivity

class ActivityTests(unittest.TestCase):
    def test_hold_reasons_and_filter_consistency(self):
        bot=PaperEngine()
        bot.pause(False)
        for i in range(300):
            bot.process(demo_candle(i))
            if i>=32:
                f,checks=analyze_features(bot.s["history"])
                self.assertEqual(features(bot.s["history"]),f)
                expected="LONG" if all(c["long"] for c in checks) else "SHORT" if all(c["short"] for c in checks) else "HOLD"
                self.assertEqual(f["side"],expected)
                self.assertEqual(bot.s["analysis_log"][-1]["signal"],expected)
                self.assertTrue(bot.s["analysis_log"][-1]["reason"])
        self.assertEqual(len(bot.s["analysis_log"]),120)
    def test_old_state_compatible(self):
        bot=PaperEngine()
        bot.pause(False)
        for i in range(140):bot.process(demo_candle(i))
        state=json.loads(json.dumps(bot.s)); state.pop("analysis_log")
        restored=PaperEngine(state=state)
        self.assertEqual(restored.s["balance"],bot.s["balance"])
        self.assertEqual(restored.s["trades"],bot.s["trades"])
        self.assertEqual(restored.s["history"],bot.s["history"])
        restored.process(demo_candle(140))
        self.assertEqual(restored.s["analysis_log"][-1]["time"],demo_candle(140).time)
    def test_poll_no_new_bar_then_error(self):
        with tempfile.TemporaryDirectory() as state:
            bot=PhoneBot("coins",state_dir=state)
            now=int(time.time())
            bot.engine.s["last_time"]=(now//900-1)*900
            with patch("phone.coins_candles",return_value=[]):
                bot.tick()
            a=bot.status()["activity"]
            self.assertEqual(a["successes"],1)
            self.assertIn("no new completed",a["events"][-1]["message"])
            with patch("phone.coins_candles",side_effect=URLError(ssl.SSLCertVerificationError("hostname"))):
                bot.tick()
            a=bot.status()["activity"]
            self.assertEqual(a["attempts"],2)
            self.assertEqual(a["errors"],1)
            self.assertEqual(a["events"][-1]["result"],"ERROR")
            self.assertTrue(bot.engine.s["paused"])
    def test_activity_bounded(self):
        a=FeedActivity()
        for _ in range(40):
            a.begin();a.finish(1)
        self.assertEqual(a.status()["attempts"],40)
        self.assertEqual(len(a.status()["events"]),24)
