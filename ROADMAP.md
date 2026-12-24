# Futures Sentinel — Development Roadmap

**Purpose:** A personal, self-hosted AI-assisted trading research bot. Develop and validate it with paper trading first. Real execution remains intentionally locked until all readiness gates are met.

**Last updated:** 2026-12-23  
**Current release:** v0.1 (paper-only)  
**Source of truth:** This is a planning document, not a statement of proven trading performance. Implementation status reflects the repository and documentation; successful real-market operation and profitability still require independent testing.

## Feature status

| Feature | Status | Notes |
| --- | --- | --- |
| Automatic market analysis | Implemented (paper) | EMA, RSI, ATR, volume, entry filters, feed checks and candle decision logs. |
| Paper trading | Implemented | Simulated USDT wallet, fees/slippage assumptions, position sizing, stops and targets; no real orders. |
| Configurable paper starting balance and saved accounts | Implementation ready for owner testing | Default 100 virtual USDT; user-defined amount and presets (100, 500, 1,000, 5,000 USDT). Create separate test accounts without resetting existing history. |
| Multi-timeframe strategy | Experimental (Coins.ph and Hyperliquid) | 1h trend, 15m setup, 5m timing on independent complete candles. Hyperliquid mode uses perpetual trade prices; Coins.ph is a separate spot research proxy. |
| AI trade reviewer | Optional (off by default) | Numeric-feature veto only; cannot place orders, set size or override risk. No proof of improved returns. |
| Windows login | Improvement needed | Windows uses browser Basic authentication; Android has a dedicated session-based login page. Repeated Windows 401s have been reported; exact cause is unconfirmed. |
| Perpetual futures feed (STRK, INIT, ZEC) | Implemented for paper testing | Hyperliquid metadata confirmed on owner phone; 5m/15m perpetual trade candles, separate virtual USDC wallet and no spot fallback. Actual candle connectivity and device validation pending. MEXC baseline remains separate and conditional on permitted access. |
| Mark / funding reference | Implemented for paper testing | Timestamped public mark, oracle and hourly funding rate readouts; funding cash flows, mark-triggered protection and liquidation modeling remain pending. |
| Multiple-coin scanner | Implemented for paper testing | Opt-in shared wallet, 1–10 user-configured markets, independent closed-candle histories, rank simultaneous passing signals by relative volume, one position/queued entry. Sequential LONG/SHORT handoff, provider dropdown, compact overview and single read-only detail selector. Device/feed validation pending. |
| Configurable reward:risk | Implemented for paper testing | 2:1 or 3:1 gross target distance, persisted per account; compare net outcomes after modeled fees/slippage. |
| Account equity protection | Implemented for paper testing | Optional absolute equity floor (e.g. 80 USDT on 100), close simulated exposure on valid candles, cancel candidates and persist halt until manual review. Gap/availability limitations apply. |
| Additional risk protections | Planned | Consecutive-loss cutoff, trailing equity floor, configurable daily limits within existing safety bounds. |
| News and sentiment analysis | Planned | Timestamped, attributed, deduplicated sources; uncertain data must not override risk controls. |
| Telegram notifications | Planned | Optional alerts/reports; keep trading decisions local and secrets private. |
| Read-only exchange account integration | Pending | Authenticated balance, positions and order reconciliation; no order or withdrawal permission. |
| Automated real trading | Locked | No network-write execution adapter or live-mode bypass exists. Separate approval and all readiness gates required. |

## Development phases and priorities

### Phase 1 — Stabilize the paper prototype (next)

