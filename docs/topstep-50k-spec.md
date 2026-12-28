# Topstep 50K simulator: build spec (2026-12-18)

Approved plan: Stock-Bots-Brain `Proposals/Topstep 50K simulator plan 2026-12-18.md`.
Official rule copies (fetched 2026-12-18): `docs/topstep-rules-2026-12-18/*.txt`. Every rule below names its file.
Simulation only: no broker, no orders, no keys. Python 3 + numpy (+ pandas for CSV, plotly for the page).

## 1. Rules (defaults; every number is a parameter in `topstep_sim/rules.py`)

### Trading Combine 50K (`8284197-trading-combine-parameters.txt`, `8284208-consistency-at-topstep.txt`)
- Start balance $50,000. Profit target $3,000. Minimum 2 trading days (a day with at least one trade). No time limit.
- Maximum Loss Limit (MLL) $2,000. Floor = min(highest end-of-day balance so far − 2,000, 50,000). It never moves down.
  Locks at $50,000. Touching it ("hit or go below", i.e. equity ≤ floor) at any time, even unrealized, fails the account.
  Example from Topstep: balance $50,000, MLL $48,000; make $500 → MLL $48,500.
- Consistency: best single day must be ≤ 55% of the profit target. Effective target = max(3,000, best_day ÷ 0.55).
  Best day = largest end-of-day net P&L of any day (losses never reset it). Examples: $1,600 best day ok;
  $1,800 → $3,272.73 (Topstep rounds to $3,273); $2,200 → $4,000. "55% is a hard line, not rounded."
- Pass is checked at end of day: profit (balance − start) ≥ $3,000 AND best day ≤ 55% × profit AND trading days ≥ 2
  (the same as profit ≥ effective target, but compared as a share so an exact 55% day is allowed; only binary
  floating-point error is tolerated, nothing is rounded). The XFA 40% rule is compared the same way.
- Position limit 5 minis / 50 micros (10:1). Contract counts are minis unless `--micro` (`micro=True`) is given; micros
  count 1/10 of a mini for this limit and for the XFA scaling plan, and the default commission becomes MES $1.22. Flat by 3:10 PM CT (all trades are intraday; the engine has no overnight).
- Daily Loss Limit (DLL) $1,000, optional (Carter: model WITH it; default on, switchable off). When day P&L
  (including open loss) reaches −$1,000 the position is flattened and trading stops for the day. Not a failure.
- If the same trade would reach both the DLL and the MLL, whichever level is nearer is hit first; ties count as an MLL
  touch (conservative).

### Subscription, resets, fees (`8284121-…subscriptions.txt`, `8284128-what-is-a-reset.txt`, `14289835-topstep-pricing-and-payment-questions.txt`)
- Two purchase paths (cannot change after purchase):
  - Standard path: $49 / month, reset $49, XFA activation $149 once per XFA. Topstep lists a Responsible Trading
    Advantage for "Express Funded Account Activations" with a DLL but shows no amount. ASSUMPTION: $0 off
    (parameter `STANDARD_DLL_ACTIVATION`, default $149).
  - No Activation Fee (NAF) path: $95 / month, reset $95, activation $0. With a DLL added at purchase, NAF gets the
    "Responsible Trading Advantage": $10 off → $85 / month (pricing page shows $85 / $95). ASSUMPTION: the reset is
    also $85 with the DLL (pricing page shows the 100K reset at its discounted monthly price $129). Parameter.
- Rebill every 30 calendar days (model: every 21 trading days, parameter). Each rebill adds 1 Reset Credit.
- A reset (credit or purchased) restores balance, MLL, consistency and day count, and pushes the next rebill to 30 days
  after the reset. Max 2 resets per account per day. Model: after a breach, reset before the next trading day; use a
  credit if one is banked, else buy a reset.
