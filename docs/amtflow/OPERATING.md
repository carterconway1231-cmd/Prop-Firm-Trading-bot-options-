# Installation and operating instructions

Everything here is research software. **It cannot place an order**: the package has no broker connection, no network code and no place
for a password. Only two order "adapters" exist, one that refuses everything and one that simulates.

## 1. Install (Mac, Windows or Linux computer)

1. Install Python 3.12 or newer and Git.
2. Download the repository: `git clone https://github.com/carterconway1231-cmd/Prop-Firm-Trading-bot-options-.git`
3. Open a terminal inside that folder.
4. Type `python -m venv .venv`, then `.venv/bin/pip install -r requirements-research.txt` (Windows: `.venv\Scripts\pip`).
5. Check it: `.venv/bin/python -m pytest -q tests/amtflow`. Every line should pass.

On an iPhone you do not install anything. Ask Claude in a cloud session to run a command and read the answer in the chat.

## 2. The commands

All start with `python -m amtflow`.

| Command | What it does |
|---|---|
| `status` | New York time, session, contract, next day the baseline may trade |
| `import-mbo FILE.parquet NQ tapes/ 2024-03-05 2024-03-06` | Turns market-by-order files into session tapes |
| `validate tapes/*.npz` | Checks gaps, order, crossed quotes, unknown sides. Bad tapes are refused later |
| `levels tapes/X.npz` | POC, VAH, VAL and volume nodes of one session |
| `selectivity tapes/*.npz` | How often each confirmation is true, without looking at profit |
| `backtest tapes/ --symbol NQ --out report.json` | The first question, and all 21 strategies on the development and validation days |
| `backtest tapes/ --final` | Opens the sealed last 20%. **Once.** Every look is written to `docs/amtflow/looks.jsonl` |
| `backtest tapes/ --prop-paths 5000` | Adds the Topstep 50K simulator for each strategy |
| `experiments tapes/ --out exp.json` | The 18 single changes next to the baseline, development days only |
| `observe NQH7 2026-12-29 levels/` | The read-only observer, fed by event lines (section 4) |
| `autopilot PREV.npz DAY.npz --limits my.toml --journal j.jsonl` | The full loop on one recorded day, simulated fills (section 5) |
| `dashboard page.html --report report.json ...` | One HTML page with every result file you give it |

Data dated 2025 or later is locked. Every command that shows trades or results refuses it unless `--exam` is added, and that needs the owner's OK. `validate`,
`levels` and `selectivity` accept any day, because they never look at what price did after a signal. Watching today's session with `observe` is always allowed.

## 3. Getting tick data