- [ ] Replace repeated Windows browser Basic-auth challenges with a dedicated sign-in page and secure local sessions, preserving authentication, loopback binding, origin/action checks, and paper state.
- [ ] Add or extend tests for correct/incorrect credentials, missing/expired sessions, restart, unauthenticated API calls, and protection of control endpoints. Fix the Windows 401 experience without removing access controls.
- [ ] Validate startup on Windows and Android; verify status, strategy, symbol, timeframe, last feed check, and error/paused state visibly in the dashboard.
- [ ] Test existing BTC paper workflow and preserve prior state. Keep separate state files per feed, symbol and strategy.
- [ ] Add an authenticated paper-account settings page for Windows and Android: create a named virtual account with a custom starting balance (default 100 USDT; optional presets 100, 500, 1,000 and 5,000 USDT). Validate finite positive amounts within the engine's supported range (up to 1,000,000 USDT); reject invalid values and clearly label all balances as simulated.
- [ ] Store the initial balance and account ID with each account's persisted state; separate accounts by ID, feed, symbol and strategy. Existing accounts must retain their original starting balance, trade history and equity curve. When migrating legacy state, preserve its original 100 USDT starting balance and do not rewrite history. Compute net P&L, returns, position sizing, drawdown and daily limits from each account's own persisted configuration, never a global newly selected starting balance.
- [ ] Allow explicit account creation, selection and comparison. Never silently top up, overwrite, reset, or switch away from an active account with an open paper position or pending order; require a safe, explicitly approved transition. Prevent concurrent workers writing the same account. Keep the current risk and leverage limits unchanged.
- [ ] Add regression tests for custom and default balances, invalid inputs, independent accounts, legacy migration and reload, accurate P&L/drawdown/daily budgets, account switching safeguards, unauthorized settings requests, and preservation of existing trades.
- [ ] Verify STRK/USDT market data using a permitted source; confirm completed candles, timestamps, freshness, continuity and volume. Do not bypass regional restrictions, disable TLS or connect exchange credentials.
- [ ] Make the dashboard clearly distinguish simulated data, real spot-price proxy data, and futures candle data.

**Acceptance:** Dashboard login works on both platforms; tests demonstrate that unauthorized requests cannot control the bot; market-data failures pause new entries and show a useful message; no old history is silently reset. New paper accounts can use a validated custom starting balance, while older accounts retain their original equity baseline, trade history and risk calculations. Real order execution stays locked.

### Phase 2 — Expand paper analysis and watchlist

- [x] Generalize the multi-timeframe strategy to the Hyperliquid public perpetual feed; retain complete 5m candles, 15m setup/ATR and 1h trend confirmation. Preserve separate feed/strategy state and prohibit spot fallback.
- [ ] Validate actual Hyperliquid 5m/15m candles for STRK, INIT, ZEC on Android/Windows; verify observed mark/funding reference timestamps and provider data continuity.
- [ ] Implement historical funding cash-flow accounting with settled rates and appropriate oracle notional, mark-price stop/liquidation model and venue-specific fee assumptions; do not infer exact funding from current snapshots.
- [x] Implement opt-in 1–10 market watchlist and independent analysis on supported data, with scan status, filter counts and HOLD/error reasons. Initial list is BTC/USDT; owner selects additional supported pairs. Device validation remains open.
- [x] Implement one pending candidate or position per active watchlist account, shared risk budget, account-specific gross target ratio (2:1/3:1) and optional absolute equity floor with persistent stop and explicit manual review.
- [x] Add provider-derived coin selection (one to ten), remove controls, compact market overview, and one read-only detailed market view. Re-evaluate qualifying alternative markets after a trade closes; use the same paper wallet and never open overlapping positions.
- [ ] Validate watchlist, ratio change, capital floor halt, account switching, restart, gaps and partial provider failures on both owner devices; compare 2:1 and 3:1 separately using net P&L and drawdown after costs.
- [ ] Research additional correlation/exposure limits, consecutive-loss cutoff and trailing equity protection. The existing 1% per-trade, 3% daily realized loss, and 2x leverage caps remain fixed.
- [ ] Improve research simulation: funding, maintenance margin/liquidation assumptions, contract size and tick rounding, realistic spreads/slippage, order latency, partial fills, candle completion, gaps and restart behavior.
- [ ] Add historical and forward paper reports, separated by strategy, symbol and data source. Track fees, funding, number of trades, win rate, net P&L, profit factor, expectancy and maximum drawdown.
- [ ] Evaluate an initial sample of at least 50–100 completed out-of-sample paper trades across market conditions; extend testing when the sample is inconclusive. Win rate alone is not a readiness gate.

