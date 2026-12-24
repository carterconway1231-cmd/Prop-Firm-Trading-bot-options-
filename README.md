# propbot

A research harness for a rule-based intraday futures strategy aimed at a prop-firm
evaluation. It implements the pre-registration protocol: lock the rules, split the
data by year, grid-search only on development, gate, then validate and simulate the
firm's lifecycle. It does **not** place live orders.

## Quick start

```bash
pip install pandas numpy pytest
python -m pytest -q tests          # fill rules, look-ahead, lifecycle sanity
python -m propbot synth            # synthetic bars for testing code only (no edge by construction)
python -m propbot grid             # Step 3-4: dev-set grid + screening gate, per market
python -m propbot validate         # Step 5: each market's top candidate on year N-1, no tuning
python -m propbot holdout          # final proof on year N; run once
python -m propbot lifecycle --splits dev,validation   # Step 6: Monte Carlo eval + funded, per market
```

`validate`, `holdout` and `lifecycle` take `--market MES` to run one market (default: every market
with a dev-gate candidate). Every research command takes `--end YYYY-MM-DD` and `--exam`.

Real data goes in `data/<SYMBOL>.csv` with columns `timestamp,open,high,low,close,volume`,
1-minute bars, timestamps in exchange time (CT for CME). You need at least 3 calendar years
up to 2024-12-31 (see the lock below).

## The 2025-26 lock

