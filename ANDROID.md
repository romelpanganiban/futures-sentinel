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
4. In Chrome on the **same phone**, open http://127.0.0.1:8080 . Use the Futures Sentinel sign-in page (not a browser authentication pop-up). Login username: `owner`; password: your chosen password. The local session expires when the bot restarts. If you previously saw repeated pop-ups, close the old tabs, update with `git pull`, and restart the bot. If a password was set through `DASHBOARD_PASSWORD`, it takes precedence over the interactive prompt; run `unset DASHBOARD_PASSWORD` before launching again to choose a new one.
5. Tap **Start paper bot**. Try **Advance demo 30 bars** to test accelerated synthetic candles. This is virtual USDT, not actual exchange funds. Keep Termux running; to stop, return to Termux and press Ctrl+C. On restart, new entries start paused. Dashboard state is kept under the app's private Termux home directory; do not run multiple instances.
6. Later, if public MEXC market-data access is locally authorized, you can stop and relaunch with `MARKET_FEED=mexc MEXC_SYMBOL=BTC_USDT python phone.py`. This is still candle replay paper trading with all the limitations in README, never actual orders. AI review is optional and off by default.

Android may stop background processes, especially with the screen locked, low memory or battery optimizations. No guarantee of continuous execution. Do not rely on this phone-hosted research prototype to protect real positions. No keys, account integration, withdrawals, or live trading are needed for this version; native live execution remains locked. The browser server binds only to loopback and is not available to other network devices.

## Custom paper accounts