**Acceptance:** Reproducible automated tests and realistic paper results, with transparent assumptions; no live funds or claims of guaranteed profitability.

### Phase 3 — Optional AI, news and notifications

- [ ] Improve the optional AI veto with strict schemas, timeouts, bounded cost, failure-to-HOLD behavior and an auditable decision log. Compare outcomes against the deterministic baseline; keep AI off by default.
- [ ] Add timestamped news/sentiment inputs with trustworthy source attribution, freshness checks and prompt-injection resistance. Untrusted content is data, never executable instructions.
- [ ] Add optional Telegram alerts for paper entries/exits, P&L, feed outages, pauses and daily/weekly summaries. Do not expose API keys or account secrets. Disable remote trading commands by default.
- [ ] Add configurable alerts and clear operational logs without including credentials.

**Acceptance:** Each integration is optional, tested, and non-blocking for mandatory risk protections. AI/news must never override risk limits or place orders directly.

### Phase 4 — Read-only account integration (may be developed in parallel with paper testing)

- [ ] Verify current local exchange authorization, account/API eligibility, supported derivatives products and exchange documentation before connecting an actual account.
- [ ] Implement a signed read-only adapter for balances, positions, open orders, and contract metadata. Use fixtures/mocked responses for automated testing.
- [ ] Keep secrets in secure local configuration, outside the public repository. Never ask for keys in GitHub issues, screenshots, chat, logs, or code.
- [ ] Test actual connectivity only when permitted, with the least-privilege read-only key and no trading or withdrawal permissions.
- [ ] Reconcile local state against exchange balances, positions and orders; flag mismatches and block new activity rather than guessing.

**Acceptance:** Read-only access is independently validated in an eligible environment; no real order endpoints are reachable.

### Phase 5 — Execution design, simulation and safety gates (not live)

- [ ] Build and test an idempotent execution state machine with persisted order intents, unique client IDs, reconciliation after ambiguous responses, partial fills, reduce-only exits and exchange-native protective orders.
- [ ] Add restart recovery, stale market/account data checks, disconnect handling, an emergency stop, bounded leverage/exposure, daily loss limits and manual intervention procedures.
- [ ] Test rejected orders, network errors, duplicate requests, missing protections, orphaned orders, and persistence failures using mocks/replay.
- [ ] Obtain an independent security and operational review. Confirm local authorization, API eligibility, correct exchange permissions and documented rollback/recovery procedures.
- [ ] Review paper evidence and all limitations; no threshold or backtest result alone authorizes live trading.

**Acceptance:** All safety gates are documented and reviewed. No production execution is enabled in this phase.

### Phase 6 — Conditional live readiness (locked)

Live order submission is a separate future decision. Do not remove the current lock or introduce a live-mode feature flag that silently bypasses it. Any future implementation requires current legal/exchange eligibility, independent review of the completed tests and risk controls, a separately approved deployment plan, and the owner's explicit authorization. Never enable real trading solely on a paper win rate. If requirements cannot be met, remain paper-only.

## Working rules for GitHub Copilot and contributors

1. Review this roadmap, [README.md](README.md) and existing tests before every implementation task.
2. Work in small, reviewable changes with acceptance criteria. Preserve paper mode, local account security, and existing state; do not silently reset histories or change strategies.
3. Add regression tests for changed behavior; run the full applicable test suite and report actual results, including failures or untested integrations.
4. Do not move a planned feature to implemented until the corresponding change is merged and verified. Update this roadmap when work is completed or requirements change.
5. Keep confidential data and credentials out of the public repository. Do not introduce real-order submission or withdrawal functionality while live trading is locked.
6. Avoid claims of guaranteed profit, automated passive income, or unverified accuracy. Treat the bot as a research and risk-management tool.

## Paper-account implementation checkpoint

