# AMT order flow: mechanical strategy specification

**Status:** frozen 2026-12-24. Nothing here is validated. No strategy in this file has ever been tested for profit on real
tick data, because the tick history is not here yet (see [JOURNAL](JOURNAL.md)).

The numbers live in `amtflow/config/baseline.toml`, the pass criteria in `evaluation.toml`. Tests pin the SHA-256 of both, so neither can
change unnoticed.

## 1. Market and data

| Item | Rule |
|---|---|
| First market | NQ. ES, MNQ and MES are separate tests with their own ticks and fees. The 10 and 40 lot numbers were made for NQ, so the nine strategies that use them do not run on another market until it has numbers of its own |
| Session | New York regular hours, 9:30 to 16:00 ET |
| Needed data | Every trade with size and aggressor side, plus every change of the best bid and ask, stamped with the time it **arrived**. Exchange times only measure the delay. Depth behind the best price is not kept |
| Contract | The same dated contract today and yesterday, for example NQH7 on both days |
| Days left out | Shortened sessions, the day after one, contract roll days |
| Data refused | A pause of more than 60 seconds. More than 1% of the session in pauses over 2 seconds. A trade more than 100 ticks away from both the quote just before and the quote just after it. A spread over 20 ticks half of the time. More than 0.1% locked or crossed quotes. Times out of order. No aggressor side at all. More than 40% of the price moves against the side of their trade, which means reversed sides (88% or more) or meaningless ones (50%). Live also: more than 1% of the trades over 5 seconds away from their exchange time, or a line about another contract |

Prices are whole ticks. Times are UTC nanoseconds. Bad data is refused, never repaired. For yesterday's profile the trades are enough; today needs the
quotes too. Made-up and real days never share a report.

**Not checked:** a small block of data delivered twice (compare the day's contracts with the exchange's number), and whether NQ signals behave the same
when they are traded on MNQ.

## 2. Levels (frozen before the open)

1. Take the complete regular session right before today. Add up traded volume at every tick.
2. **POC** = price with the most volume. A tie goes to the lower price.
3. **Value area:** start at the POC and add one price row at a time, always the neighbour with more volume. A tie goes down.
   Stop at 70% of the volume. Highest row = **VAH**, lowest = **VAL**.
4. These three numbers do not move during the day. If yesterday's profile is missing, there is no trade today.

## 3. Context, contact and new attempts

- **From inside** (setups A and B): the last two finished 1-minute candles closed strictly between VAL and VAH.
- **From outside** (setup C): the last two finished candles closed beyond the same edge.
- The latest close is at least 2 ticks from the edge.
- **Contact:** a trade prints within 1 tick of the edge, on either side. Only trades from the first contact to the end of that minute count.
- If price was already beyond the edge earlier in that minute, it jumped over the contact zone. Then there is no setup, and the attempt is used up.
- No signal by the end of the minute = the attempt is over.
- After an attempt, two full minutes without a print in the contact zone must pass before the next one at that edge.
- The first possible decision is 9:33, because two candles must close first.

## 4. The three setups

| Setup | What price does in the contact minute | Trade | Target |
|---|---|---|---|
| **A** Edge rejection | Comes within 1 tick of the edge, never trades beyond it | Short at VAH, long at VAL | POC |
| **B** Failed extension | Trades at least 1 tick beyond the edge, comes back | Short at VAH, long at VAL | POC |
| **C** Continuation | Comes back to the edge from outside. It may trade through it but closes outside again | Long at VAH, short at VAL | 2 times the planned risk |

**Price confirmation, all three:** the minute closes at least 1 tick on the right side of the edge **and** at least 3 ticks
away from the worst price since contact.

## 5. The seven confirmations (written for a short; longs mirror them)

"High" means the first time the post-contact high printed. "Top rows" are the highest three price rows.

| # | Name | On top of the price confirmation |
|---|---|---|
| 1 | Price control | Nothing. This is the yardstick |
| 2 | **Reward** | An aggressive sell prints after the high, 3 or more ticks below it |
| 3 | Absorption | 10 or more contracts of aggressive buying in the top rows, in the 2 seconds that begin at the high, then a Reward print after them |
| 4 | Trapped | Reward, and net aggressive buying in a top row that lies above the candle body |
| 5 | Exhaustion | Reward, and aggressive buying shrinks row by row into the high, each row above zero |
| 6 | Absorption + trapped | Both 3 and 4 |
| 7 | Large trade | One aggressive buy of 40 or more in the top rows at or after the high, then a Reward print after it |

Trapped and Exhaustion look at every trade from the contact to the end of the minute, as your text describes them. "One buy" means one print
in the data. Feeds often split a single order into several prints; `large_trade_joined` in section 10 tests the other reading.

