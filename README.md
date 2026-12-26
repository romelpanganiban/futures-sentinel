# Futures Sentinel — v0.1 (paper-only)
Personal USDT-perpetual trading research bot. Designed for a Windows computer with a browser dashboard. Phone monitoring can be added over a trusted encrypted private network. **This release cannot transmit real orders.** No MEXC API key is needed or accepted by the app.

## Development roadmap
See [ROADMAP.md](ROADMAP.md) for feature status, development priorities, acceptance criteria and live-trading readiness gates.

## Run on Android
For direct phone operation without a PC or Codespaces, see [Android setup](ANDROID.md). The phone runner uses the Python standard library and binds only to Android loopback. Paper-only.

## Start on Windows
1. Install Python 3.11 or newer from https://www.python.org/downloads/ if it is not already installed.
2. Extract this archive to a non-shared folder. Open PowerShell in the `futures-sentinel` folder.
3. Run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
   ```
   This one-time process-scoped policy setting only applies to the launched PowerShell, and does not change your system policy. Alternatively run `py -3 -m venv .venv`, `..venv\Scripts\python.exe -m pip install -r requirements.txt`, then set DASHBOARD_PASSWORD securely and run `..venv\Scripts\python.exe app.py`.
4. Choose a unique password of at least 16 characters when prompted. Open http://127.0.0.1:8080 in your computer browser. Username: `owner`; password: the one you just set.
5. Press **Start paper bot**. Demo mode uses generated synthetic candles (not market prices); the displayed balance is virtual. Advance demo 30 bars to speed up simulation. Pause entries keeps existing simulated protective stops active. The bot automatically starts paused on restart. Ctrl+C terminates it; no protective processing happens while it is offline.
6. To start again, repeat step 3. State is stored locally in `state/`, separately by source and symbol. Never run two instances against the same state.

## Paper accounts and custom starting balances

The dashboard's **Paper accounts** panel lets you create a separate named virtual account with a custom starting balance (for example, 100, 500, 1,000, or 5,000 USDT), and compare its equity, net P&L, closed trades and drawdown with other accounts for the same market/feed/strategy. The amount is virtual only, not a deposit. The original account still starts at 100 USDT and retains its previous history.

1. Sign in, enter an account name and starting virtual balance, then press **Create paper account**.
2. To switch, pause entries and wait until there is no open paper position or pending order. Press **Switch** beside the account and confirm. The selected account starts paused; review the feed and press **Start paper bot** when ready.
3. Only the selected account is evaluated. Archived accounts are not monitored; preserve exports/backups of the state folder. State and the active account persist across restart, separately for each feed/symbol/strategy and Windows/Android runner. Account switches never reset or top up an existing wallet.
4. The original risk caps remain unchanged; account-specific target ratio and optional equity floor are configurable. P&L is computed against each account's stored starting balance, not the new account's balance. An OS-level process lock rejects another running bot using the same state scope. There is no real-money integration.

## Multi-coin watchlist and account equity protection (paper-only)

Opt in to watchlist mode while the old bot is stopped and has no unresolved paper position. It has a **separate** paper wallet and state scope per feed and strategy; existing single-market accounts and trade histories are retained. The initial watchlist contains BTC_USDT for Coins.ph/MEXC, and STRK_PERP, INIT_PERP, ZEC_PERP for Hyperliquid; use the dashboard to save one to ten unique USDT symbols.

Windows (PowerShell):
```powershell
$env:BOT_SCANNER="1"
$env:MARKET_FEED="coins"
$env:BOT_STRATEGY="multi"
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```
Android (Termux):
```sh
cd ~/futures-sentinel
BOT_SCANNER=1 MARKET_FEED=coins BOT_STRATEGY=multi python phone.py
```

1. Sign in and keep entries paused. In **Market watchlist**, choose a coin from the **Add a market** dropdown, tap **Add coin**, repeat up to ten, remove unwanted selections with ×, then tap **Save watchlist**. The dropdown reads the active market listing from the selected provider (Coins.ph exchange information, MEXC perpetual contract details, or Hyperliquid perpetual metadata), refreshed at most every five minutes; if discovery fails, last retrieved choices or unverified starter suggestions are labeled. Listing availability does not guarantee candle availability. Existing unlisted selections are retained and can be removed. Unsupported or stale markets are shown separately and skipped. STRK, INIT and ZEC are not confirmed on Coins.ph. Do not bypass network or regional access restrictions.
2. In **Paper accounts**, choose or create a virtual wallet. In **Paper risk protection**, select **2:1 or 3:1** gross target-to-stop distance and enter an optional absolute minimum account equity (USDT), e.g. 80 on a 100-unit paper account (USDT or USDC according to mode). Blank disables the floor. The existing default ratio is 2:1; legacy wallets have the floor disabled. Settings are stored per account, not shared across wallets.
3. Wait for a successful data check, then start the paper bot. It scans complete 5m candles in multi-timeframe mode (1h trend/15m setup/5m timing) or complete 15m candles in baseline mode. Each market has independent history and filters; one shared wallet permits at most one queued entry or position. All filters and risk gates must pass. Simultaneous candidates are ranked by highest relative volume (symbol name breaks ties), a transparent **experimental heuristic**, not a proven predictor. While a position or candidate is active, other markets keep being evaluated but cannot open positions. After the active position closes, the bot rechecks fresh signals and prefers another qualifying market over immediate re-entry on the just-closed coin. The next entry uses the same wallet and next valid candle, regardless of LONG or SHORT. Expired signals are never queued from backlog. The **View market details** dropdown shows only one selected coin’s indicators/filters at a time (or Auto follows the bot’s actual focus) and never changes the trading focus. An active-market failure pauses entries and cannot fabricate an exit. Healthy unrelated markets may still be scanned.
4. The equity floor includes realized balance and the modeled P&L and exit costs of the open position. Entry budgets cannot exceed available headroom. At or below the floor the simulator cancels pending entries, closes a position using matching valid candle data and latches the account stopped across the watchlist. An adverse gap is filled at the next available open with modeled slippage and may overshoot the floor. The lock persists across restart and requires manual acknowledgement, a lower or disabled floor, and a separate Start action. It is **not a guaranteed minimum balance** or real-time exchange protection; no processing occurs while offline and data gaps may prevent an exit.
5. Change settings or watchlist only while paused and flat. To return to the original single-market scope, stop this bot, set BOT_SCANNER=0 (or omit the inline setting on Android), then start the original feed/strategy/symbol. Do not abandon an open paper position when switching scopes.

The existing per-trade risk cap (1%), daily realized loss cutoff (3%), leverage cap (2x), sizing, fee/slippage estimates, and live-order lock remain unchanged. The selected ratio is **gross price distance**, not guaranteed net-dollar payoff, and funding is not simulated. Compare 2:1 and 3:1 using separate paper accounts and out-of-sample results. Android/Windows on-device validation and actual supported pairs remain to be checked.

## Phone access on your own computer
The simplest first test is on the computer. For phone access, connect your computer and phone to a trusted encrypted private network (for example a private device-to-device VPN) and allow only the phone's private VPN IP in your OS firewall. For the first paper-only LAN experiment, you may instead use an isolated, trusted local network, but Basic Authentication over plain HTTP is not encrypted. Do not expose port 8080 to the internet, forward the router port, or disable your firewall.

With the private network configured, set the following in PowerShell (replace the placeholder with the actual **computer's private VPN IP**, not a public IP):
```powershell
$env:BOT_HOST="YOUR_COMPUTERS_PRIVATE_VPN_IP"
$env:ALLOW_PRIVATE_NETWORK="yes"
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```
Open `http://YOUR_COMPUTERS_PRIVATE_VPN_IP:8080` on your phone, login with owner and your password, and bookmark it. The computer must remain powered on, awake, connected and running the bot. If the computer is asleep/off, the phone dashboard and trading worker stop. The app does not provision a VPN, firewall or remote server for you.

## Hyperliquid perpetual futures paper data (Android and Windows)