The custom-balance/account feature is implemented in this change and passed 36 automated tests in the development environment, including new migration, account-switching, risk, API authorization, restart and process-lock tests. Windows/Android device-level dashboard testing and owner review remain required; do not mark the broader Phase 1 complete until validated. The old Windows Basic-auth behavior is unchanged by this feature.

## Watchlist and equity protection checkpoint

The shared-wallet scanner, dashboard watchlist editor, 2:1/3:1 setting and optional minimum-equity stop are implemented for paper-only owner testing. Follow-up: the provider-based add/remove dropdown and single read-only market-detail selector are implemented, and the scanner prefers other fresh qualifying markets after a close using the same funds. The development suite passed 53 Python automated tests (including sequential LONG-to-SHORT wallet handoff, stale-signal rejection and listing discovery/failure), dashboard JavaScript syntax validation and a dependency-free UI event harness. Actual device/browser rendering remains to be tested. Follow-up: the separate Hyperliquid perpetual connector, initial STRK/INIT/ZEC watchlist, USDC labeling, mark/oracle/funding readout and no-fallback behavior passed 60 Python fixture tests and dashboard syntax/event tests; the owner metadata check succeeded but live candles remain unverified. Accounts remain isolated by feed and strategy, and the scanner uses a new scope instead of replacing old histories. Signals require the original closed-candle filters; relative volume ranking is an experimental heuristic. The account equity stop is evaluated from valid candle data, not a live exchange order or guaranteed balance; gaps and outages can exceed the limit. No additional data provider or live trading was added.

## Immediate next task

Test the Paper accounts panel on the owner's Windows PC and Android device. Fix the Windows login experience (Phase 1), verify it with tests, then validate the chosen STRK paper market-data feed. Continue collecting paper evidence before evaluating any actual exchange execution.

See [README.md](README.md) for startup commands, current risk assumptions, existing tests and detailed live-readiness limitations, and [ANDROID.md](ANDROID.md) for Android setup.

## Smart scanner / live quote paper execution

- [x] Opt-in automatic discovery of supported Hyperliquid native perpetuals;
  configurable 24h turnover filter, fair rate-budgeted batches, current candle
  coverage counters and one selected market detail view.
- [x] Independent public best bid/ask WebSocket for queued or held market.
  Closed-candle strategy retained; simulated entry on fresh quote with gap,
  spread, sizing and account risk gates; stops, targets and equity floor
  evaluated as fresh quotes arrive. Shared wallet, single position, sequential
  selection and persisted consumed setups. No real order path.
- [x] Retain older watchlist wallets unchanged; dedicated smart account scope,
  same configurable 2:1/3:1 reward:risk and absolute equity protection. Network
  and quote freshness gates; reconnect and manual resume after failures.
- [ ] Owner device smoke test: install websocket-client on Termux, verify
  metadata coverage and BBO access, actual network latency, startup warm-up,
  interrupted service and account persistence. Verify mobile visual layout.
- [ ] Improve broad-market coverage and efficiency via candle streaming or
  incremental aggregation, validated against REST closed candles. Current
  scanner's rotating batches may miss opportunities; no claim of higher
  win rate or validated profitability.
- [ ] Model depth-aware exits, venue fees/funding, contract rounding,
  liquidation and offline gap behavior; compare out-of-sample paper results
  after costs. Real execution remains locked.

## MEXC $10 execution-readiness checkpoint (live remains locked)

- [x] Implemented standalone offline capital/minimum-order budget inspection
  and optional MEXC public contract/ticker GETs. Conservative size constraints,
  stale/spread checks and fail-closed unknown country/account authorization.
- [x] Implemented optional, strictly GET-only signed account inspection
  (existing authorized read-only credentials, local masked input, no key
  persistence, fixed endpoint whitelist/no redirects). Checks assets,
  positions and ordinary orders; fixture-tested, not connected to owner
  account. Conditional/trailing/TP-SL orders, account modes, actual API fees,
  daily P&L and funding must still be reconciled.