Three setups times seven confirmations = 21 strategies per market. If any trade since contact has no known aggressor, only
the price control can fire. The 10 and 40 lot numbers are for NQ only and still experimental.

## 6. Orders and fills in the test

1. The minute closes. Everything about the order is decided on the quote known **at that moment**.
2. No order if that quote is older than 2 seconds, or the spread is over 4 ticks, or price is already through the stop, or the
   target is less than 1 tick away, or the order would arrive at 15:55 ET or later.
3. The order fills 100 ms later at the ask (long) or bid (short), plus 1 tick against us, however bad that quote has become.
4. **Stop:** 1 tick beyond the worst price since contact. It triggers on a trade or on the executable quote, whichever comes first. It fills
   1 tick worse than the worst of three prices: the stop, the quote and the trades of that instant.
5. **Target:** counts only when the executable quote trades 1 tick through it. Stop and target at the same instant = stop.
6. **Time exit:** after 30 minutes, or 15:55 ET, 1 tick worse than the quote 100 ms later. Stop and target count strictly before that moment.
7. Fees per round turn: $3.78 (NQ, ES), $1.22 (MNQ, MES).
8. **R** = result divided by the risk planned when the order was sent.

## 7. Limits

One contract per test trade. At most 2 filled entries a day, stop after 2 losses, one position or order at a time, no averaging
down, no martingale. The risk engine (`amtflow/risk.py`) adds: loss per trade, loss per day, trailing drawdown with lock level,
contract cap, losing streak, trading hours, news windows, one position across NQ, ES and their micros, and a kill switch.

- **Size:** the smallest remaining budget divided by the stressed loss per contract, rounded down. Zero means no trade. The stressed loss is
  (stop + 1 tick of slippage + 4 ticks for a gap) x tick value + fees. The order manager works it out again from the last quote and refuses what does not fit.
- **Halts:** a losing streak across days (4 in the example file) and the drawdown floor stop everything until a person resets it. The daily
  loss limit ends with the day.
- No account number, balance or drawdown allowance is built in.

## 8. How a result is judged (fixed before any tick test)

**The first question.** Does the priority strategy, setup B with the Price rule on NQ, make money after costs? It is asked **once**, on the development
and validation days together. The baseline was never tuned on any day, so these days are a fair test for it, and a single question needs no correction
for 21 tries. It needs 300 trades on 150 days. It also waits until 95% of the days it can trade are there and usable; otherwise every new batch of days would be
another try.

**All 21 strategies** are judged on the sealed final days, with at least 100 trades on 60 days there and 300 trades in development.

- **PASS** needs all of: average of +0.10R or more after costs, a 95% day-by-day bootstrap range above zero, still positive with 2 extra ticks of cost,
  and the best 3 days carrying at most half the profit. On the final days it must also survive the Holm correction for 21 tries.
- **FAIL** means the average result per trade, in R, is zero or below, or the whole range lies below +0.10R. Everything else is **inconclusive**, also a
  sample that is too small.
- **The split is made of dates, not shares.** Development runs from 2021-01-04 to 2023-05-25, validation to 2024-03-14, everything later is final. That is
  603, 201 and 201 sessions up to the end of 2024 (60/20/20). Adding data can never move a sealed day into an open part. Older tapes only serve as
  "yesterday" and never count.
- **Sealed and logged.** No report shows the final days without `--final`. Both kinds of look add a line to `looks.jsonl`, and a second look at the same
  days with other rules, criteria, code or data is marked "not independent".