Use this opt-in independent futures market-data source for paper research instead of spot proxy prices. Your phone's public metadata check returned STRK, INIT and ZEC; actual candle retrieval and device operation still require verification. No exchange account, connected wallet, API key, private signing or order submission is used. Public information endpoints only; do not bypass local restrictions or assume provider authorization for real trading.

Stop the previous bot after pausing and waiting until flat. On Android:
```sh
cd ~/futures-sentinel
BOT_SCANNER=1 MARKET_FEED=hyperliquid BOT_STRATEGY=multi python phone.py
```
On Windows PowerShell:
```powershell
$env:BOT_SCANNER="1"
$env:MARKET_FEED="hyperliquid"
$env:BOT_STRATEGY="multi"
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```
The starting dropdown watchlist is STRK_PERP, INIT_PERP, ZEC_PERP. Add/remove supported perpetual markets using the dropdown (case-sensitive provider tickers, e.g. BTC_PERP or kPEPE_PERP). Completed 5m perpetual trade candles feed the 1h/15m/5m strategy; baseline mode reads 15m perpetual trade candles. For a single market use `MARKET_FEED=hyperliquid HL_SYMBOL=STRK_PERP BOT_STRATEGY=multi` without scanner mode. Each feed/strategy/scope has an independent paper account; Hyperliquid uses USD-style contract prices and a **virtual USDC** wallet. Original Coins.ph/MEXC USDT state is preserved. The new wallet starts at 100 virtual USDC, ratio 2:1 and equity floor disabled; set a custom amount, ratio and optional floor while paused/flat.

No spot fallback: failed/stale markets are skipped and active-market data failure pauses entries. Watchlist shares one wallet and one position. The public perpetual metadata list supplies the dropdown; the optional current mark/oracle/funding reference snapshot refreshes at most every 60 seconds, is timestamped, and is hidden when stale or failed. Funding rate is displayed per hour, **not accrued in paper P&L**. The simulated strategy, exits and account equity floor still use completed trade-price candles and existing fee/slippage assumptions (not venue-specific fee schedules). Historical funding-event accounting, mark-triggered exits/liquidation and contract rounding remain unimplemented. Never rely on the simulator to protect a real position.

Official docs: [perpetual metadata and asset contexts](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals), [candle snapshots](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint), [contract specification](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/contract-specifications), [funding](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding). Tests use fixtures, not exchange accounts.