- Passing cancels the subscription (no more rebills). A career stops when the Combine passes or when a give-up limit is
  reached (`max_months`, default 12, and/or `max_spend`, default none). Report the give-up share.
  `max_months` is elapsed time: the career gives up after `max_months` × rebill period (21) sessions, counted across
  resets, not after `max_months` months billed (a trader who resets more often than every rebill period is never
  rebilled but still runs out of time). `max_spend` is checked before every subscription charge (the first month
  included) and every bought reset; the activation fee on a pass is paid regardless.
- Commissions (`8284213-topstepx-commissions-and-fees.txt`): ES $3.78, MES $1.22 round turn per contract, deducted from
  P&L. Typed-in numbers are treated as GROSS (commission subtracted); trade-log P&L is treated as NET unless
  `--gross` is passed.

### Express Funded Account (XFA) (`8284215-…xfa-parameters.txt`, `8284233-topstep-payout-policy.txt`, `8284223-…scaling-plan.txt`)
- Balance starts at $0. Combine profit does not carry over.
- MLL $2,000: floor = min(highest EOD balance − 2,000, 0). ASSUMPTION (Payout Policy: "We recommend reaching a balance
  where your MLL is at $0"; "MLL is set to $0 after your first Payout. If it's already at $0, it stays there"): it trails
  EOD like the Combine and locks at $0. After the first payout the floor is $0 permanently. Touch = account closed.
- DLL carries over from the Combine ($1,000, same mechanics).
- Scaling plan: max contracts by balance at the start of the session (does not increase mid-session). 50K table (image
  fetched 2026-12-18, `8284223-scaling-plan-table.png`): below $1,500 → 2 lots; $1,500–$2,000 → 3; above $2,000 → 5. Contracts above the cap are cut to the
  cap for that day (P&L and MAE scale per contract). Parameter; flagged in every report.
- Payout path chosen at activation:
  - Standard: 5 winning days (day net P&L ≥ $150) in the current window, AND net profit since the last payout > $0
    (first payout exempt).
  - Consistency: ≥ 3 trading days in the window AND largest single-day net profit ÷ window net profit ≤ 40% (window net
    profit > 0). Not rounded.
- Window: starts at activation; after a payout request it restarts on the trading day AFTER the request day (the request
  day never counts). A day locks at 4:00 PM CT and the next trading day starts at 5:00 PM CT ("A request submitted
  after 5:00 PM CT belongs to the next trading day"), so a trader can request on the eligible day itself. Model:
  eligibility checked at end of day d; request made on day d after the lock (day d is the request day, already counted
  in the old window); the new window starts on day d+1. Option `request_next_session=True` (conservative): request at
  the start of d+1, which is then excluded from the new window. Flagged in every report.
- Amount: min(50% of balance, cap). 50K caps: Standard $2,000, Consistency $3,000; DOUBLED when the DLL was added at
  Combine purchase (limited-time offer since 2 Jun 2026): $4,000 / $6,000. Minimum payout $125 (if 50% of balance
  < $125, no request). Trader keeps 90% (90/10) from the first dollar. ASSUMPTION: the trader joined the Topstep
  dashboard on or after 12 Jan 2026 (earlier joiners keep 100% of their first $10,000 of lifetime profits; parameter
  `split_free_first`, tracked per XFA). Payout method fee default $0 (Aeropay / prop-to-brokerage; ACH $30).
- After each payout: MLL floor $0 permanently; window and day count restart.
- Back2Funded (`12060405-back2funded…txt`): if the XFA is lost BEFORE its first payout, up to 2 reactivations at $599
  ($549 with DLL), same size and rules, balance back to $0. Default OFF; switch on to compare.
- Horizon for the XFA stage: until breach, or `payout_goal` payouts (default 3), or `xfa_max_days` (default 252).
  Live Funded call-up is not modelled.

## 2. Inputs (three modes, in Carter's order)

Every mode produces a sampler of trading DAYS. A day is a list of trades in time order; a trade is
`(pnl, mae)` per contract-unit already multiplied by contracts, where `mae ≤ 0` is the worst open P&L during the trade
(≤ min(pnl, 0)). No-trade days count as calendar sessions but not as trading days.

(a) Typed numbers (`ParametricInput`): win_rate, avg_win $, avg_loss $ (positive number), trades_per_day (Poisson mean,
    or fixed int with `fixed_trades=True`), contracts, commission per contract round turn, `winner_mae_frac`
    (worst open loss of a WINNING trade as a fraction of avg_loss; default 1.0 = conservative: every winner first went to
    the full stop), losers have mae = −avg_loss. Optional `win_sd`/`loss_sd` for normal spread (truncated at > 0).
(b) Trade-log CSV (`TradeLogInput`): columns `date,pnl` and optional `mae` (also accepts propbot's trades CSV:
    `exit_time,pnl,mae`). Groups by Topstep's trading day, which starts at 5:00 PM CT: a trade at 6 PM on Monday counts for
    Tuesday. (The 2025 lock goes by the calendar date.) Fills every weekday between first and last day with an empty day
    (holidays ignored), then draws whole days with replacement (iid by default, `block` > 1 for block bootstrap).
    Unknown mae → `min(pnl, 0)` is NOT used; default unknown-mae rule is `mae = min(pnl, -abs(mean loss))` (conservative)
    with an option `--mae-unknown close` for the optimistic close-only check.
    `--log-contracts N` says the log was made with N contracts; `--contracts` then resizes its P&L. A log with fewer than
    100 traded days can fail the gate but never pass it.
    Optional `--risk-scale` to rescale $ (e.g. R-multiple logs × $ risk). A positive `mae` value is rejected (MAE
    must be the worst open P&L as a number ≤ 0). Timestamps with UTC offsets (which change across DST) are converted
    to Chicago time before grouping by date. A block bootstrap never cuts a block at an internal chunk boundary.
(c) Futures backtest: not built yet (needs a futures data source). Interface stub `from_backtest()` raises
    NotImplementedError with a clear message; mode (b) accepts propbot trade CSVs in the meantime.

## 3. Engine (`topstep_sim/engine.py`)

- `simulate_combine_day(trades, state, rules, controls)` → day result. Per trade, in order:
  1. Stop rules before the trade: if a personal daily profit stop or loss stop (controls) has been reached, stop.
  2. Headroom to MLL = balance + day − floor; headroom to DLL = dll + day. If mae ≤ −min(headrooms): the nearer level is
     hit. MLL (also on ties) → FAIL, day ends. DLL → day = −dll, day ends (not a failure).
  3. Else day += pnl. Then if day ≤ −dll (closing loss beyond the DLL) → day = −dll, stop.
- End of day: balance += day; update best day (only if the day traded), max EOD, floor, effective target; check pass.
- `run_career(sampler, rules, fees, controls, rng)` → dict: passed, days, attempts, resets_bought, credits_used,
  months_billed, total_fees, first_attempt_passed, gave_up.
- `run_xfa(sampler, xfa_rules, rng)` → dict: outcome (breach / goal / timeout), payouts list (gross, net), days,
  breached_before_first, breached_before_second, reactivations, b2f_fees.
- `simulate(input, config, n_paths, seed)` → summary dict (below). Fully seeded: same seed → identical output.
  Each path has its own random stream spawned from the seed (common random numbers across optimizer settings).
  `n_paths` must be ≥ 1. Vectorise only if simple; correctness first. 20,000 paths of a 1-trade-a-day input must finish in < 60 s.

## 4. Outputs (summary dict + CLI table + JSON)

- Combine: P(pass within give-up limit), P(pass on first attempt), P(bust on first attempt), mean/median attempts,
  median trading days and months to pass, expected fees per career, expected cost per pass (E[fees] ÷ P(pass)).
- XFA: P(first payout), P(breach before first payout), P(breach before second payout) (Carter's gate uses "funded
  breach" < 30%: report breach before 2nd payout), expected net payout $ to trader, mean number of payouts.
- Money in vs money out: E[net payouts] − E[all fees] per career (Combine fees + activation + Back2Funded).
- Carter's gate line (`Manager/Prop-firm gate 2026-12-07.md`): PASS only if P(pass on the FIRST attempt, no resets) > 70% (rule 5 "pass the eval"; with unlimited resets almost any positive edge passes) AND funded breach < 30%.
  With `payout_goal` < 2 the XFA stops at the first payout, so breach before the 2nd payout cannot be measured: the
  number and the gate are reported as n/a.
- Every report prints the assumptions flagged above (reset price with DLL, XFA MLL lock, scaling-plan boundaries).

## 5. Optimizer (report only, `topstep_sim/optimize.py`)
Grid over contracts, daily profit stop (none, 600, 900, 1200, 1500, 1600) and daily loss stop (none, 300, 500, 750)
→ P(pass), E[cost], pass chance per $100, net EV. Plus a win-rate × R-multiple grid of P(pass) for a heatmap.

## 6. CLI (`python -m topstep_sim ...`)
- `numbers --win-rate 0.47 --avg-win 1050 --avg-loss 350 --trades-per-day 0.85 [--path naf|standard] [--no-dll]
  [--xfa-path standard|consistency] [--paths 20000] [--seed 7] [--json out.json]`
- `tradelog FILE.csv [same options] [--block 5] [--mae-unknown conservative|close] [--gross]`
- `optimize numbers|tradelog ...` (a given `--contracts`, `--profit-stop` or `--loss-stop` pins that dimension of the
  grid; the header prints the grid actually swept) and `grid --win-rates ... --r-multiples ...`
- `page OUT.html ...` writes a Plotly page (pass/bust bars, cost distribution, days-to-pass histogram, optimizer table,
  win-rate × R heatmap, assumptions box). Use `include_plotlyjs="cdn"`.

## 7. Tests (`tests/test_topstep_sim.py`, pytest, must all pass, fast < 60 s)
- Consistency target: $1,600 best day → target 3,000; $1,800 → 3,272.73 (≈ $3,273); $2,200 → 4,000; a later
  losing day does not lower the best day.
- MLL: +$500 EOD from $50,000 → floor $48,500; floor locks at $50,000 (EOD $52,500 → floor 50,000, not 50,500);
  floor never moves down after a losing day; intraday touch by MAE fails even when the trade closes green; equity
  exactly at the floor fails.
- Min 2 days: $1,500 + $1,500 passes on day 2; a single $3,000 day cannot pass on day 1 (also raises target to 5,454.55).
- DLL: trade with mae −1,200 and pnl +300 → day = −1,000, stop, no failure; DLL off → same trade continues.
- DLL vs MLL nearest-first and tie → MLL.
- Fees: a breach with a banked credit uses the credit; without, buys a reset; rebill pushed 21 days after a reset;
  NAF+DLL $85, Standard $49 + $149 activation on pass.
- XFA: Standard needs 5 days ≥ $150; payout = min(50% × balance, cap); caps 2,000/3,000, doubled with DLL; 90% to
  trader; floor $0 after first payout; request on the eligible day, new window from the next session (option: request next session, excluded); Consistency path 40% rule.
  Topstep's own payout table example: balance $6,000 → cap-limited payout, etc.
- Gambler's ruin: rules with consistency off, static floor (no trailing), min days 0, DLL off, one ±$100 trade a day,
  p = 0.5 → P(+3,000 before −2,000) = 0.40 ± 0.015 (20,000 paths); p = 0.55 → formula
  (1 − (q/p)^20) / (1 − (q/p)^50) within ± 0.015.
- Seeded reproducibility: same seed → identical summary.
- Trade-log CSV: parses `date,pnl[,mae]` and propbot `exit_time,pnl,mae`; empty weekdays become zero-trade days.