- The bootstrap is studentized (it also resamples how uncertain each average is). The simpler version passed strategies with many small wins and
  rare big losses far too often ([journal, section 3](JOURNAL.md#3-changes-to-the-baseline-before-any-profit-test-on-ticks)).
- **Reward against Price:** the trades Reward removes are judged on their own result, then against the ones it keeps. At least 50 of each. A signal with a
  trade of unknown side belongs to neither group, because Reward could not judge it. The other filters are compared in the same way, as description only.
- **Walk-forward:** take the strategy with the best average R of 120 days (at least 20 trades), trade it on the next 40, move on. Information only.
- Ranking uses the low end of the 95% range, never win rate or total profit.

**How good is this test?** It protects you from luck, and the price is that it misses real edges when there are few trades. This is how often a strategy with a
*real* edge would pass, simulated with the same code for a win rate of 45% (in brackets: 30%, with bigger winners). Each cell is 80 to 600 made-up samples
judged with 2,000 bootstrap draws, so read it as a rough guide:

| Real edge per trade, after costs | First question, 470 trades | Final days of 2021 to 2024, 117 trades | 440 final trades | 1,100 final trades |
|---|---|---|---|---|
| none | 2% (3%) | 0% (0%) | 0% (0%) | 0% (0%) |
| +0.1R | 32% (20%) | 1% (1%) | 7% (3%) | 22% (16%) |
| +0.2R | **82% (61%)** | 7% (4%) | 49% (13%) | 96% (65%) |
| +0.3R | 99% (85%) | 13% (7%) | 84% (54%) | 100% (92%) |
| +0.5R | 100% (100%) | 50% (19%) | 100% (93%) | 100% (100%) |

So with data up to 2024 the first question can find an edge of about +0.2R. For the other 20 strategies "inconclusive" is the likely answer even for a good one, and
it would prove nothing either way. In setup B four confirmations (exhaustion, absorption, absorption + trapped, large trade) are
expected to stay below the 300 development trades for good ([journal, R6](JOURNAL.md#r6-which-strategies-can-get-a-verdict-at-all)). Every backtest report shows the smallest edge its sample could prove. A PASS on the first question is a reason to go on,
not to trade: the sealed days and the forward test still have to agree.

**Forward test:** for each signal, the midpoint move in our direction from the first valid quote 100 ms after the decision to the first valid quote
60 seconds later. Valid means a spread of 1 to 4 ticks. A quote that does not come within 2 seconds counts as missing. Signals shortly after a silence of
the feed are counted but not scored, because the loop would not trade them either. A day with refused data is not used.

It is judged **once**, by the rule in `forward.toml`, which was written on 2026-12-24, before the first live day: setup B on NQ, all signals up to the first day
on which there are 300 of them on at least 100 days. That proves an average move of about 5 ticks; a round turn costs about 4. These moves are not
trading profit. All days must have gone through the same version of the program.

## 9. Choices I made where the text left room

| Question | Choice |
|---|---|
| Your priority was B with **Reward**. Why does the first question use the Price rule? | On real tape Reward kept practically every moment that Price kept (all 2,030 random test moments on NQ). Both would be the same trades, and Price is the yardstick for every other filter |
| Which clock? | Arrival time, because that is what a trader can know |
| A minute without a trade | Has no close, so it breaks the two-close context |
| Beyond the edge **before** the first contact print of that minute | No setup in A, B or C: price jumped the zone and came back from the wrong side |
| A touch that never met the context | Is not an "attempt" and starts no two-minute wait |
| Price confirms opposite trades at both edges in one minute | Both are skipped as ambiguous, for every confirmation. `intrabar` decides before the minute is over, so there this rule cannot work |
| Condition and Reward order | Absorption and Large trade count only if a Reward print comes after them, as your text says |
| The 21 strategies | Each runs as its own account with its own daily limits |
| 2R in setup C | Measured from the planned entry, so stop and target are both fixed when the order leaves |

## 10. The 24 single changes (each file in `config/experiments/` changes one thing)

| Your request | Files |
|---|---|
| 68% value area, composite, overnight, developing profile | `value_area_68`, `composite_5`, `overnight`, `developing_60` |
| Faster execution inside the minute | `intrabar`: decides at the first print where the whole rule holds |
| Fixed and volatility stops | `stop_fixed_40`, `stop_volatility` (mean 1-minute range of the last 14 minutes) |
| Breakeven, partial profit | `breakeven_1r`, `partial_1r` (half off at 1R; needs 2 contracts) |
| Full rotation, node target | `full_rotation` (other edge), `node_target` (nearest prior high-volume node at least 1R away) |
| Candle POC re-entry | `candle_poc_entry`: limit order at the candle's POC for up to 5 minutes, needs a 1-tick trade-through |
| Delta trailing stop | `delta_trail`: after a minute whose delta favours the trade, stop 1 tick beyond that minute's worst price. Simpler than video 8, where the trail follows a delta profile by hand |
| Time exits | `time_exit_15`, `time_exit_60` |
| What is one large trade? | `large_trade_joined`: prints of the same instant and side count as one order in the 40-lot test. Only the part inside the top three rows counts |
| My sensitivity checks | `response_12` (12 ticks instead of 3), `contact_2` (contact within 2 ticks instead of 1), `absorption_5` and `absorption_20` (instead of 10), `large_trade_20` and `large_trade_80` (instead of 40), `latency_500` (500 ms instead of 100), `stop_trigger_trade` (stop on trades only) |

Not varied: the two quiet minutes, the 2-tick distance of the last close, the 2-second window, the three rows. Extra costs are covered by the cost test in section 8.

**Two research candidates** are measured next to the 21 and never judged. Both were written down before any result was read (for a short; longs mirror them):

- `reward_delta`, another reading of Reward: after the high, aggressive selling is larger than aggressive buying.
- `time_exhaustion`: Reward, and aggressive buying shrinks over the three 2-second windows that end at the high, each above zero.

To judge one of them, its question, its days, the number of trades it needs and what counts as a pass must be written into the criteria first, before its result is read.

## 11. Later, one at a time (your section 15)

Only after the baseline has a tick-data result. Every report already splits the trades by hour, weekday, month and these tags. They describe, they decide nothing:

| Tag | Meaning. "The 20 before" are the last 20 sessions in the data, and with fewer than 10 the tag is "unknown" |
|---|---|
| Opening price | The first trade of the day lies above, inside or below yesterday's value area |
| Profile shape | Where yesterday's POC lies in yesterday's range: top third = P, bottom third = b, middle = D |
| Value area moved | Both edges higher than the session before = up, both lower = down, else balance |
| Volatility | Yesterday's range above the median of the 20 before = high, else low |
| Bull or bear | The sum of up to 50 session moves is above zero or not (at least 20 needed) |
| Liquidity | Yesterday's contracts below 0.67 or above 1.5 times the median of the 20 before = abnormal |
| News | A CPI, Fed or jobs report that day, from the official calendars of 2021 to 2024 |

Composite, overnight and developing profiles are single changes in section 10. High-volume nodes only serve as a target there; a node is the
highest point of the smoothed profile within 8 rows on each side. The stacked-imbalance and running-delta calculations exist and are tested but feed no rule.

**Not built:** high-volume node acceptance, low-volume node rejection, overnight high and low, previous day's high and low on tick data (only the bar stand-in
used them), volume shelves, weekly profile, naked POC, opening range, initial balance, VWAP bands, liquidity sweeps, trade clusters, delta divergence,
multi-timeframe alignment. Also not built: own 10 and 40 lot numbers for ES and the micros. The rule for them is fixed now: on development days, take the lot
size at which the same share of price-confirmed moments passes as on NQ, without reading any profit.

## 12. Where the rules come from: the nine videos

On 2026-12-24 the full automatic captions of videos 4, 5 and 8 were read, minute by minute. Videos 1, 3, 7 and 9 were read through earlier notes. For
videos 2 and 6 YouTube refused the request twice (a bot check I did not try to get around), so they rest on Carter's summary alone. Only small preview
pictures of the charts could be seen, and nobody checked the captions against the sound.

| Video | Explicit instruction | Concept | Personal preference | Trade shown, and whose | Hindsight or unproven claim | Rule built from it |
|---|---|---|---|---|---|---|
| 1 | Wait for 3-4 ticks after absorption | AMT is a framework; levels | 40-45 lot bubbles | Example, drawn at VAH | 70%, 68%, 23% without data | Value area, 3-tick response, 40 lots |
| 2* | Fresh confirmation after a failed try | Bias can flip | | POC retracement entry (whose is not known) | | Two quiet minutes; candle POC entry |
| 3 | 3-tick move before entry | Absorption or exhaustion | 5 and 2 point stops | His own long, out at breakeven | 19R example; "every single time" | Absorption, Exhaustion |
| 4 | Broken value area low becomes resistance | Aggressive buyers there "did not get rewarded" | One-day fixed profile | His own short on the retest from below, told afterwards. No entry, stop or profit is given | One trade, chosen afterwards | Setup C |
| 5 | No trade in the first minute. Levels from finished sessions only, never today's | Buyers at the high shrink "25, 18, 3" and "did not get rewarded" | VWAP band as an extra reason | **None.** Price hit the value area high seconds after the open and he kept his rule | 16R to 80R on a trade nobody took; "70% of the time"; "every single day" | First decision 9:33; prior-session profile; Exhaustion |
| 6* | | | Account-specific targets | One quick opening short (whose is not known) | Other "possible" trades | None |
| 7 | Prior sessions' levels; POC first, then the far edge | D, P and b shapes, ledges | | Examples: failed auctions above VAH (whose is not known) | "Happens every day" | Setup B, POC target, full rotation |
| 8 | Stop behind a protected candle, or a fixed 5 or 10 points. Two trades, stop after two losses | Three confirmations: trapped, absorption, exhaustion, only once the level is hit | No longer uses CVD; no Mondays or Fridays without big news; trails by hand with a delta profile | None, only examples on the chart | "70% or 68%" reach the other side; a loss is made back "times four"; no slippage | Trapped, Absorption, Exhaustion, structural stop, 2-loss limit |
| 9 | Rewarded, or trapped? | Delta footprint | 1-minute bars | Examples: trades back into trapped zones | No results shown | Reward, Trapped, candle POC entry |

\* From Carter's summary only. No claimed win rate or probability from any video is used anywhere in the code.