- [x] Implemented separate offline SQLite order state rehearsal with unique
  persisted intent, one active intent, uncertainty/no-retry latch, partial
  fills/mismatched snapshots/protection coverage checks and acknowledgement
  only after fixture-confirmed flat state. No live exchange transport, no
  integration into actual bot execution, no exchange-side stop verification.
- [ ] Verify current local authorization for MEXC and account eligibility.
  Its app accessibility is not evidence of authorization; the Philippine SEC
  named it in the 2025 warning and MEXC has no API sandbox.
- [ ] Complete real MEXC-native signal/quote feed, full account and order
  reconciliation, realistic contract/fee/funding paper model, independently
  verified reduce-only protections, actual execution and crash recovery tests,
  plus separately approved deployment. Keep real-trading lock; do not raise
  leverage to make a 10 USDT trial fit minimum contract size.

## Experimental MEXC-native paper scanner checkpoint

Development implementation for pull-request review; owner device validation
and strategy effectiveness remain open.

- [x] Add opt-in public native MEXC USDT perpetual discovery and 5m candle
  history, 1h/15m/5m analysis, rotating paced batches and coverage metrics.
  Retain separate Hyperliquid/legacy wallets and the existing strategy.
- [x] Add independent timestamped REST order-book polling (~2 seconds plus
  latency); contract-size conversions, lot rounding down, entry liquidity
  cap, insufficient exit liquidity latch, stale/failure/rate-limit gates.
  No candle-based execution in this mode, no real order transport.
- [x] Preserve one shared virtual wallet, one position, configurable 2:1 or
  3:1 reward:risk and optional equity floor. Model published standard 0.08%
  API taker estimate per side and existing slippage (not account fee quotes).
- [ ] Owner Windows/Android public endpoint smoke tests; measure actual full
  catalog size, current 5m coverage, depth latency, throttling, and recovery.
  The 512-market retained-history cap and rotating scan may miss opportunities.
- [ ] Compare out-of-sample paper trade count, costs, expectancy, drawdown and
  stability across market regimes. No claim of profitable performance.
- [ ] Model actual funding, liquidation, mark triggers, full book depth and
  reconciliation. Eligibility, authorization, separate execution design and
  approval gates remain unresolved. Real execution stays locked.

## Unattended paper safety / notification checkpoint

- [x] Optional MEXC smart paper auto-recovery after narrowly classified
  temporary depth failure while flat; 3 distinct valid quotes, real
  post-fault closed-candle request, risk gates, invalidate old signals.
  Manual pause cancels; default off. Held/pending interruption and restart
  remain manual-entry-resume while monitoring existing paper positions.
- [x] Outbound-only, opt-in private Telegram paper events and local setup/test
  CLI, bounded durable queue with redacted diagnostics, retry/backoff and
  dashboard status. No exchange or Telegram remote command controls.
- [x] Detailed offline protection fixture check against persisted entry/stop/
  target/source, exact quantity, side, symbol, ID, active/reduce-only flags,
  and freshness. Strict fixture requires fresh empty protection list before
  acknowledging flat. Does not validate real MEXC protective orders.
- [ ] Owner device/network Telegram test and unattended paper recovery test,
  including real outage, sleep and restart behavior; record alert failures
  and scan coverage. Not guaranteed notifications or protected exits.
- [ ] Actual exchange-native protective order lifecycle and full reconciliation,
  fee/funding/liquidation, venue/account eligibility, out-of-sample performance
  review and separately approved deployment remain unresolved. Real execution
  stays locked.

## MEXC shared multi-position paper portfolio

- [x] Preserve legacy single-position default and existing account state.
  Opt-in per-account two-position setting, paused/flat edits, separate
  positions under one wallet, one candidate at a time, no duplicate symbol.
- [x] Bound new allocations to 32% per-position and 64% total margin,
  1% planned risk per entry and 2% combined reserve with shared daily and
  equity-floor headroom; size down for estimated costs and lot constraints.
- [x] Rotate public depth checks across active markets independently of
  candle scans; individual exits, symbol-specific alerts, combined floor
  exit latch, fresh quote gates, persistent open portfolio on restart.