## Experimental multi-timeframe paper strategy
Set `BOT_STRATEGY=multi MARKET_FEED=coins COINS_SYMBOL=BTC_USDT` for spot-proxy research or use the Hyperliquid perpetual data mode above. The separate virtual account uses complete 5m candles from the selected feed to derive 1h trend and 15m setup, with 5m price/RSI timing and 15m ATR risk. Baseline remains default, and its wallet is separate. See [Android setup](ANDROID.md#optional-multi-timeframe-strategy-experimental-paper-only). No live orders or validated performance.

## Market scan logs
The dashboard shows feed checks (actual local time), completed candle analyses (UTC), the current technical indicators, individual long/short entry filters, reasons for HOLD or other gates, and pending candidates. Poll logs are session-only; candle analysis logs are retained locally. The update adds observability without changing the baseline trading rules or resetting existing paper state.

## Alternative: real spot-price research proxy
The Coins.ph public spot candle connector is available via `MARKET_FEED=coins` and `COINS_SYMBOL=BTC_USDT`. It uses real spot prices in a simulated futures-style model, not actual futures market data; no credentials or real funds. See [Android setup](ANDROID.md#alternative-data-source-coinsph-spot-proxy). The connector was tested with fixtures; actual network access must be verified locally.

## Next: public MEXC paper feed, not live trading
Philippine SEC advisory (August 2025) named MEXC among unregistered crypto platforms: https://www.sec.gov.ph/wp-content/uploads/2025/08/2025Advisory-UnregisteredCryptoPlatforms.pdf . Check current local authorization and access before using any MEXC service. Do not circumvent regional controls. The public feed code follows the documented API and is provided for permitted use; it was not connected to MEXC in the build environment.

If public market-data access is permitted:
```powershell
$env:MARKET_FEED="mexc"
$env:MEXC_SYMBOL="BTC_USDT"
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```
Only public completed 15-minute candles are requested. You can change the USDT futures symbol before starting. Open positions use simulated fills; each candle timestamp is UTC. The bot refuses incomplete, stale or missing candle sequences and clears pending entries when an error pauses it. It backfills history without opening trades on old candles. When restarted it starts paused; review the data and positions before starting new entries.

This is candle-based forward paper replay, not a live fill simulator: an entry priced at a candle's open is evaluated only after that candle completes, so reported fills can differ materially from achievable execution. No live market data was verified here, no profitability or forecast accuracy is established, and demo trades should not be used to estimate returns.

## Optional AI veto (off by default)
The default entry strategy is deterministic EMA(9/21), RSI, ATR and volume filtering. An optional OpenAI Responses API reviewer uses only numeric features from candidate setups. It may veto a candidate; it cannot modify trade size, stop, leverage, or place an order. Do not assume a model's review improves returns. If the reviewer errors or returns anything except exactly ALLOW, the entry is skipped. It is not a trained prediction model. News analysis and Telegram notifications are future work. AI API access is billed separately from ChatGPT.

Set `AI_REVIEW=on`, `OPENAI_MODEL` to an available model you choose, and supply `OPENAI_API_KEY` securely as a process environment variable. Do not commit secrets or paste them into chats, screenshots, or source files. For example, in PowerShell:
```powershell
$env:AI_REVIEW="on"
$env:OPENAI_MODEL="YOUR_AVAILABLE_MODEL"
$secure = Read-Host "OpenAI API key" -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try { $env:OPENAI_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```
AI gets no exchange keys or wallet information. Set AI_REVIEW=off for zero model calls. The optional model endpoint was not exercised with real credentials.

## Paper risk assumptions
- Starting balance: 100 simulated USDT. Maximum leverage 2x; calculated isolated margin, capped at 35% of wallet. One position at a time.
- Planned per-trade risk: at most 1% of wallet, including estimated stop slippage and fees, subject to remaining daily budget. Stop distance: max(1.5 ATR, 0.3% of entry). Gross target 2x stop distance by default; 3x is configurable per paper account.
- Taker-fee estimate: 0.05% each way; slippage estimate: 0.05% each fill. These are editable research assumptions, not a guarantee of account fee rates or execution.
- Daily loss cutoff 3% of the UTC day's starting marked equity, evaluated using booked P&L/fees; no new entries once the threshold is hit. Existing stops remain active; loss can exceed target during gaps or downtime. Day boundary accounting for overnight positions is approximate.
- Conservative assumption when stop and target are both touched within the same candle: stop first (unless the open crosses a level). Gaps can exceed planned risk. No funding, liquidation/maintenance margin, bid–ask market depth, latency, partial fills, contract rounding, or real TP/SL execution is modeled. Simulated equity can become negative under severe gaps; this is not a liquidation model.

## Tests
Install dev requirements and run:
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
Unit tests use generated fixtures, including loss limits, conservative stop/target handling, pause, state reload, AI veto, MEXC response parsing, order preview and its signing algorithm. Integration test exercises authentication, dashboard serving, start/pause, simulated trades, and refusal to activate live mode. No exchange order or network API calls are made in tests.

## Live readiness / future implementation
The release is **integration-ready, not production-live-ready**. `mexc_adapter.py` prepares a documented futures opening-order payload with isolated mode, contract-size rounding down, leverage eligibility, stop/take-profit and client ID, and signs a preview with dummy keys. It intentionally has no network write function; `LiveExecutionLocked` always rejects execution. There is no flag or UI switch that can bypass this restriction.

Before adding actual live execution:
1. Verify local authorization, exchange API eligibility, KYC, product/pair availability, and account position mode. Use separate account/subaccount if appropriate, no withdrawal permissions, scoped trading permissions, IP allowlist where supported.
2. Validate public contract metadata (minimum contract volume, tick size, fees, maintenance margin, country limits) and add a signed read-only balance/position/order reconciliation adapter. Test connectivity without order permissions.
3. Build an exchange execution state machine: persist unique intents before sending, never blindly retry ambiguous POSTs, reconcile by external order ID, handle partial fills, reject duplicates, detect out-of-band changes, confirm exchange-native TP/SL coverage, urgently stop new orders on any uncovered position. Add reduce-only closing, exchange protection verification and a safe recovery procedure. Exchange order API accepts real orders; MEXC does not offer an API sandbox.
4. Implement realistic historical and forward paper testing including funding, contract granularity, spreads, liquidation risk, latency/partial fills and market gaps. Record out-of-sample performance after costs, at least 50–100 closed trades across conditions; evaluate max drawdown, payoff, profit factor, and failure handling. A small sample cannot prove an edge.
5. Security/operational review: HTTPS or encrypted private network, encrypted secrets and access restrictions, daily limits, durable reconciliation, restart/crash recovery, and emergency/manual controls. Confirm independently before ever using real funds. Never assume a stop guarantees your intended loss.
6. Require user's separate affirmative approval after testing, review and local authorization. Do not enable live order submission based solely on a paper win rate.

## Reference documentation
- MEXC futures API: https://www.mexc.com/api-docs/futures/integration-guide
- Public candles: https://www.mexc.com/api-docs/futures/market-endpoints/get-candlestick-data
- Contract details: https://www.mexc.com/api-docs/futures/market-endpoints/get-contract-info
- Place order: https://www.mexc.com/api-docs/futures/account-and-trading-endpoints/place-order
- External order ID lookup: https://www.mexc.com/api-docs/futures/account-and-trading-endpoints/get-order-by-external-id
- API scope and production-only environment: https://www.mexc.com/mexc-api
- OpenAI: https://developers.openai.com/api/docs/guides/text

## Source layout
`engine.py`: simulation/risk engine; `scanner.py`: shared-wallet watchlist and per-symbol scans; `market.py`: synthetic and public data; `advisor.py`: optional AI veto; `mexc_adapter.py`: no-write preview/signing; `app.py`: worker + private authenticated API; `static/index.html`: mobile dashboard; `tests/`: automated tests. Dockerfile provided for optional later deployment (bind host port only to private interface).

## Smart perpetual scanner + live paper execution (opt-in)

**Experimental research only. No exchange account, API key or orders.** This mode
uses Hyperliquid's supported native perpetual universe (not spot, MEXC or other
perp DEX namespaces). It discovers active markets every 60 seconds and applies
a default 24-hour notional turnover filter of 250,000 USD. Set
`BOT_SMART_MIN_VOLUME=0` to include every supported active market with valid
turnover metadata. Invalid/delisted symbols or missing statistics are skipped.
This is a liquidity heuristic, not an investment recommendation.

Android (Termux), after pausing and closing any previous paper position, then
stopping the old process and updating the repository:

```bash
python -m pip install websocket-client
BOT_SCANNER=1 BOT_SMART=1 MARKET_FEED=hyperliquid BOT_STRATEGY=multi python phone.py
```

Windows, use the project's virtual environment (install updated requirements):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:BOT_SCANNER="1"
$env:BOT_SMART="1"
$env:MARKET_FEED="hyperliquid"
$env:BOT_STRATEGY="multi"
$env:DASHBOARD_PASSWORD="choose-your-own-16-plus-character-password"
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8080
```

- **One wallet, one position:** dedicated Smart mode paper account scope, separate
  from manual watchlist and all older accounts. Starts at 100 virtual USDC, 2:1
  gross reward:risk and disabled equity floor. Set the desired virtual balance,
  ratio and floor again while paused and flat. Existing balances are untouched.
  Omit `BOT_SMART` (or set it to 0) to run the manual 1–10 watchlist again; never
  abandon an unresolved simulated position by changing modes.
- **Automatic universe:** no manual list is needed. REST candle snapshots use
  fair rotating batches (up to 210 estimated provider weight per attempt,
  15-second wait between attempts, at most four parallel requests). Coverage
  takes multiple batches; the first history warm-up may take several minutes
  or longer. Not all markets are checked on the same candle, and the bot can
  miss signals. The dashboard shows discovered, eligible, attempted, warmed
  and current-candle counts, up to 40 overview rows and a market detail dropdown.
  At most 512 indicator histories are kept in memory; very large universes may
  require rewarming. The metadata filter and spread threshold (0.30%) are
  experimental. HTTP 429 pauses entries with a 60-second backoff.
- **Entries:** unchanged 1h trend / 15m setup / closed 5m timing filters and
  shared risk limits. Only a fresh, contiguous signal in the current completed
  five-minute candle can queue a candidate; never use warm-up or catch-up
  history to trade. Relative volume ranks the currently checked candidates.
  Consumed setups are stored per account and symbol, including skipped/vetoed
  candidates. The selected candidate waits up to 15 seconds for a fresh BBO
  (best bid and offer) quote; long entries use ask, short entries use bid,
  plus the existing simulated slippage; order size is capped by displayed
  entry-side quote size. Existing opening gap and risk gates remain.
- **Position monitor:** independent public WebSocket worker subscribes to the
  queued/held symbol's BBO. It does not wait for the next completed candle and
  is not blocked by REST network requests or optional AI review. Each valid,
  timestamped, non-duplicate quote evaluates the simulated stop, target,
  estimated net P&L and account equity floor. Long exits use bid; short exits
  use ask, plus modeled slippage and fee. Dashboard refreshes about every 2.5s
  (server evaluates every valid received quote). At position close, the scanner
  rechecks eligible fresh candidates on its next batch, using the same wallet.
- **Failure behavior:** disconnect, stale/unavailable held quote or stale
  scanner data pause new entries; the open simulated position remains tracked.
  The monitor reconnects and uses the next valid current quote to evaluate
  exits even while entries are paused. No invented fills for missed ticks or
  candle replay. A 15-second quote freshness threshold can pause quiet markets
  even with an otherwise connected socket. Restart pauses new entries and
  resumes monitoring saved exposure. Explicitly review and resume after errors;
  data gaps can overshoot the stop/equity floor. Stop the old process only
  after flat before switching modes.
- **Simulation limits:** displayed BBO and fixed cost assumptions are not
  guaranteed fills; full exit depth, exact maker/taker fees, funding settlement,
  liquidation and venue-specific contract rounding are not modeled. Local
  clock accuracy and phone connectivity/background execution matter. No
  profitability or hard minimum balance is guaranteed. Smart mode does not
  substitute spot prices or make real orders.

Official public endpoints: [WebSocket subscriptions](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions),
[rate limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits).

## MEXC execution-readiness foundation ($10 cap; no real orders)

MEXC was identified by the Philippines SEC in its August 2025 advisory on
unregistered platforms. Being able to open its app does not establish
authorization; current authorization and actual API eligibility must be
independently verified. MEXC's official API FAQ states that its exchange API
connects to the live environment, with no sandbox. This update therefore
**does not enable real orders or add a live-mode flag**. The paper modes and
existing wallets remain unchanged.

Use the new local, standalone preflight script to check the proposed trial
risk envelope. No network request or credentials are used by default:

```bash
python mexc_preflight.py --capital 10 --floor 8 --symbol STRK_USDT
```

Optional public market check (no credentials, no account changes):

```bash
python mexc_preflight.py --capital 10 --floor 8 --symbol STRK_USDT --public
```

The report separates the hypothetical trial cap from real account balances.
At 10 USDT, current 2x / 35% margin settings cap notional at 7 USDT before
fees/other limits, with at most 0.10 USDT planned risk per trade and 0.30 USDT
initial daily risk budget. The 8 USDT floor is a proposed research setting, not
a guaranteed loss limit. Public data inspects current same-venue bid/ask,
contract size, quantity increments, minimum volume, spread, public allowance
and country leverage field. It will never round a proposed order up or increase
leverage to meet a contract minimum. A missing/zero country limit is treated as
unverified, not permission. These are preliminary estimates, not executable sizes.
Contract API metadata does not verify account-level fees, legal eligibility,
or exchange order permissions.

Only if independently authorized, an existing read-only futures API key can
be used for the standalone account inspection with `--account`. It asks for
local confirmation and masked key input, checks USDT equity/available cash,
ordinary open orders (first page) and positions via explicitly allowlisted
signed GET requests. It discloses incomplete coverage: conditional/trailing
orders, position mode, daily realized P&L/funding and account-specific fees
are not reconciled. No real account is contacted by default. Do not create
or enable order/withdrawal permissions for this inspection; never expose
secrets in a chat, screenshots, shell history, repository or dashboard. No
credentials or raw account payloads are written to disk; only the limited
inspection report is printed to the local terminal. HTTPS redirects and
unknown endpoints are refused. If access is unavailable, do not use a VPN or
alternative host to bypass restrictions.

`python execution_rehearsal.py` runs a fully local, temporary SQLite
demonstration. A unique intent is persisted before a hypothetical submission;
an uncertain dispatch locks the journal and cannot be retried. A partial
fill, mismatched/unknown response or inadequate reduce-only protective
coverage blocks another intent. A fixture must reconcile flat exposure,
no outstanding orders and terminal status before manual acknowledgement.
This is an offline fixture state machine only: no actual order payload is
sent, no exchange-native stop is placed/verified, no real exit is automated,
and the demonstration's database is temporary. It does not drive the bot.

The next steps remain: confirm authorization/eligibility, validate native
MEXC data and account reconciliation (including all order types/fees/funding),
implement and independently test actual protected, bounded execution and
recovery, review out-of-sample paper results, and obtain a separate explicit
deployment approval. Do not deposit funds merely to run this development test.

Sources: [Philippine SEC advisory](https://www.sec.gov.ph/wp-content/uploads/2025/08/2025Advisory-UnregisteredCryptoPlatforms.pdf),
[MEXC API FAQ](https://www.mexc.com/mexc-api), [futures authentication](https://www.mexc.com/api-docs/futures/integration-guide),
[contract details](https://www.mexc.com/api-docs/futures/market-endpoints/get-contract-info),
[ticker](https://www.mexc.com/api-docs/futures/market-endpoints/get-ticker-contract-market-data),
[account assets](https://www.mexc.com/api-docs/futures/account-and-trading-endpoints/get-all-account-assets),
[open positions](https://www.mexc.com/api-docs/futures/account-and-trading-endpoints/get-open-positions),
[current orders](https://www.mexc.com/api-docs/futures/account-and-trading-endpoints/get-current-orders).

## Experimental MEXC-native smart paper mode (separate wallet)

This opt-in experiment tests the existing 1h trend / 15m setup / 5m
confirmation on MEXC USDT-settled perpetual price data. It does not change
the Hyperliquid mode or connect any real account. This is not evidence of
profitability or of legal/account eligibility.

PowerShell (PC), from the repository after merging this update:

```powershell
git switch main
git pull --ff-only
$env:BOT_SCANNER="1"
$env:BOT_SMART="1"
$env:MARKET_FEED="mexc"
$env:BOT_STRATEGY="multi"
$env:AI_REVIEW="off"
python phone.py
```

Before starting the dashboard, stop it and optionally run
`python mexc_smart.py --check STRK_USDT` to verify public catalog, one
closed-candle series and a timestamped order book on your network. This
reports discovered/eligible counts and response timing without a paper fill.

The Python standard-library dashboard above does not need a WebSocket
dependency for MEXC smart mode. Open http://127.0.0.1:8080 with username
`owner` and your local 16+ character dashboard password. Wait for valid
candles and book data before enabling paper entries. FastAPI `app.py` also
supports this configuration using its existing password and startup rules.
A new MEXC smart USDT wallet is separate from the Hyperliquid, manual
watchlist and baseline wallets; do not switch away from a held paper position.
To reproduce the small-capital experiment, create/select a virtual 10 USDT
account, pause while flat, set an 8 USDT floor and choose 2:1 or 3:1.
The normal 1% planned risk, 3% daily budget, 2x leverage and 35% margin
settings remain unchanged. This is a paper setup, not a deposit instruction.

* Catalog and ticker GETs discover active linear USDT perps. Valid lot
  metadata, a recent turnover timestamp, and the default 250,000 USDT
  turnover filter determine eligibility. `BOT_SMART_MIN_VOLUME=0` disables
  only the turnover threshold; unavailable metadata is still excluded.
  Explicitly API-disabled contracts are not entry candidates. The public
  catalog is not proof of account or jurisdiction-level API eligibility.
* The scanner rotates up to 36 due contracts per batch, with candle request
  starts paced at 4/s and a 5-second wait between scans (plus batch duration).
  A 512-market history-cache cap limits memory; more markets may be
  discovered/scanned than retained. A complete cycle can exceed five minutes,
  and a signal can be missed. The first history load/catch-up cannot trade.
  Report current coverage, not "all markets checked in real time."
* A separate read-only REST depth worker polls the active/queued contract
  about every 2 seconds **plus network latency**, never waits for a candle
  to evaluate an exit. It also probes a focus/eligible symbol while flat.
  It uses timestamped best bid/ask and converts displayed contract quantities
  to base units. Wrong-symbol, crossed, malformed, duplicate and stale
  quotes cannot generate fills. Rate limits and refused access pause entries;
  no alternative venue, host, VPN or login fallback. A held paper stop is
  evaluated only on the next valid observed snapshot after disruption.
* Size rounds down to the allowed contract quantity step and is bound by
  risk, margin, displayed liquidity and min/max contracts. The existing
  1 USDT simulated notional minimum is intentionally kept even when an
  exchange contract is smaller. Entry and exit fees use the greater of the
  existing research fee or 0.08% per side (MEXC's published standard futures
  API taker rate effective June 1, 2026; actual account/product fees can
  differ). Slippage remains a modeled 0.05% per side.
* Stop/target/floor monitoring uses the executable side of the next valid
  snapshot: a long closes using bid, a short using ask, with modeled
  slippage. If displayed top-level size cannot cover the entire exit,
  the simulated exit is latched, entries are paused and the bot waits for a
  full-size snapshot instead of inventing a complete fill. This is a
  conservative research approximation, not a realistic multi-level sweep
  or exchange-side protective order. A gap or outage can breach the floor.
* **Funding cash flows, liquidation, mark-price order triggers, full-depth
  execution and actual API/account fees remain unvalidated or unmodeled.**
  Dashboard P&L is after modeled fees/slippage only, not fully net of all
  trading costs. The public MEXC preflight and offline journal are separate
  tools, not live integration. No real order, credential or deposit required.

### Evaluate before judging the strategy

Let both MEXC and the earlier paper strategy run on comparable dates with
the same virtual starting balance and risk settings, separately. Record
observed coverage, request latency, stale-feed incidents, skipped size/spread
gates, trade count, win rate, average net win/loss, drawdown and expected
value per trade. Do not infer a reliable edge from a few wins. Compare
multiple market regimes, including funding costs and worse slippage, and
avoid optimizing thresholds on the evaluation sample. A faster scanner
can increase losing opportunities as easily as winning ones. No switch to
live mode; independently verify venue/account authorization as described
in the readiness section.

Official references: [public market API](https://www.mexc.com/api-docs/futures/market-endpoints),
[depth](https://www.mexc.com/api-docs/futures/market-endpoints/get-contract-order-book-depth),
[closed candle fields](https://www.mexc.com/api-docs/futures/market-endpoints/get-candlestick-data),
[ticker](https://www.mexc.com/api-docs/futures/market-endpoints/get-ticker-contract-market-data),
[API fee schedule announcement](https://www.mexc.com/announcements/article/updates-to-api-futures-trading-fees-jun-1-2026-17827791535742).

## Unattended paper operation (optional; real orders still locked)

This update adds explicitly opt-in recovery and outbound Telegram paper
alerts. It does **not** enable a real exchange account or place an
exchange-side stop order. Paper losses and gains are virtual.

### Start/recover without watching the dashboard continuously

From the repository on Windows PowerShell, after merging/pulling:

```powershell
$env:BOT_SCANNER="1"
$env:BOT_SMART="1"
$env:MARKET_FEED="mexc"
$env:BOT_STRATEGY="multi"
$env:AI_REVIEW="off"
$env:BOT_AUTO_RECOVER="1"
$env:BOT_TELEGRAM="0"
python phone.py
```

Auto-recovery is **off by default** and only applies in MEXC smart paper
mode. Manually start the paper account once after startup. A narrowly
classified temporary depth fault (timeout, connection reset/aborted, HTTP
429/502/503/504) while entries were enabled and the account was flat
can automatically resume, subject to the normal daily/equity gates,
three consecutive distinct recent valid quotes of one eligible symbol,
and a real successful closed-candle request after the fault. The queue is
cleared and pre-recovery signals are invalidated; only future fresh bars
may create candidates. The depth worker uses a 60-second local backoff on an
HTTP rate-limit response. Long gaps between
quotes reset the confirmation count.

If there was a pending/held position, a floor/daily halt, unknown response,
invalid data, refused access, TLS failure, missing/changed contract
metadata or unrelated scanner fault, entries remain paused for review.
Existing held simulated positions are monitored on new valid snapshots
and retain their stop, target and exit latch; they are not reopened or
filled retrospectively. Clicking **Pause entries** cancels recovery even
when recovery is already waiting. Risk edits, account changes, process
restart and shutdown also cancel it. A stopped PC or suspended phone
cannot monitor its positions. Restart always needs explicit start.
No guaranteed fill or hard loss limitation exists.

### Telegram: optional notifications, not remote commands

Messages contain selected **paper** entry/exit and safety events, including
modeled P&L from close events, sent to the private chat you choose. Telegram
is optional and is not an execution or risk-control dependency. No
incoming messages can control the bot, and no MEXC credentials are needed.

1. In Telegram use the official @BotFather to create your own bot.
   Open that bot's private chat and send `/start`.
2. In your **local terminal**, run:

   ```powershell
   python paper_alerts.py --discover-chat
   ```

   Enter the bot token into the masked prompt. Select your own positive
   private chat ID from the output. Do not share the token, chat ID or
   screenshots containing them. Do not use groups or channels.
3. Run the local test and enter the token and private chat ID when asked:

   ```powershell
   python paper_alerts.py --test-alert
   ```

   This sends exactly a requested **paper notification test**, not an order.
4. Restart the paper server with `$env:BOT_TELEGRAM="1"`. `phone.py` will
   ask for the token (masked) and chat ID locally if not already supplied
   through `BOT_TELEGRAM_TOKEN` and `BOT_TELEGRAM_CHAT_ID` environment variables.
   FastAPI `app.py` requires those local environment variables when enabled.
   Do not commit secrets or type literal tokens into shell commands/history.
   Telegram setup sends only your selected paper events to Telegram.
   Use `BOT_TELEGRAM=0` to disable this opt-in export.

Alert state is shown on the dashboard. A background worker copies recent
persisted paper events under a short lock and performs independent HTTPS
requests; neither slow Telegram delivery nor its failure holds the account
lock or changes trading state. No paid broadcasts, redirect or remote-control
endpoint is used. The local, ignored `state/` alert SQLite file retains a
bounded 500-message queue and delivery cursor, with retry/backoff, no stored
token/chat ID and a hashed destination binding. If the token/chat changes,
archive only that scope's `.alerts.sqlite` queue while stopped and review
any unsent alerts before creating a new queue; never delete wallet state.
Old events are skipped on first enable; events beyond the rolling 100-event
history, inactive-account switching between polls, storage failure, or
queue overflow can lose notifications. Delivery after a lost network
acknowledgement may be duplicated; a stable event sequence identifies it.
Not a guaranteed alarm system. A refused token/chat blocks sending pending
alerts until local review/restart. Check queued/lost/error counters.

### Stricter offline protection verification

```bash
python execution_rehearsal.py --strict-protection
```

The simulated intent persists exact entry/stop/target prices and the
reference trigger source. It rejects a stop/target with the wrong direction,
symbol, intent link, size, trigger, source, inactive state, duplicate ID,
missing reduce-only flag or stale observation. Fresh empty detailed fixture
confirmation is required before a strict intent can be acknowledged as flat.
The command deliberately injects a wrong-direction stop and should output
`NEEDS_RECONCILIATION` and `halted: true`. This is isolated fixture logic,
not exchange-native validation, and does not place or manage an actual
protective order. Live execution, real position/account checks, verified
venue eligibility, real fee/funding reconciliation, and an independent
deployment review are still pending.

Telegram setup reference: [official Bot API](https://core.telegram.org/bots/api).

## Optional two-position MEXC paper portfolio

In native **MEXC smart paper** mode only, choose **Paper risk protection →
Simultaneous positions → 2 · Shared portfolio** while paused and completely
flat. Enter a positive minimum account equity (e.g. 80 on a 100 virtual USDT
account, or 8 on a 10 virtual USDT account), save, and explicitly start after
healthy market-data checks. Single position remains the default; mode is saved
per paper account. Existing single-position accounts and journals are preserved.
The same settings work on Windows and Termux; no new dependency or environment
variable is required. Other feeds retain their original one-position behavior.

- One shared balance: a single pending candidate at a time, up to two distinct
  held symbols, both LONG and SHORT supported. The scanner continues while
  one slot is occupied; a closed trade releases margin, but a fresh eligible
  setup and all existing entry filters are still required. No duplicate symbol
  position or reuse of a consumed setup.
- In two-position mode, entry sizing uses the smaller of wallet balance and
  modeled equity, capped at 32% margin per position / 64% allocated margin
  total, at most 2x leverage, 1% estimated planned loss per trade / 2% combined
  reserved risk, and remaining 3% daily budget and equity-floor headroom.
  These are conservative *entry admission* constraints, not promises of
  loss ceilings: market moves change equity and risk, and actual allocated
  margin may be much smaller. Lot size, spread, fees, slippage and displayed
  liquidity can reduce or reject an entry. No fixed $32 allocation or use of
  unearned gains as cash. The daily budget includes modeled unrealized P&L;
  a breach pauses entries (existing stop/target monitoring continues).
- The independent public depth worker rotates between held and queued
  symbols, one request every ~2 seconds **plus request latency**. With two
  active markets this means roughly four seconds plus both request durations
  per symbol in healthy conditions, not a guaranteed real-time interval.
  Each quote updates that position's exit-side estimate. All held quotes must
  be fresh before a new entry. Rate limits/access refusal pause entries and
  back off; another market's valid quotes can still manage existing exits
  when the provider is reachable. No invented fills, even after an outage.
- Combined equity is shared balance plus the sum of modeled open exit P&L,
  including modeled closing fees/slippage. At the configured floor, cancel
  the queued candidate, latch account halt, and latch closure for **every**
  position. Each closure waits for that symbol's valid executable-side quote
  with sufficient displayed size; even a price rebound does not cancel a
  latched exit. Gaps, stale quotes, liquidity and outages can overshoot the
  floor. This is not exchange-side protection. The dashboard displays
  remaining slots, allocated and estimated available margin, combined reserved
  risk, and individual stop/target/quote/freshness/P&L. Telegram entry/exit
  events identify the symbol when alerts are enabled.
- Restart pauses new entries and restores all saved simulated positions; wait
  for fresh quotes and explicitly review before restarting. Account switching,
  mode/risk edits and downgrades require paused, flat state with no candidate.
  Multi-position state includes a compatibility marker that prevents older
  single-position engines from loading it. To downgrade, pause, wait until
  flat, switch back to single-position mode and save first. Back up
  the stopped state directory before upgrades. No exchange API key/order
  transport; funding/liquidation/full-depth execution remain unmodeled.

Fixture tests cover shared sizing, reuse, two independent exits, floor latching,
daily cutoff, stale quotes, quote rotation, interruptions, persistence and
account switching. Actual device/network performance and profitability are
unverified. Test in paper mode only.

### Close a paper position manually

MEXC smart paper mode (one or two positions) now supports closing a selected
paper position from **Open paper positions**, or **Close all paper positions**
from the locked **Paper risk protection** section. Confirm the requested
simulated close. The authenticated local action validates the active account
and exact open-position references, pauses new entries, cancels a pending
candidate, disables automatic recovery, and persists an exit request. It
does not immediately invent a fill. The independent quote worker evaluates
the request on the next valid, non-duplicate quote with sufficient displayed
size, using the normal modeled slippage and fees; an existing stop/floor
exit request takes precedence. The journal and balance update only on a
simulated fill. Keep Futures Sentinel running and wait until every position
is closed before editing risk settings or switching accounts.

An exit request survives restart and quote/network failures. The UI displays
the pending request; insufficient liquidity, stale quotes or outages can
delay closure and change the final paper P&L. Do not delete/reset the saved
account to unlock the form. When updating from the preceding portfolio
release specifically to get this control, pause entries, stop the old
process cleanly, preserve/back up saved state and restart the updated code;
monitoring is unavailable during the restart. All controls are simulated
only: no actual exchange order or account connection. Other feed modes
retain their existing exit behavior.

### Start / pause request troubleshooting

If the control request is refused, Bot controls now displays the HTTP status
and safe server-provided reason instead of a generic popup. A refused Start
can be caused by stale quote/candle data, an account equity halt, a daily loss
cutoff in portfolio mode, a pending exit, or a changed active paper account.
The current resume blocker is checked under the state lock and shown in the
status response; a transient refusal remains visible after the dashboard
refreshes. If persistence raises an OS error during Start/Pause, entries
remain paused and the response explains to check the state folder and disk
space. A connection failure is separate from a server refusal. Do not
remove the risk guards or delete the account state to force a start.

## Experimental chart strategy comparison (MEXC smart paper only)

Under **Paper risk protection → Paper chart strategy**, select:
- **A · Baseline (9 checks)** (default): the existing closed-candle strategy
  trades unchanged; chart research is displayed and counted in shadow mode.
- **B · Experimental SMC (12 checks)**: the same nine checks plus all three
  chart checks below. They can reject a baseline signal but never open a new
  trade without it.

Pause entries and wait until all positions/pending candidates are closed or
cancelled before saving. If a mode or reward:risk changes, cached decisions and
comparison counters are cleared, warmed candle histories retained, and a fresh
signal is required. Start the paper bot explicitly after reviewing settings.
The mode is persisted per paper wallet. A separate $100 paper account with the
same risk settings is useful for a later comparative run; no deposits or private
exchange API keys are needed.

| Extra research check | Explicit definition |
| --- | --- |
| Market structure | Confirmed 15m swing highs/lows (two closed bars on either side). A close crossing the latest confirmed level records an initial break, BOS (same direction), or CHoCH (opposite direction). Use the last break within 12 bars, else higher-high/higher-low or lower-high/lower-low trend. Look back 48 complete 15m bars. |
| Active FVG | A three-candle 15m price gap, formed within the last 12 completed bars and at least 0.1 ATR wide. Reject a gap if later closed 5m data touches its far edge. Require the nearest same-direction active gap within 0.5 ATR of the latest closed 5m price. Retest status is displayed, not mandatory. |
| Support/resistance | Nearest confirmed swing price on each side. Require room in the trade direction for the estimated reward:risk target (R × max(1.5 ATR, 0.3% of price)). No opposing swing in the lookback passes this heuristic; it does not mean no resistance/support exists. |

Use **Market scan → Experimental chart analysis** to inspect both technical
signals, gap boundaries, structure and levels. Missing/noncontiguous candle
history blocks B, never invents a signal. All existing position, freshness,
liquidity, equity, leverage, loss, fee and exit gates still apply. Position
management remains quote-driven, not delayed to the next 15m candle.

**Chart strategy comparison** reports unique fresh symbol/candle observations,
A/B technical signals, and the number rejected by the extra checks. Warm-up and
catch-up signals do not count; signals are not fills, and scanner coverage is
rotating rather than complete. Counts reset with a restart or account/mode/R:R
change. Entry strategy is recorded on positions and closed trades. The historical
wallet journal reports per-mode closed net P&L and win rate (untagged historical
trades = baseline). Only the selected mode trades; this is **not** a parallel
controlled A/B P&L simulation or a validated profitable strategy. Compare
matched settings and time windows; collect adequate samples and perform
out-of-sample backtests before drawing conclusions. Funding and liquidation
are still not modeled; quote fills/fees/slippage remain estimates.

Live execution stays locked. These are fixed, testable price-action heuristics,
not proof of institutional order flow or any guarantee of profitability.

## Seven-day two-wallet strategy comparison (paper only)

Run both previously introduced strategies **simultaneously**, with separate
virtual wallets and a shared MEXC public perpetual scanner. Do not fund either
account or provide API keys. Pause/resolve positions in the ordinary dashboard
and stop the ordinary bot first to avoid duplicate exchange requests; then run:

```powershell
cd ~/futures-sentinel
python compare.py --run-id week1
```

Open **http://127.0.0.1:8081** on the same device, username `owner`, with the
16+ character password chosen in the terminal. This is a separate dashboard
from `phone.py` on port 8080. No additional Python packages are required.
When the shared public feed is healthy, click **Start both accounts** to start
the seven-day wall-clock experiment. On restart use the SAME run ID, enter the
dashboard password, and explicitly resume eligible accounts; pausing or
shutting down does not extend the deadline. Use a new run ID (e.g. `week2`)
for a fresh test; the earlier state is preserved.

| Wallet | Strategy | Initial virtual USDT |
| --- | --- | --- |
| A | Original RSI/EMA/ATR/volume multi-timeframe conditions (9 checks) | 100 |
| B | Same baseline conditions plus FVG, BOS/CHoCH structure and room to target (12 checks) | 100 |

This tests the **incremental effect of the three chart checks**, not RSI-only
versus FVG-only strategies. Both use one position per wallet, 2x leverage,
1% planned risk per trade including modeled fees/slippage, 3% daily loss
budget, a 35% margin cap, an $80 equity floor and the same 2:1 reward:risk.
For a *new* run, optionally supply `--reward-risk 3`; both wallets use 3:1
for the entire test. No changing settings mid-experiment. These are paper
research parameters, not guaranteed exits or loss limits.

A single rotating closed-candle scanner supplies the same historical bars
and technical opportunities to both wallets. Each wallet independently chooses
an eligible fresh candidate, sizes it using its own funds and risk limits, and
manages it using existing quote-based paper execution. If both need the same
symbol, the quote worker obtains one snapshot and delivers it to both. Different
symbols get rotating order-book snapshots, not simultaneous exchange fills.
Displayed liquidity is modeled independently for counterfactual accounts.
One wallet's occupied position or equity floor cannot spend or halt the other
wallet; shared data faults pause new entries in both. Temporary network outages and
rate limits now auto-recover once the shared feed passes fresh-data checks;
other faults require explicit resume. AI review is not used in comparison mode; optional outbound
Telegram alerts are available with local setup below. No additional AI costs or
exchange order permissions.

The separate dashboard shows, for each strategy: estimated equity, net and
realized P&L, number of closed trades, wins/losses/breakeven, closed-trade
win rate (undefined before a close), drawdown, modeled fees, average closed
P&L, profit factor when defined, live quote freshness, current simulated
position, recent trade journal and account events. The persisted equity
chart samples at 15-minute intervals while data is healthy. Every closed trade
remains in the state file; the dashboard shows the latest 20. A/B signal
counts are session-only and exclude warm-up/catch-up observations. Time out
of service or paused is still part of the fixed week.

After seven days, entries stop, pending candidates are cancelled, and all
open positions request simulated closure on the next valid executable quote
with sufficient displayed liquidity. If data is inaccessible or the process
was stopped, exits and completion can be delayed; the scheduled end, entry
stop and actual final closure times are shown separately. **Finish early**
permanently closes the run to new entries in the same way. A completed run
does not fetch further market data. Use the same run ID to view its saved results.

State is stored atomically in `state/comparison/<run-id>.json` under a process
lease, completely separate from normal paper accounts. Keep the folder when
updating; never delete it to resolve a lock. A write failure pauses entries.
PC and Android runs have separate local files; do not run the same experiment
on multiple devices and assume they share positions.

A week is an initial forward-paper sample, not statistical evidence of
profitability. Compare matched exposure time, trade count, net results,
drawdown and costs, not just win rate. Both still exclude funding, liquidation,
market impact beyond modeled displayed size, and actual venue execution.
Live orders remain locked.

### Entry plans, SMC charts, breakdown and Telegram
The comparison dashboard now displays actual closed-trade win rates by
LONG/SHORT and market (up to 50 markets), as well as **condition at entry**
(Pass / Fail / Unknown) for structure, FVG proximity, target room,
liquidity sweep and order block. Count, wins, losses, breakeven, net P&L
and win rate are calculated only from completed simulated trades. The
condition groups overlap: their results do not establish the independent
effect or causality of each indicator. A zero-trade group has no win rate.

New queued entries persist the reference signal time/price, selected
strategy, RSI, ATR, chart flags and estimated stop/target; filled positions
also store actual fill, stop, target, margin, planned loss and **modeled net
target P&L after estimated exit slippage and fees**. The actual closed result
and fees remain in the journal. Choose **View saved entry chart** to inspect
up to 48 completed 15m candles captured at admission, with the saved zones
and labeled execution levels. Exit levels may be shown, but no later price
candles are fabricated. Older trades keep their actual outcome and have
Unknown for unrecorded entry conditions; they cannot acquire historical
chart snapshots retrospectively.

The **Market structure & entry chart** can inspect any cached eligible
perpetual market. Select **5m, 15m, 30m, 1h or 4h** completed candles;
higher timeframes use only contiguous, complete 5m aggregates, so 4h
may initially have fewer bars. The selector changes the view only:
strategy signals and overlays still use the original 5m/15m analysis.
The overlay selector filters transparent AMD accumulation, sweep and observed
distribution zones, ICT structure shifts, FVG, support/resistance, order
blocks and simulated trade levels. Labels are placed near the shapes or
in separate annotation space when crowded; select a key item to isolate it.
AMD shapes depict detected price patterns, not proof of deliberate manipulation.
Charts are local reads of the existing scanner cache, with freshness and last
completed close shown; they do not cause additional exchange requests.
Saved entry charts use their original timeframe and recorded observations.

**Existing comparison runs retain their original strategy, balances and
deadline.** The new rules are shadow observations in `week1` and other
classic runs. To test a new enhanced B strategy (14 checks) independently,
after finishing the current run or on a separate controlled experiment:

```powershell
python compare.py --run-id week2 --enhanced-smc --telegram
```

A remains the same 9 checks. B must pass the original 12 plus **both** of:
- Liquidity sweep: within the latest eight completed 15m candles, pierce the
  most recent already-confirmed swing low (bullish) or high (bearish) by
  more than 0.05 ATR and close back through it. No subsequent closed 5m
  close may invalidate that level.
- Active order block: the last opposite-colored candle among the four
  candles preceding the latest confirmed structure break within 12 bars,
  using its full wick range. The zone is invalidated if later closed 5m
  data reaches its far edge; proximity must be within 0.5 ATR of price.

These are explicit, unvalidated price-action heuristics, not proof of
institutional activity. Enhanced B may produce fewer signals. The new
variant is fixed per run; a classic run cannot be converted in place.

**Telegram for the existing comparison:** safely pause new entries, stop
the old process (open paper positions and the deadline remain saved),
update the repository and restart the same run:

```powershell
python compare.py --run-id week1 --telegram
```

Enter the bot token and your private chat ID **only in your local terminal**
when prompted, or reuse locally configured `BOT_TELEGRAM_TOKEN` and
`BOT_TELEGRAM_CHAT_ID`. A previously shared credential should be revoked
and replaced through BotFather. `BOT_TELEGRAM=1` also enables notifications.
No token/chat ID goes into a commit, the dashboard, or the paper state.
Alerts include account-labeled observed entry/exit events, modeled plans
and P&L, relevant pauses/protection events, the latest completed 24-hour
closed-trade summary and final comparison results. First-time activation
does not replay historical trade events. Reports are deduplicated in the
local alert journal; uncertain Telegram delivery can still produce a retry.
The dashboard reports delivery, queue and errors without displaying secrets.
An alert failure is independent of trading. No inbound Telegram commands,
paid broadcasts or real exchange orders are enabled. Restarting requires
explicitly resuming eligible wallets; the seven-day wall-clock deadline is
unchanged. Keep the device and network working for valid paper quote exits.

### Three-way paper experiment (new run ID)

Compare three independent 100 virtual USDT wallets on one shared MEXC public
perpetual market scan. Keep previous two-wallet run IDs unchanged.

```sh
python compare.py --run-id threeway1 --three-way --reward-risk 2 --telegram
```

Open http://127.0.0.1:8081 locally, sign in as owner with your dashboard password,
wait for healthy data, then select **Start accounts**. Telegram is optional;
omit the flag if you do not want alerts. Use the same run ID on restart (the
wallet layout and reward:risk are persisted). Do not combine --three-way with
--enhanced-smc. A new ID never modifies the historical comparison.

* A: existing nine-check EMA/RSI baseline (1h trend, 15m setup, 5m confirmation).
* B: standalone price-action experiment: confirmed 15m structure bias, active
  nearby FVG, opposing-level target room, confirmed liquidity sweep, nearby
  active order block, and a completed 5m directional candle (close above both
  open and previous close for long, below both for short). EMA/RSI are not
  entry gates for B; indicator history is still shared for ATR and ranking.
* C: hybrid; A and B must independently signal the same direction on the same
  fresh closed candle. No future candles or extra market requests.

All wallets use the same 2x leverage, 1% risk budget, 3% daily loss cap,
35% margin limit, 80 USDT equity floor and one position per wallet. Targets
and stops use the existing ATR-based simulated fill engine, with fees and
slippage, not funding or liquidation. Data errors pause all new entries.
The seven-day run is an initial experiment; 100 closed trades per strategy
is a research target, not a guaranteed number of trades or a proof of return.
Dashboard curves, entry plans, trade breakdowns and private Telegram summaries
remain separate for A, B and C. No exchange credentials or real orders.

### Flexible 5-minute FVG comparison (new five-wallet run)

After the current experiment finishes, use a new run ID:

```sh
python compare.py --run-id flex5m1 --flexible-smc --reward-risk 2 --telegram
```

A, B and C are the same strategies as the three-way comparison. D and E each
start with their own 100 virtual USDT and run alongside A/B/C under the same
market feed, seven-day deadline and fixed risk settings. No existing run is
modified. Do not mix --flexible-smc with --three-way or --enhanced-smc.
Use the same run ID to resume. If another run is on port 8081, finish it first
or use a separate port; running two comparisons increases data requests.

* D: four required conditions: confirmed 15m structure, 15m opposing-level
  target room, a completed 5m FVG retest/rejection and directional close
  (above both open and prior close for long, below both for short).
* E: all four D conditions and the nine A conditions in the same direction.
* A 5m FVG is a three-candle wick gap of at least 0.10 times the last 14
  completed 5m true ranges' mean, formed within the preceding 24 bars.
  The latest closed candle must retest it from the trend side and close back
  beyond the near edge, within 0.50 times that volatility measure.
  A full fill through the far edge invalidates it. The modeled executable
  quote (including slippage) must also remain in that entry range with
  sufficient 15m target room.
* A closed 5m liquidity sweep and nearby active 5m order block are supporting
  observations, not required gates for D/E. They are stored with entry plans
  and closed-trade outcomes, alongside the original 15m observations.

D/E have fresh completed 5m charts and archived entry charts, separate win
rates, net P&L, drawdown, modeled costs and optional Telegram notices. All
five wallets still use 2x paper leverage, 1% risk budget, 80 USDT floor and
one position per wallet, with identical ATR-based stops and targets.
No real orders, funding or liquidation simulation. These rules are research
heuristics, not evidence of profitability; more signals can also mean losses.


### Automatic reconnection during paper comparison

All comparison layouts (including existing run IDs) automatically recover from
temporary connection failures, timeouts, HTTP 429 and HTTP 502/503/504, and stale
feed freshness. The bot keeps polling the same public endpoint with existing rate
limits/backoff. It pauses new entries and cancels queued candidates; open simulated
positions remain saved and are evaluated using current executable quotes as they
return. No historical stop fill is invented during a network outage. On recovery,
three distinct recent quote timestamps, a successful network candle check after
the most recent fault and fresh quotes for all held positions are required.
Only previously enabled, eligible wallets resume, and only future closed candles
may create candidates. Wallet equity floors, daily limits, unresolved exits,
the seven-day deadline, balances and strategy rules are unchanged.

The comparison dashboard displays **Reconnecting automatically** while validating
the feed. The Pause button cancels automatic recovery even when entries are already
paused. Manual pauses, access denial, TLS/invalid-data/contract faults, unresolved
paper exits, storage failures and a completed run are not automatically overridden.
The existing Telegram event queue reports recovery events if enabled.
A process restart still requires manual resume: keep Termux/Python running,
disable battery restrictions for it and preserve the same run ID and state folder.
Recovery cannot monitor or fill simulated stops while the device is offline or
the OS has killed the process. This is paper testing only.

### AMD and ICT comparison (new seven-wallet paper run)

After finishing the existing experiment, update the code and launch a new
run ID. This does not modify old comparison files.

```sh
python compare.py --run-id amdict1 --amd-ict --reward-risk 2 --telegram
```

Use the same run ID to resume; do not combine `--amd-ict` with another
layout flag. Omit `--telegram` without configured private alerts.
Open the local comparison dashboard (default port 8081) and start the
accounts after the public feed is healthy.

A–E retain their exact strategies. F and G each start with 100 virtual USDT,
use 2x leverage, 1% risk budget, the 80 USDT equity floor, the same
seven-day deadline, quote scheduler, modeled fees/slippage, and ATR-based
stop/target logic. Only the entry conditions differ.

* **F – AMD:** 12 completed 5m accumulation candles (range at most 3 times
  the mean of the latest 14 closed 5m true ranges, with at least two contacts
  within 0.35 times that measure at each boundary); a wick through one range
  boundary by more than 0.05 times that measure and a close back inside;
  then a directional displacement candle within six bars, whose body
  is at least 0.5 times that measure and whose close crosses the sweep
  candle's opposite extreme. This is a proxy for the distribution phase,
  not evidence of who caused price changes.
* **G – ICT-inspired:** a wick sweep and close back across a pre-confirmed
  5m swing liquidity level; the displacement candle within six bars must
  close across the opposite swing level already confirmed before the sweep.
  Swing pivots require two bars on each side; confirmation must precede
  the sweep. This models a market structure shift, not the entire ICT
  methodology.
* Both require the sweep to fall within the most recent 16 closed 5m bars,
  no subsequent touch of its extreme, a valid 5m FVG formed on or after
  displacement with a subsequent rejection on the latest closed bar,
  directional candle close, 15m directional structure and target room.
  FVG criteria are the same as D/E. A new setup cannot reuse a consumed or
  older sweep. Missing history or noncontiguous candles block entry.
* Define the dealing range between the swept extreme and the expansion's
  opposite extreme before the retest; long entries must be in the lower
  (discount) half and short entries in the upper (premium) half. For G,
  the 62–79% retracement (OTE-style zone) is a recorded supporting check,
  not mandatory. The modeled executable quote must stay within 0.5 times
  5m mean true range of the FVG near edge, the proper range half and target
  room. There is no order placement at an unconfirmed zone.
* The dashboard shows current phase, sweep, displacement, FVG, dealing
  range, equilibrium, potential retest fill band and individual check
  results for each direction. Entry snapshots and Telegram alerts identify
  F/G; net P&L, trade count, costs, win rate, and drawdown are separate.

These are fixed, experimental pattern interpretations using completed
candles and public data. They cannot establish market manipulation or
guarantee profitability; strict confluence may result in very few trades.
Funding and real execution effects are not included in this paper model.

### Check the PC comparison from an Android phone (same run, private view)

Keep **one** comparison process running on your PC. The phone is a browser
viewer, not a second bot. Both dashboards read the same in-memory experiment
and the PC's existing `state/comparison/<run-id>.json`. The balances, open
positions, trade history, win rates, chart snapshots, and seven-day deadline
therefore match at the same update time. Do not start `compare.py` again on
the phone, copy active state between devices, or use a different run ID.

The optional phone listener is a separate loopback-only read-only HTTP
backend. Tailscale Serve provides private HTTPS access; even a signed-in
phone cannot start, pause, finish, or change any wallet. The regular PC
dashboard remains control-capable at `http://127.0.0.1:8081`.
No router port forwarding, public tunnel, Funnel, or public HTTP listener.

1. Install [Tailscale for Windows](https://tailscale.com/docs/install/windows)
   on the PC and [Tailscale for Android](https://tailscale.com/docs/install/android)
   on the phone. Sign into your own private tailnet on both devices. Require
   MagicDNS and HTTPS certificates for Serve. Do not use a workplace device
   or network without authorization.
2. On the PC, open PowerShell in the repository. Obtain its actual
   Tailscale name (use the personal PC, not the phone):

   ```powershell
   $name = (tailscale status --json | ConvertFrom-Json).Self.DNSName.TrimEnd('.')
   $name
   ```

3. Once the updated code is installed, launch the comparison **on the PC**.
   Substitute your real existing run ID below if resuming. An existing
   run does not need another layout or reward:risk flag; starting a new
   run ID intentionally creates new wallets. Add `--telegram` if already
   configured.

   ```powershell
   python compare.py --run-id amdict1 --remote-view-host $name --telegram
   ```

   For a brand-new seven-wallet AMD/ICT experiment only, include
   `--amd-ict --reward-risk 2`. If you are already running a comparison,
   gracefully stop it with Ctrl+C before restarting with the **same** ID.
   Open positions, closed trades, equity, and the deadline are retained;
   after a process restart, entries remain paused until the feed is healthy
   and you explicitly resume eligible accounts on the PC. Do not press
   Finish early merely to add the viewer.

4. In a separate PC terminal, check `tailscale serve status` first to avoid
   replacing an unrelated existing service on HTTPS port 443. If that
   address is available, configure Serve to proxy **only** the read-only
   backend (8082 by default), not the PC control port:

   ```powershell
   tailscale serve --bg --https=443 http://127.0.0.1:8082
   ```

   Follow Tailscale's HTTPS setup prompts. Open the resulting
   `https://<your-PC-name>.<your-tailnet>.ts.net/` in Chrome on the phone,
   with Tailscale connected. Sign into Sentinel as `owner` using the PC
   dashboard password (16+ characters). The server checks the exact HTTPS
   tailnet hostname and private Serve identity headers as well as its own
   password session. Use an ordinary signed-in user device, not a tagged
   node that lacks Serve user-identity headers.

5. To stop sharing this viewer, turn off its Serve endpoint (only if that
   endpoint is the Sentinel viewer). Never enable Tailscale Funnel.

   ```powershell
   tailscale serve --https=443 off
   ```

   Official [Serve documentation](https://tailscale.com/docs/reference/tailscale-cli/serve).
   If you choose a different local `--remote-view-port`, forward that exact
   port instead. Keep the browser URL on HTTPS port 443. Both local ports
   remain bound to 127.0.0.1, and forwarded requests are refused on the
   control listener.

The PC must stay awake, connected to the internet, and running Sentinel and
Tailscale. The phone can use Wi-Fi or mobile data and need not keep Termux
running. Closing the phone browser does not stop or reset the experiment;
opening it again displays the latest server state. If disconnected, the
last rendered figures may be stale. After the PC restarts, use the same
run ID, correct repository/state directory and remote-view flags, then
resume on the PC; the existing state file remains authoritative. This is
not automatic execution handoff or cloud backup and cannot keep trading
when the PC is off. Do not put state files or passwords in Git.