2025 and 2026 are locked exam years (the vault's 2025-26 lock, applied to this harness on
2026-12-19). Every command reads bars up to **2024-12-31**
only, compared by calendar date, even if the CSV holds later bars. An `--end` on or after
2025-01-01 is refused. The only way past it is `--exam` (Carter's OK only); it prints a warning.
The year split runs on what is left, so 2021-24 data gives dev 2021-22, validation 2023, holdout
2024. `results/candidates.json` records the data window, and `validate`/`holdout` refuse to run on
a different window than the grid used.

## The prop gate is per market

Carter's prop gate (2026-12-06, changed 2026-12-07) judges a strategy **per market**: a bot can run
a different strategy on each market, so one strategy does not need to work on several. The old
"at least two markets" rule is gone. On each market the strategy must still work on at least
`min_timeframes_per_market` (2) timeframes, with every timeframe clearing the bar (mean > 0,
t > `min_t_dev` on dev and > `min_t_validation` on validation, best-1%-day share < 50%).
`results/candidates.json` keeps candidates per market, and a market is validated only with params
that passed the dev gate on that same market. The lifecycle sim (gate rule 5) runs on one market's
trades at a time.

## Placeholder firm rules

The `[firm.evaluation]` and `[firm.funded]` rules in `protocol.toml` are placeholders and say
`placeholder = true`. While any section used is a placeholder (or has no flag), the lifecycle
verdict is **NOT-EVALUATED**, never PASS: the numbers say nothing about a real firm. Copy in the
firm's written rules and set `placeholder = false` (Step 8) to get PASS or FAIL.

## Where things are

| File | What it does |
|---|---|
| `protocol.toml` | The pre-registered rules: hypothesis, session, stop/target, costs, grid, gate thresholds, firm rules. Its hash is stamped on every trial. |
| `propbot/engine.py` | Deterministic bar engine. Entries at next open, exits before entries, pessimistic same-bar stop/target, gaps fill at open, 1 tick slippage each side, daily-limit auto-liquidation, profit cap. |
| `propbot/strategies.py` | `orb` (opening-range breakout) and `vwap_revert` (VWAP fade, TWAP fallback with no volume). Signals at bar *i* use only bars before *i*. |
| `propbot/metrics.py` | Mean daily P&L, t-stat, Sharpe, max drawdown, win rate, share of profit from the best 1% of days. No-trade days count as zero. |
| `propbot/data.py` | CSV loading, resampling, year splits, and the 2025-26 lock (`apply_lock`, default end 2024-12-31). |
| `propbot/research.py` | Year splits, grid, per-market gate (every timeframe on that market must pass), locked validation/holdout per market with an access log, lifecycle verdict (NOT-EVALUATED on placeholder firm rules). |
| `propbot/lifecycle.py` | Block-bootstrap Monte Carlo of evaluation then funded phase to N payouts, with trailing/static drawdown, daily limits, consistency and payout rules. |
| `results/` | `trials.csv` (every trial ever run), `grid_summary.csv`, `candidates.json`, `access_log.csv`. |

## Guard rails built in

* Validation and holdout refuse to run unless the params passed the dev gate and `protocol.toml`
  is unchanged since the grid ran. Every look is logged and repeat looks print a warning.
* The gate is judged per market: each market needs at least two timeframes, and every timeframe
  on it must have mean > 0, t above the threshold, and best-1%-day share < 50%. Other markets
  don't count for or against it.
* Research reads data only up to 2024-12-31 unless `--exam` is given.
* Placeholder firm rules give a NOT-EVALUATED lifecycle verdict, never PASS.
* The lifecycle sim applies each phase's own daily limits to the raw trade stream, and checks
  each trade's worst open P&L against the daily limit and drawdown floor.

## Known simplifications

* One position at a time per instrument; fixed contracts.
* Lifecycle bootstrap treats days as exchangeable within 5-day blocks; it can't model regime change.
* Intraday trailing drawdown uses the best closed-trade equity during the day, not tick highs.
* Firm rules in `protocol.toml` are placeholders (`placeholder = true`) until you replace them with the firm's written rules (Step 8).

# topstep_sim: Topstep 50K Combine + Express Funded Account simulator

Simulation only (no broker, no orders). Rules: `docs/topstep-50k-spec.md`, built from Topstep's own help pages
copied on 2026-12-18 into `docs/topstep-rules-2026-12-18/`. Every Topstep number is a parameter in
`topstep_sim/rules.py`; every assumption is printed with each report.

```bash
pip install -r requirements.txt
python -m pytest -q tests
# typed numbers (gross $ per contract)
python -m topstep_sim numbers --win-rate 0.47 --avg-win 1050 --avg-loss 350 --trades-per-day 0.85
# trade log CSV: date,pnl[,mae]  (or propbot's exit_time,pnl,mae); R logs with --risk-scale
python -m topstep_sim tradelog examples/es_orb_cloud_forward_19_R.csv --risk-scale 350 --exam
python -m topstep_sim optimize numbers --win-rate 0.47 --avg-win 1050 --avg-loss 350 --trades-per-day 0.85
python -m topstep_sim page out.html --tradelog examples/es_orb_cloud_forward_19_R.csv --risk-scale 350 --exam
```

The 2025-26 lock applies here too: a trade log with any trade dated 2025-01-01 or later is refused unless you pass
`--exam` (Python: `exam=True`), Carter's OK only; it prints a warning. The example ES log is the 2026 forward exam,
so its commands above carry `--exam`. The HTML page loads Plotly from its CDN, so it needs internet to draw its charts.

What it models: intraday MLL touch through each trade's worst open loss, end-of-day trailing floor locking at
$50,000, the 55% consistency target raise, 2-day minimum, the optional $1,000 DLL (default on), resets/credits/rebills,
both purchase paths (NAF $85 with DLL / Standard $49 + $149 activation), the XFA ($0 start, scaling plan, Standard or
Consistency payout path, 50% of balance up to the cap, 90/10, MLL to $0 after the first payout, optional Back2Funded).

Carter's gate (Prop-firm gate 2026-12-07, rule 5) is read as: P(pass on the FIRST attempt) > 70% and breach before the
second payout < 30% per funded account. Futures-backtest input (mode c) waits for a futures data source; feed propbot
trade CSVs through `tradelog` meanwhile.

ES orb_cloud re-run (2026-12-18): `examples/es_rerun_2026-12-18.py` / `.json`, page `examples/es_forward_page.html`.

# amtflow: Auction Market Theory, volume profile and order flow research

A mechanical NQ strategy family (3 setups times 7 order-flow confirmations). Only real trades and quotes can judge it, and that history is not here yet, so
**no edge has been shown.** Research and simulation: the package has no broker connection, no network code and no place for a key. Start with the
[ranking](docs/amtflow/RANKING.md) and the [journal](docs/amtflow/JOURNAL.md).

```bash
pip install -r requirements-research.txt
python -m pytest -q tests/amtflow
python -m amtflow status                 # New York time, session, contract, next day the baseline may trade
python -m amtflow backtest synthetic     # the whole report on made-up data: tests the software, proves nothing
python -m amtflow backtest tapes/        # all 21 strategies; the last 20% of days stays sealed until --final
```

| Read | For |
|---|---|
| [SPEC](docs/amtflow/SPEC.md) | Every rule, fill assumption and pass criterion |
| [JOURNAL](docs/amtflow/JOURNAL.md) | Every result, failed ones included, and every fault found |
| [RANKING](docs/amtflow/RANKING.md) | What is worth testing first, and why nothing is ranked as robust |
| [OPERATING](docs/amtflow/OPERATING.md) | Install, commands, observer, the simulated autonomous loop, component map |
| [Topstep's automation rules](docs/topstep-rules-2026-12-24/automation-rules.md) | What a bot may do there, in short quotes with links |

The playbook for trading by hand is personal and lives in the owner's private notes.

| Code | What it does |
|---|---|
| `amtflow/signals.py`, `orderflow.py`, `profile.py` | Levels, footprint and the 21 signals, the same code for replay and live events |
| `amtflow/backtest.py`, `report.py`, `stats.py`, `prop.py` | Fills, sealed split, day-by-day bootstrap, Holm correction, Topstep simulator |
| `amtflow/adapters/mbo.py`, `tape.py`, `calendar.py` | Market-by-order import, data checks, sessions and rolls, the 2025-26 lock |
| `amtflow/risk.py`, `execution/` | Risk engine, order manager, journal and the autonomous loop. Simulated or disabled only |
| `amtflow/live.py`, `observer.py`, `dashboard.py` | Read-only observer, midpoint scoring, one-page dashboard |
| `feed/topstepx.py` | The only network code: read-only TopstepX quotes and trades for the observer, on the owner's own computer. Never tried on the real service |
| `amtflow/config/` | The frozen baseline (hash pinned by a test), the pass criteria, the forward-test rule and 24 one-change experiments |
