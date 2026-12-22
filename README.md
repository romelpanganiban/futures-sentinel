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
4. Risk limits remain unchanged. P&L is computed against each account's stored starting balance, not the new account's balance. An OS-level process lock rejects another running bot using the same state scope. There is no real-money integration.

## Phone access on your own computer
The simplest first test is on the computer. For phone access, connect your computer and phone to a trusted encrypted private network (for example a private device-to-device VPN) and allow only the phone's private VPN IP in your OS firewall. For the first paper-only LAN experiment, you may instead use an isolated, trusted local network, but Basic Authentication over plain HTTP is not encrypted. Do not expose port 8080 to the internet, forward the router port, or disable your firewall.

With the private network configured, set the following in PowerShell (replace the placeholder with the actual **computer's private VPN IP**, not a public IP):
```powershell
$env:BOT_HOST="YOUR_COMPUTERS_PRIVATE_VPN_IP"
$env:ALLOW_PRIVATE_NETWORK="yes"
powershell -ExecutionPolicy Bypass -File .\start_windows.ps1
```
Open `http://YOUR_COMPUTERS_PRIVATE_VPN_IP:8080` on your phone, login with owner and your password, and bookmark it. The computer must remain powered on, awake, connected and running the bot. If the computer is asleep/off, the phone dashboard and trading worker stop. The app does not provision a VPN, firewall or remote server for you.

## Experimental multi-timeframe paper strategy
Set `BOT_STRATEGY=multi MARKET_FEED=coins COINS_SYMBOL=BTC_USDT` in the environment before running the bot. The separate virtual account uses complete 5m spot candles to derive 1h trend and 15m setup, with 5m price/RSI timing and 15m ATR risk. Baseline remains default, and its wallet is separate. See [Android setup](ANDROID.md#optional-multi-timeframe-strategy-experimental-paper-only). No live orders or validated performance.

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
- Planned per-trade risk: at most 1% of wallet, including estimated stop slippage and fees, subject to remaining daily budget. Stop distance: max(1.5 ATR, 0.3% of entry). Gross target 2x stop distance.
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
`engine.py`: simulation/risk engine; `market.py`: synthetic and public data; `advisor.py`: optional AI veto; `mexc_adapter.py`: no-write preview/signing; `app.py`: worker + private authenticated API; `static/index.html`: mobile dashboard; `tests/`: automated tests. Dockerfile provided for optional later deployment (bind host port only to private interface). No repository was created or pushed.