- [x] Dashboard shared margin/slots/reserve and independent position details;
  deterministic portfolio regression and UI event harness coverage.
- [ ] Owner Windows/Android paper smoke test, extended multi-market cost,
  liquidity and correlation stress tests, real-data out-of-sample evaluation.
- [ ] Actual funding, liquidation, exchange execution/eligibility and
  protective-order reconciliation. Live trading remains locked.

The earlier single-position milestones remain valid for the default and
other data modes. Multi-position risk limits are admission checks and modeled
exits only; they do not guarantee losses stay within a budget.

### Manual MEXC paper exit controls

- [x] Authenticated close selected/all paper position requests with exact
  active account/position references and confirmation, pause/cancel candidate,
  cancel auto-recovery, persist exit intent, preserve existing protection.
- [x] Fill only from normal valid executable-side quote processing; journal
  modeled fees/P&L, wait for liquidity, keep request on restart. Settings and
  account switching remain locked until flat.
- [x] Fixture tests for single/multi positions, stale references, insufficient
  liquidity, saved requests, local HTTP authorization and UI controls.
- [ ] Owner device smoke test; real-money order management remains locked.

### Control diagnostics

- [x] Share the resume guard reason between status and local control actions;
  show HTTP status and exact safe refusal in the dashboard, including
  transient errors after a refresh.
- [x] Pause new paper entries if saving a control change fails; preserve
  existing state and do not expose raw filesystem exceptions.
- [x] Fixture coverage for refusal causes, HTTP responses and UI feedback;
  no change to strategy or paper/live execution permissions.

### Experimental SMC chart research (paper only)
- [x] Add optional baseline/shadow versus experimental 12-check mode for MEXC
  smart paper wallets; no change to baseline trade requirements.
- [x] Closed 15m swing structure (BOS / CHoCH), active fair value gaps and
  opposing-level target-room checks; display inputs and per-side results.
- [x] Persist account strategy, mark simulated entries/exits, compare fresh
  technical signal counts and show historical per-mode net paper P&L/win rate.
- [ ] Gather matched-window paper samples and implement controlled parallel
  A/B backtesting with realistic funding/liquidation, costs and out-of-sample
  validation; review correlation/exposure before considering further changes.
  No profitability claim or live-execution permission change.

### One-week parallel chart-strategy experiment
- [x] Two isolated 100-USDT paper wallets on one public MEXC native scanner
  and shared rotating quote worker. Baseline vs baseline plus chart checks;
  matching immutable risk and modeled execution settings.
- [x] Separate win rates, trade counts, realized/net P&L, modeled fees,
  drawdown, average trade and profit factor, positions and full persisted
  journals; 15-minute equity sample history.
- [x] Fixed seven-day window, explicit start/resume, saved deadline across
  restarts, entry cancellation and valid-quote closure requests at end;
  isolated local state and dashboard. No live orders.
- [ ] Run actual week-long comparison on owner device, evaluate sample size
  and gaps/downtime, add matched historical and longer out-of-sample tests.
  Funding/liquidation, depth impact and real execution remain unvalidated.
- [x] Separate A/B private Telegram alerts, daily closed-trade summaries and final results.
- [ ] Exportable comparison reports and owner-device Telegram delivery verification.

### Comparison research plans and chart visualizations
- [x] Persist entry-time decision snapshots and actual exit results; wins,
  losses, P&L and counts by direction, market and recorded condition.
  Unrecorded historical conditions remain Unknown.
- [x] Live cached 15m candle visualization with FVG, order-block zones,
  sweeps and paper trade levels; immutable saved entry candle charts.
- [x] Closed-candle liquidity sweep and order-block observations on classic
  runs, optional fixed new enhanced 14-check B variant. Existing weekly
  comparison settings and deadline preserved.
- [x] Outbound-only opt-in A/B labeled Telegram alerts and deduplicated
  daily/final reports; use the local bounded queue without credentials in repo.
- [ ] Verify actual rendered dashboards and Telegram delivery on the owner
  device; collect adequate samples before assessing added filters.
