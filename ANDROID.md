# Run Futures Sentinel directly on Android (no PC or cloud)
This is a phone-local paper simulator and browser dashboard, not a native APK. It uses Python's standard library plus the existing paper engine, so there is no pip install and no paid service required for the synthetic demo.

1. Install Termux from its official F-Droid listing: https://f-droid.org/packages/com.termux/ (official project instructions: https://github.com/termux/termux-app#installation).
2. Open Termux and enter:
   ```sh
   pkg update
   pkg install python git
   git clone https://github.com/romelpanganiban/futures-sentinel.git
   cd futures-sentinel
   python phone.py
   ```
   If you already cloned it, use `cd futures-sentinel && git pull` instead.
3. Choose a unique password of at least 16 characters when prompted. The password is not echoed and is not saved to the repo.
4. In Chrome on the **same phone**, open http://127.0.0.1:8080 . Login username: `owner`; password: your chosen password.
5. Tap **Start paper bot**. Try **Advance demo 30 bars** to test accelerated synthetic candles. This is virtual USDT, not actual exchange funds. Keep Termux running; to stop, return to Termux and press Ctrl+C. On restart, new entries start paused. Dashboard state is kept under the app's private Termux home directory; do not run multiple instances.
6. Later, if public MEXC market-data access is locally authorized, you can stop and relaunch with `MARKET_FEED=mexc MEXC_SYMBOL=BTC_USDT python phone.py`. This is still candle replay paper trading with all the limitations in README, never actual orders. AI review is optional and off by default.

Android may stop background processes, especially with the screen locked, low memory or battery optimizations. No guarantee of continuous execution. Do not rely on this phone-hosted research prototype to protect real positions. No keys, account integration, withdrawals, or live trading are needed for this version; native live execution remains locked. The browser server binds only to loopback and is not available to other network devices.

## Test
```sh
python -m unittest discover -s tests -p 'test_phone.py' -v
```
The other engine tests can be run with `python -m unittest discover -s tests -p 'test_bot.py' -v`. The desktop dashboard test requires separate FastAPI/httpx dependencies, unnecessary for Android mode.