Use the **Paper accounts** panel to create a named virtual account with your preferred starting balance (the default is still 100 USDT). Pause entries, wait until no position or pending order is open, then switch to the new account. Your previous history is retained separately. Switching starts paused, and only the currently selected account is evaluated. No real deposit or exchange key is needed. See [Paper accounts](README.md#paper-accounts-and-custom-starting-balances).

## Test
```sh
python -m unittest discover -s tests -p 'test_phone.py' -v
```
The other engine tests can be run with `python -m unittest discover -s tests -p 'test_bot.py' -v`. The desktop dashboard test requires separate FastAPI/httpx dependencies, unnecessary for Android mode.

## Alternative data source: Coins.ph spot proxy
If the MEXC connector fails, do not disable TLS or bypass regional controls. Use the independent Coins.ph spot-market data connector for research instead. No account, API key or deposit is required by this public endpoint. The simulator still estimates futures-style long/short outcomes, but spot prices cannot validate futures execution, funding, basis or liquidation. Verify actual feed availability on your phone.

Stop the old worker using Ctrl+C, then:
```sh
cd ~/futures-sentinel
git pull
python -c 'from market import coins_candles; print(len(coins_candles("BTC_USDT")))'
MARKET_FEED=coins COINS_SYMBOL=BTC_USDT python phone.py
```
A positive candle count confirms retrieval. If the diagnostic fails, do not proceed or bypass TLS. Report the error. The dashboard will identify this source as a spot proxy and start a separate $100 virtual wallet. It reads only 15-minute completed spot candles, and can pause on missing or stale data.

Reference: https://docs.coins.ph/rest-api/ (public quote API, Kline/Candlestick data).


## Market scan and decision logs
The market scan panel displays the last successful and attempted market-data checks, recent check results, last completed candle price, EMA, RSI, ATR and volume filters for both directions, and the precise reason for the last candle's strategy decision. A successful poll with no new completed candle is normal. Polls are not new strategy decisions. Activity checks are session-only; up to 120 recent candle decisions are recorded alongside your existing local paper state.

This is an observability-only update: no change to entry/risk rules, no API token cost, and no wallet reset. After stopping and updating the bot, new entries start paused as usual. Tap Start paper bot to resume. Any previously queued candidate is cleared on restart, as before.

## Optional multi-timeframe strategy (experimental, paper-only)
The existing baseline remains the default. A separate multi-timeframe account uses real completed 5-minute Coins.ph spot-proxy candles, aggregates only complete and contiguous 15-minute/1-hour bars, and starts with 100 virtual USDT:

```sh
cd ~/futures-sentinel
git pull
BOT_STRATEGY=multi MARKET_FEED=coins COINS_SYMBOL=BTC_USDT python phone.py
```

Only one server may run on port 8080. Stop the existing bot first; open the dashboard, wait for history to load (about 60 hours of 5-minute candles), and click Start paper bot. The 1h EMA 9/21 trend must agree with the original 15m setup filters; 5m price vs EMA 9 and 5m RSI (same directional ranges) must also pass. A valid 15m setup is eligible until the next 15m candle closes and can be queued only once. The simulated entry uses the next 5m candle open, stops/targets are evaluated with completed 5m candles, and 15m ATR is retained for risk calculation. There is no guarantee of more frequent or more profitable trades. All of the original spot-proxy and simulated fill caveats apply.

To return to the original baseline, stop the bot and launch:
```sh
BOT_STRATEGY=baseline MARKET_FEED=coins COINS_SYMBOL=BTC_USDT python phone.py
```
Each strategy retains its own balance, trade history and analysis logs. No original wallet reset. Restart clears pending entries as before. Network/data checks are still about every 30 seconds and AI review stays off unless enabled explicitly. Do not connect funds.


## Multi-coin scanner and equity stop

Stop the original bot with Ctrl+C after pausing and ensuring no paper position/pending order remains. Update to the branch containing this feature, then run:
```sh
cd ~/futures-sentinel
BOT_SCANNER=1 MARKET_FEED=coins BOT_STRATEGY=multi python phone.py
```
The scanner opens a separate paper account scope; prior single-market histories are not deleted. Login at http://127.0.0.1:8080. In **Market watchlist**, select a coin in **Add a market**, tap **Add coin**, repeat up to ten, remove any unwanted choices with ×, and press **Save watchlist**. No typing required. The list reads the selected provider’s active USDT markets; when listing discovery fails, the last retrieved list or unverified starter suggestions are labeled. Choose the paper account. In **Paper risk protection**, select 2:1 or 3:1 reward-to-risk and enter a minimum equity such as 80 USDT for a 100 USDT account. Save while paused/flat. Wait for a successful scan and press Start paper bot.

The scanner evaluates eligible markets with independent histories but only one shared account and at most one queued entry or open simulated position. If other coins meet the conditions during the open trade, they wait. Once the position closes, fresh still-qualifying signals can queue the next trade from the same funds, preferring a different qualifying coin, then ranking by relative volume. Expired signals and historical backlogs cannot trigger entries. Use **View market details** to see one coin’s RSI, EMA, ATR and filters, or Auto to follow the actual trading focus. The view selection never changes the active position or wallet. Failed/unsupported symbols are labeled and skipped; an active-market failure pauses entries. Coins.ph spot data is not MEXC futures data; STRK, INIT and ZEC support is unverified. No new data provider was added.

An equity-floor breach on valid completed-candle data closes the simulated position, clears pending entries and locks entries across all symbols, including after restart. To resume, review the loss, explicitly acknowledge the halt and lower or disable the floor, save, then press Start separately. Fees/gaps/missing data or device downtime can lead to larger losses; the floor is not a guaranteed balance. Fixed risk and daily caps are retained. The bot does not trade real funds.

To return to your prior single-symbol state stop the scanner when flat and launch the old command without BOT_SCANNER=1. Do not delete state files. See [README](README.md#multi-coin-watchlist-and-account-equity-protection-paper-only) for the full behavior.


## Hyperliquid perpetual futures data (no spot fallback)

The phone metadata check confirmed STRK, INIT and ZEC in Hyperliquid's perpetual catalog. Update this feature branch, then run the bot with the old account paused/flat and stopped:
```sh
cd ~/futures-sentinel
git pull --ff-only
BOT_SCANNER=1 MARKET_FEED=hyperliquid BOT_STRATEGY=multi python phone.py
```

Optional direct completed-candle test before launching the worker:
```sh
python -c "from market import hyperliquid_candles; print({s:len(hyperliquid_candles(s,interval='5m')) for s in ('STRK_PERP','INIT_PERP','ZEC_PERP')})"
```
A positive count for each symbol confirms actual retrieval; a missing or invalid candle must not be traded. Login at http://127.0.0.1:8080. It starts with STRK, INIT and ZEC perpetuals in the watchlist; use Add a market to change the list. The standalone Hyperliquid paper wallet starts at 100 virtual USDC; your former Coins.ph USDT account is preserved. Set the desired balance, 2:1/3:1 ratio and equity floor again in the new account. Start only after valid data checks. It still uses one shared wallet and only one position at a time.

Market data is real perpetual trade-price candles, not MEXC prices or spot fallback. Current mark, oracle and hourly funding are displayed with timestamps when available, for reference only: funding payments are not yet charged and stops are not mark-triggered. Actual funding-event accounting, liquidation, real fees and venue-specific execution remain to be modeled. Read-only queries only, no key/wallet, no real orders. Use public data only where permitted. See [README](README.md#hyperliquid-perpetual-futures-paper-data-android-and-windows).

## Smart scanner (automatic perpetual discovery + independent live exits)

Use this optional mode instead of manually adding up to 10 coins. First pause
the previous paper bot, wait until flat, and stop it with Ctrl+C. Update the
branch and install the one additional WebSocket dependency:

```bash
cd ~/futures-sentinel
git pull --ff-only
python -m pip install websocket-client
BOT_SCANNER=1 BOT_SMART=1 MARKET_FEED=hyperliquid BOT_STRATEGY=multi python phone.py
```

Open http://127.0.0.1:8080, username `owner`, with the dashboard password you
choose (16+ characters). Keep Termux running and internet connected. Smart mode
uses a new isolated paper wallet starting at 100 virtual USDC; existing
watchlist accounts are unchanged. Set the desired 2:1/3:1 ratio and minimum
equity (e.g. 80 for a 100 virtual account) again. Wait for both a successful
candle scan and a connected quote stream, then explicitly Start paper bot.

The scanner discovers the supported native perpetual catalog and screens by
24h turnover of at least 250,000 USD; to include every supported active perp
with valid volume metadata, optionally set `BOT_SMART_MIN_VOLUME=0` in the launch
command. Markets are analyzed in bounded rotating batches, not all at once.
Initial history loading may take several minutes or longer; watch the
discovered / eligible / checked / warmed / current coverage counters. Current
market analysis is based on closed 5m, 15m and 1h candles. One pending candidate
or open trade shares one paper balance. A separate BBO WebSocket evaluates
entries/exits, net estimated P&L and equity floor on fresh quotes, not on the
next candle. It monitors only the queued or held symbol; the scanner uses
bounded public REST requests for candles. Internet stalls or Android
background restrictions can delay or miss events; reconnect uses the next
current quote, not fabricated historical fills. Stale data pauses new entries.
No real money or exchange account is connected.

To return to the old custom watchlist, first pause and wait until flat, then
Ctrl+C and launch the earlier command without `BOT_SMART=1`. The prior wallet
and history remain available. No need to delete any state files.

## MEXC $10 readiness inspection (separate from paper mode)

The new readiness script runs on Windows or Termux; no dependency or API key
is needed for the local estimate. Stop a running paper server or use a separate
terminal session.

```bash
python mexc_preflight.py --capital 10 --floor 8 --symbol STRK_USDT
python mexc_preflight.py --capital 10 --floor 8 --symbol STRK_USDT --public
python execution_rehearsal.py
```

The first command is offline, the second reads public MEXC contract/ticker
data only, and the third runs a temporary offline order lifecycle rehearsal.
A network error must not trigger a fallback or real orders. The current
Philippine venue authorization and account eligibility are unverified; MEXC
does not offer an API sandbox. The actual live order lock is unchanged, and
no deposit is necessary for these checks. Read-only account inspection
details and caveats are in README.md. Never share API secrets or enable
trade/withdrawal permissions for inspection.

## Experimental MEXC-native smart paper mode

Use this separate public MEXC USDT perpetual wallet only for research;
Hyperliquid smart and old watchlist accounts remain available. Pause and wait
until flat before switching. In Termux:

```bash
cd ~/futures-sentinel
git switch main
git pull --ff-only
BOT_SCANNER=1 BOT_SMART=1 MARKET_FEED=mexc BOT_STRATEGY=multi AI_REVIEW=off python phone.py
```

Before launching, optionally run `python mexc_smart.py --check STRK_USDT`
to test the public catalog, candles and depth on your own network.
MEXC mode uses standard-library HTTPS polling; it does not require
websocket-client. Open the local dashboard and wait for quote feed and
candle coverage before manually starting paper entries. A separate quote
worker checks open paper positions about every 2 seconds plus request
latency, with bounded rotating candle batches. Full current market coverage
and fill timing are not guaranteed; check the displayed counts and latency.
The virtual account can be configured to 10 USDT with an 8 USDT floor, while
flat. Fees use the published 0.08%/side API taker estimate, plus modeled
slippage; funding is excluded. Android may suspend background networking.
If the venue is unreachable, pause and report the error; do not bypass
access restrictions. No account connection or real orders.

## Optional unattended paper recovery and Telegram alerts

For the native MEXC smart paper mode, after merging/pulling:

```bash
BOT_SCANNER=1 BOT_SMART=1 MARKET_FEED=mexc BOT_STRATEGY=multi AI_REVIEW=off BOT_AUTO_RECOVER=1 BOT_TELEGRAM=0 python phone.py
```

Auto-recovery is opt-in, only for specified temporary depth failures while
flat after explicit manual start. Three distinct recent quotes and a
successful closed-candle request after the fault are required. Manual pause,
an interrupted held/pending position, daily/equity protection, data/access
problems, scanner failure, account changes or restart still require manual
review. Held paper positions remain monitored on fresh quotes if the
process and network work; Android background suspension cannot be
overcome by this recovery logic. Do not treat a phone's background session
as guaranteed risk protection.

Optional Telegram setup in README.md uses `python paper_alerts.py --discover-chat`
and `python paper_alerts.py --test-alert`; enter the bot token only into its
local masked prompt. Then replace `BOT_TELEGRAM=0` with `BOT_TELEGRAM=1` in
the launch command. Notifications include virtual trade/safety events
only and do not accept remote commands. They may be delayed, lost or
duplicated during outages; inspect dashboard queue/lost counts. No funds
or live exchange orders connected.

## Two-position paper portfolio (MEXC smart only)

Run the same native MEXC launch command above. While paused and fully flat,
open **Paper risk protection**, set a positive equity floor, choose
**2 · Shared portfolio** under Simultaneous positions, and save before starting.
Single position is still the default; the selection persists per paper account.
Two symbols can share one wallet with admission ceilings of 32% margin per
position, 64% in total, 1% planned loss per entry, 2% combined reserved risk,
and the existing 3% daily loss budget and 2x leverage. Sizes may be smaller.
Both stop/target quotes appear in the dashboard. Quote polling rotates between
symbols, approximately 2 seconds plus latency per request, not per symbol.
Combined equity protection cancels the candidate and latches every paper exit
until a valid sufficiently liquid quote arrives. It cannot guarantee a floor
through outages or gaps. Do not restart an older revision while the portfolio
has open positions. Funding and liquidation are not modeled; no real funds
or orders are connected.

### Manually close MEXC smart paper positions

In the updated dashboard, choose **Close all paper positions** in Paper risk
protection, or close a specific symbol under Open paper positions, and
confirm. New entries pause and the exit request persists. Keep Termux
running and wait for a valid sufficiently liquid quote to complete each
simulated exit. Only after all positions close can you edit risk settings
or change paper accounts. No real exchange order is sent.

If **Start paper bot** fails, check the inline message in Bot controls
for the HTTP status and refusal reason. The server still enforces the same
market-data, pending-exit and risk checks. If the message reports a control
save failure, keep entries paused and check storage access/free space.

### Optional chart strategy test
On the MEXC smart paper dashboard (same feature on Windows), pause entries,
wait until flat, then choose **Paper risk protection → Paper chart strategy**.
A (baseline) shows experimental checks without using them for trading; B
requires the original nine checks plus 15m confirmed structure, active fair
value gap and room to the estimated target. Save, review the settings, and
explicitly start the paper bot when data is healthy. No new launch environment
variable, package or paid API is required. See README for heuristic definitions
and comparison limitations. Real orders remain locked; if MEXC data is
unavailable, do not bypass the feed or risk checks.

### Run the parallel RSI/EMA versus FVG/SMC comparison on Android

Stop the ordinary paper bot after pausing and resolving its open positions.
In Termux, in the updated repository:

```bash
cd ~/futures-sentinel
git switch main
git pull --ff-only
python compare.py --run-id week1
```

Open http://127.0.0.1:8081 in your phone's local browser. Username `owner`;
choose the dashboard password in Termux. When the shared data feed is healthy,
select **Start both accounts**. Each begins with 100 virtual USDT; no deposit
or key is needed. The dashboard compares separate wins/losses, P&L and
drawdown, and requests paper exits when the fixed seven-day window ends.
Reopen the same run with the same command after a phone restart, then manually
resume eligible accounts; the original deadline is retained. Keep the process
and internet connection running; a network fault pauses new entries, and
valid data is necessary to close any open positions. If the MEXC public API is
not accessible on the phone, use a permitted working connection/device or
leave the run paused; do not bypass access restrictions or switch to spot.
The usual `phone.py` accounts at port 8080 are not shared with this separate
comparison. See README for fixed parameters and research limitations.

### Comparison upgrade: charts, breakdown and private alerts

To update the current experiment, pause new entries, stop the process,
pull the updated main branch, then run the same run ID:

```bash
cd ~/futures-sentinel
git switch main
git pull --ff-only
python compare.py --run-id week1 --telegram
```

Use the locally prompted Telegram token/private chat ID; never paste them
in GitHub or conversations. Review alert status in the dashboard and resume
eligible wallets after the feed is healthy. Your existing week1 balances,
positions and deadline persist. During the restart, no paper exits can be
monitored until the process and quotes return. Your original B still uses
12 checks; the new sweep and order-block information appears as chart/entry
observations. New entries have saved chart snapshots and result breakdowns.
For a separate new 14-check B experiment use
`python compare.py --run-id week2 --enhanced-smc --telegram` after the
current comparison, not the existing run ID. See README for heuristic
definitions. If data remains unavailable, keep entries paused.

### Three-way comparison on Termux

After pulling the update, pause/stop the previous process if it uses port 8081
(or choose another port). A new run ID creates three isolated virtual wallets,
without replacing previous results.

```sh
python compare.py --run-id threeway1 --three-way --reward-risk 2 --telegram
```

Open http://127.0.0.1:8081 on your phone and start all accounts once the market
feed is healthy. Use the same run ID when restarting. Omit --telegram for
testing without alerts. See README for the exact entry rules and limitations.

### Flexible 5m FVG comparison on Termux

Finish the existing seven-day experiment before starting this separate
five-wallet paper experiment. Pull the updated code, then run:

```sh
python compare.py --run-id flex5m1 --flexible-smc --reward-risk 2 --telegram
```

Open http://127.0.0.1:8081, wait for healthy public market data, then start
the accounts. The new D/E accounts test a closed 5m FVG retest with optional
sweep/order-block evidence; A/B/C rules and historical run files are unchanged.
Use the same run ID on restart. Omit --telegram if not configured. See README
for the exact gates and paper-model limitations. No real orders.

### AMD and ICT paper comparison on Termux

After the prior experiment finishes and its paper positions have closed,
pull the updated code and start a fresh seven-wallet run:

```sh
python compare.py --run-id amdict1 --amd-ict --reward-risk 2 --telegram
```

Open http://127.0.0.1:8081, wait for healthy feed and start the accounts.
Wallet F tests AMD (range, sweep, expansion and confirmed entry), G tests
an ICT-inspired swing sweep, displacement and FVG setup. A–E are unchanged;
F/G include premium/discount entry filtering and separate statistics.
Use the same ID when restarting. Omit `--telegram` if alerts are not
configured. This is paper only; see README for exact rules and limitations.

### View the PC's running comparison from the phone

If the bot runs on the PC, do **not** start a second bot on Android. Use
the private read-only remote dashboard described in the README section
"Check the PC comparison from an Android phone". Install Tailscale on both
devices, sign into the same private tailnet, and have the PC owner set up
Serve against the optional loopback viewer on port 8082. Open the PC's
private HTTPS Serve address in Chrome on your phone and log in with the
PC dashboard password. The phone reads the same running wallets and trade
history, and cannot change account controls. Closing Chrome does not reset
the PC experiment. The PC must remain running and online; if you restart
Sentinel on the PC, use the exact same run ID and resume there.