Two sessions in a row of the same contract are the minimum for one test day. The first question needs every NQ session from 2021-01-04 to 2024-03-14, trades and
quotes. Some confirmations can never get an answer ([journal, R6](JOURNAL.md#r6-how-much-history-an-answer-needs)). Sources and prices as of 2026-12-24 are in the
[journal](JOURNAL.md#5-data-options). Nothing has been bought.

## 4. The read-only observer

It reads one JSON object per line and prints a line for every signal attempt. Prices are whole ticks (price divided by 0.25).

```
{"k": "q", "ts": 1798554600000000000, "rx": 1798554600012000000, "bid": 100400, "ask": 100402}
{"k": "t", "ts": 1798554600100000000, "rx": 1798554600111000000, "px": 100402, "sz": 3, "side": 1}
```

`q` is a quote and `t` a trade. `ts` is the exchange's time and `rx` the time it arrived, both in nanoseconds. `side` is 1 when the buyer was the
aggressor, -1 for the seller, 0 if unknown.

A normal day:

1. **Day one collects.** With no profile for yesterday it says `collecting only`. After a complete session it stores that day's levels.
2. **Day two observes** with the stored levels. It never replaces a missing profile with an older one.
3. At the end it prints Price against Reward: kept, rejected, up, down, average and median move, missing scores, coverage and feed delay.

**What is missing:** the small program that receives TopstepX data and writes these lines. It is not written, because the ProjectX
documentation could not be opened from here and guessing field names would be worse than waiting. Topstep's rules (quoted in
[automation-rules.md](../topstep-rules-2026-12-24/automation-rules.md)) say orders must come from your own device, with no VPS or VPN. So it will run on your PC, never
here. Another platform's feed may be used to watch and to log, but Topstep prohibits trading on an external feed, so it can never lead to a TopstepX order.

**Next possible dates:** collect on Monday 2026-12-28 and observe on Tuesday 2026-12-29. December 24 is a short day, the 25th is closed,
and the 28th follows a short day, so none of them can be a signal day.

## 5. The autonomous loop (execution disabled)

`autopilot` runs signal, plan, size, risk check, order, stop and target, time exit and bookkeeping without any human or language model. Orders go to a
pretend exchange that fills with the backtester's rules. Tests prove both give identical trades, also after crashes in the middle of a trade. One difference is on
purpose: after the feed was silent for more than 2 seconds, or sent no trade for more than 15, the loop refuses every signal until that edge has been quiet for two
complete minutes, because a price or a whole attempt may be missing. On the two real days that never happened.

1. Copy `amtflow/config/limits.example.toml` and fill in the account's own written limits. The four zeros are refused on purpose. If the drawdown floor never locks,
   leave that line out.
2. Run it on consecutive days with the same journal file. Balance, limits and kill switch carry over. Starting the same day again changes nothing.
3. Add news windows with `--no-trade 13:55-14:15` (New York time, repeat for more).
4. After a **halt** it takes no more trades until a person calls `manual_reset` with a note. While halted it keeps the market flat, so do not trade the
   same account and market by hand in the meantime.

### What stands between this and a real order

All of these are still closed, and each needs its own decision from you:

- [ ] A strategy that passes the final test on real tick data. None has.
- [ ] A forward test on live data that agrees with it.
- [ ] A connected adapter, written against the official ProjectX documentation and tested for lost messages and partial fills.
- [ ] A check for a late feed. The loop notices when data stops, not when it arrives late. Only the observer measures the delay today.
- [ ] Your written OK for one named account and one named risk file. This includes Practice accounts.
- [ ] `LIVE_EXECUTION_ENABLED` changed in the code, in a reviewed pull request.

Live Funded accounts cannot use the API at all (Topstep help page 10657969, read 2026-12-24), so a passing bot would have to stop there.

## 6. Where each part lives

| # | Component | Code | State |
|---|---|---|---|
| 1 | Market data ingestion | `adapters/mbo.py`, `tape.py`, `live.py` | Files work. No live connection |
| 2 | Volume profile | `profile.py` | Done |
| 3 | Auction context | `signals.py`, day labels in `backtest.py` | Done |
| 4 | Order flow | `orderflow.py`, `signals.py` | Done |
| 5 | Signal engine | `signals.py` | Done, same code for replay and live |
| 6 | Position sizing | `risk.py` | Done |
| 7 | Independent risk management | `risk.py` | Done |
| 8 | Order management | `execution/oms.py` | Done, simulated only |
| 9 | Stop and target management | `execution/oms.py`, `execution/autopilot.py` | Done, simulated only |
| 10 | Connection monitoring | `execution/oms.py` (2-second heartbeat), `live.py` (feed delay) | Done, simulated only |
| 11 | Duplicate-order prevention | `execution/oms.py` | Done |
| 12 | Position reconciliation | `execution/oms.py` | Done, simulated only |
| 13 | Session shutdown | `execution/oms.py` (15:55 ET) | Done |
| 14 | Kill switch | `risk.py`, `execution/oms.py` | Done |
| 15 | Trade journal | `execution/journal.py` | Done |
| 16 | Dashboard | `dashboard.py` | Done |
| 17 | Crash recovery | `execution/oms.py`, `execution/autopilot.py` | Done, simulated only |

## 7. Rules for whoever continues

- Never edit `config/baseline.toml`. A new idea is a new file in `config/experiments/` that changes one thing.
- 10 and 40 lots are NQ numbers. ES, MNQ and MES need their own, chosen on development days only.
- Synthetic data tests the software. It is marked `synthetic` everywhere and never counts as evidence.
- Every run that looks at profit gets a line in the [journal](JOURNAL.md), also when it fails.
