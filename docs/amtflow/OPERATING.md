# Installation and operating instructions

Everything here is research software. **It cannot place an order**: the package `amtflow` has no broker connection, no network code and no place
for a password. There are three order "adapters": one refuses everything, the other two only simulate. The only code that uses the network is the
[TopstepX feed](#the-topstepx-feed), a separate folder that can read market data and nothing else.

## 1. Install (Mac, Windows or Linux computer)

1. Install Python 3.12 or newer and Git.
2. Download the repository: `git clone https://github.com/carterconway1231-cmd/Prop-Firm-Trading-bot-options-.git`
3. Open a terminal inside that folder.
4. Type `python -m venv .venv`, then `.venv/bin/pip install -r requirements-research.txt` (Windows: `.venv\Scripts\pip`).
5. Check it: `.venv/bin/python -m pytest -q tests/amtflow`. It takes a few minutes and has to end with "passed" and no "failed".
6. Make a folder for data next to the repository, for example `amt-data`, and keep tapes, levels, limits, journals and reports there. The repository is
   public, so none of that belongs in it.

On an iPhone you do not install anything. Ask Claude in a cloud session to run a command and read the answer in the chat.

## 2. The commands

All start with `.venv/bin/python -m amtflow` (Windows: `.venv\Scripts\python -m amtflow`). Folder names are examples.

| Command | What it does |
|---|---|
| `status` | New York time, session, contract, next day the baseline may trade |
| `import-mbo FILE.parquet NQ tapes/ 2024-03-05 2024-03-06` | Turns market-by-order files into session tapes. Any other format needs its own small importer first |
| `validate tapes/*.npz` | Checks gaps, silences, order, crossed or far away quotes, unknown or reversed sides. Bad tapes are refused later |
| `levels tapes/X.npz` | POC, VAH, VAL in prices and in ticks, and volume nodes, of one session |
| `selectivity tapes/*.npz` | How often each confirmation is true, without looking at profit |
| `backtest tapes/ --symbol NQ --out report.json` | The first question, and all 21 strategies on the development and validation days |
| `backtest tapes/ --final` | Opens the sealed last 20%. **Once.** Every look is written to `docs/amtflow/looks.jsonl` |
| `backtest tapes/ --prop-paths 5000` | Adds the Topstep 50K simulator for each strategy |
| `experiments tapes/ --out exp.json` | The 24 single changes next to the baseline, development days only. `overnight` also needs the night: `import-mbo --overnight` |
| `observe NQH7 2026-12-29 levels/ --out day.json --tape day.npz` | The read-only observer, fed by event lines (section 4) |
| `forward days/*.json --out forward.json` | Adds the observer's days up and judges them once, by the rule in `config/forward.toml` |
| `autopilot PREV.npz DAY.npz --limits my.toml --journal j.jsonl` | The full loop on one recorded day, simulated fills (section 5). B with Reward, or choose with `--setup` and `--variation` |
| `halt j.jsonl --limits my.toml --note "why"` and `reset ...` | Presses or clears the kill switch of a simulated account |
| `dashboard page.html --report report.json` | One HTML page. More files: `--experiments`, `--forward`, `--selectivity`, `--proxy`, `--proxy-prop` |

**Finish and check the import before the first `backtest`.** The first question asks itself as soon as 95% of its days are there and usable. If more or repaired days
come later, the second answer is marked "not independent".

Data dated 2025 or later is locked. Every command that shows trades or results refuses it unless `--exam` is added, and that needs the owner's OK. For sealed days
`autopilot` and `observe` also want `--final`. `import-mbo` needs `--exam` too. `validate`, `levels` and `selectivity` accept any day, because they never look at what
price did after a signal. Watching today's session with `observe` is always allowed. The seal and the log catch accidents. They cannot stop somebody who calls the
Python functions directly or who changes the split dates and changes them back.

## 3. Getting tick data

Two sessions in a row of the same contract are the minimum for one test day. The first question needs every NQ session from 2021-01-04 to 2024-03-14, trades and
quotes. Some confirmations can never get an answer ([journal, R6](JOURNAL.md#r6-which-strategies-can-get-a-verdict-at-all)). Sources and prices as of 2026-12-24 are in the
[journal](JOURNAL.md#5-data-options). Nothing has been bought.

## 4. The read-only observer

It reads one JSON object per line and prints a line for every signal attempt. Prices are whole ticks (price divided by 0.25).

```
{"c": "NQH7", "k": "q", "ts": 1798554600000000000, "rx": 1798554600012000000, "bid": 100400, "ask": 100402}
{"c": "NQH7", "k": "t", "ts": 1798554600100000000, "rx": 1798554600111000000, "px": 100402, "sz": 3, "side": 1}
```

`c` is the dated contract; a line about another one ends the program. `q` is a quote and `t` a trade. `ts` is the exchange's time and `rx` the time it arrived,
both in nanoseconds. `side` is 1 when the buyer was the aggressor, -1 for the seller, 0 if unknown.

A normal day:

1. **Day one collects.** With no profile for yesterday it says `collecting only`. After a complete session it stores that day's levels.
2. **Day two observes** with the stored levels. It never replaces a missing profile with an older one.
3. It ends by itself with the first event at or after 16:00 New York, or with Ctrl-C. A session that was stopped early is not used.
4. At the end it prints Price against Reward: kept, rejected, up, down, average and median move, missing scores, how much of the day was silent, and the feed delay.
5. Always save the report (`--out`) and the raw data (`--tape`). `forward` adds the reports up. It says TOO EARLY until 300 signals on 100 days are there, which
   takes more than a year for NQ. No average before that is a result.

**After a program update** all days of the forward test have to go through the new version, in order and into a new levels folder, collecting days included:
`observe NQH7 2026-12-29 levels2/ --replay day.npz --out new/day.json --exam --final`. The two extra words are needed because every past day from 2025 on is locked; each
run leaves a line in the log.

### The TopstepX feed

`feed/topstepx.py` receives TopstepX's live quotes and trades and writes the lines above. **It has never met the real service.** It was written from the
[official documentation](../topstep-rules-2026-12-24/automation-rules.md#what-the-topstepx-projectx-api-offers) and tested with a pretend server. It can log in,
list contracts and subscribe to quotes and trades. It cannot see an account or send an order.

It needs an active Topstep account, the API subscription ($29 a month, $14.50 with the Topstep code) and your own computer. Topstep forbids VPS, VPN and remote
servers for its API, so it never runs in a cloud session. Nothing has been bought.

Once:

1. In the repository folder type `.venv\Scripts\pip install -r requirements-feed.txt`.
2. On TopstepX open Settings, then API, and create a key. The key can trade on every account you have. Treat it like a password and never paste it into a chat.

Every day before 9:30 New York time (Windows, in the Command Prompt, in the repository folder):

1. Make sure that the computer does not go to sleep (Settings, System, Power).
2. Type this on one line, with the day's own contract and date:
   `.venv\Scripts\python -m feed.topstepx NQH7 --own-device | .venv\Scripts\python -m amtflow observe NQH7 2026-12-28 ..\amt-data\levels --out ..\amt-data\2026-12-28.json --tape ..\amt-data\2026-12-28.npz`
3. Type your TopstepX user name, then paste the key with a right click. The key stays invisible and is not saved anywhere.
4. Leave the window open until 16:00 New York time. After a minute it says how many quotes and trades have come and how late. It ends by itself. On Windows a click
   into the window can freeze what it shows until you press Esc. The recording goes on meanwhile.

Three numbers in the first day's report say whether the data is what I think it is:

| Number | Good | If not |
|---|---|---|
| `sides_against_moves` | 0.02 to 0.2 | The documentation does not say whether "Buy" means that the buyer was the aggressor. Close to 1 it means the opposite, around 0.5 it means nothing; both are refused. Exactly 0 would mean that the side is only guessed from the price move. Then ask before using any order-flow result |
| `feed_latency_ms` | Above 0 and below 1000 | A wrong clock or a late feed. If more than 1% of the trades are over 5 seconds away from their exchange time, the day is refused and its tape is not kept |
| `sides_against_quotes` | Below 0.05 | Quotes and trades are a little out of step. No signal reads a quote, so this is only a warning |

If the line breaks, or no quote and no trade comes for 15 seconds, the feed connects again. It waits at least 5 seconds first, so the observer always notices the
hole. If TopstepX sends anything that the documentation does not describe, the feed stops and shows that message. Copy the message into a new chat; it holds market
data only. If nothing arrived at all, for example after a mistyped key, nothing was written and the same command works again.

Another platform's feed may be used to watch and to log, but Topstep prohibits trading on an external feed, so it can never lead to a TopstepX order.

**Next possible dates:** collect on Monday 2026-12-28 and observe on Tuesday 2026-12-29. December 24 is a short day, the 25th is closed,
and the 28th follows a short day, so none of them can be a signal day.

## 5. The autonomous loop (execution disabled)

`autopilot` runs signal, plan, size, risk check, order, stop and target, time exit and bookkeeping without any human or language model. Orders go to a
pretend exchange that fills with the backtester's rules. Tests prove both give identical trades, also after crashes in the middle of a trade. Two differences are on
purpose, and on the two real days neither ever happened:

- After the feed was silent for more than 2 seconds, or sent no trade for more than 15, the loop refuses every signal until that edge has been quiet for two
  complete minutes, because a price or a whole attempt may be missing.
- If the feed goes silent for more than 2 seconds while a trade is open, the loop closes it and halts. A replay notices that at the next full minute.

How to use it:

1. Copy `amtflow/config/limits.example.toml` to your data folder and fill in the account's own written limits. The six zeros are refused on purpose. If the drawdown
   floor never locks, leave that line out.
2. Run it on consecutive days with the same journal file. Balance, drawdown floor, losing streak and kill switch carry over. The same day a second time is refused, and
   so is another starting balance, drawdown or lock level than on day one. The other limits may change between days.
3. Was a run cut off in the middle, for example by closing the window? Delete the journal and replay all days. The pretend exchange lives only as long as the run.
4. Add news windows with `--no-trade 13:55-14:15` (New York time on a 24-hour clock, repeat for more).
5. The daily loss limit ends by itself the next day. Every other **halt**, also the one after 4 losses in a row, stays until a person clears it with `reset` and a
   note. With `halt` you stop the account yourself between two days. While halted the loop keeps the market flat, so do not trade the same account and market by hand
   in the meantime.

### What stands between this and a real order

All of these are still closed, and each needs its own decision from you:

- [ ] A strategy that passes the final test on real tick data. None has.
- [ ] A forward test on live data that agrees with it.
- [ ] A connected adapter, written against the official ProjectX documentation and tested for lost messages and partial fills.
- [ ] A check for a late feed in the loop. It notices when data stops, not when it arrives late. The observer measures the delay, but only at the end of the day.
- [ ] Your written OK for one named account and one named risk file. This includes Practice accounts.
- [ ] `LIVE_EXECUTION_ENABLED` changed in the code, in a reviewed pull request.

Live Funded accounts cannot use the API at all (Topstep help page 10657969, read 2026-12-24), so a passing bot would have to stop there.

## 6. Where each part lives

| # | Component | Code | State |
|---|---|---|---|
| 1 | Market data ingestion | `adapters/mbo.py`, `tape.py`, `live.py`, `feed/topstepx.py` | Files work. The live feed is written but has never met the real service |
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
| 14 | Kill switch | `risk.py`, `execution/oms.py`, commands `halt` and `reset` | Done |
| 15 | Trade journal | `execution/journal.py` | Done |
| 16 | Dashboard | `dashboard.py` | Done |
| 17 | Crash recovery | `execution/oms.py`, `execution/autopilot.py` | Done and tested for a loop that runs live. A replay cannot be resumed from the command line |

## 7. Rules for whoever continues

- Never edit `config/baseline.toml`. A new idea is a new file in `config/experiments/` that changes one thing.
- 10 and 40 lots are NQ numbers. ES, MNQ and MES need their own, chosen on development days only, by the rule in [SPEC, section 11](SPEC.md#11-later-one-at-a-time-your-section-15).
- Synthetic data tests the software. It is marked `synthetic` everywhere and never counts as evidence.
- Every run that looks at profit gets a line in the [journal](JOURNAL.md), also when it fails.
