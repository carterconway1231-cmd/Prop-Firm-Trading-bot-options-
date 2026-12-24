# Testing and development journal

Newest entries go at the top of each list. Failed tests stay in. Every result here can be repeated with the command or file named next to it.

## Where things stand (2026-12-24)

- **No edge has been shown.** The volume-profile strategy has never been tested for profit: that needs tick history, which is not here.
- **The priority question has a first answer.** On two real days, Reward kept every single signal that Price confirmed. As written it does nothing.
- **The nearest test possible with free data failed.** Ten years of the failed-extension *shape* on one-minute bars: no better than random
  levels, and a clear loss after costs.
- **The software was attacked on purpose.** Independent reviewers found more than 30 real faults. All are fixed, each with a test (section 4).
- **Nothing is connected or running.** No live feed, no broker, no background job.

## 1. What was available on 2026-12-24

| Needed | Result |
|---|---|
| Date and session | Thursday, short session. Last full session: Wed 2026-12-23. Front contract NQH7. Next day the baseline may trade: Tue 2026-12-29 |
| Live NQ trades and quotes | **None.** TopstepX needs a subscription and must run on your own device |
| Tick history | Two free full days: NQU6 on 2026-08-24 and ESZ6 on 2026-11-09 (market by order, ticksstart on Hugging Face) |
| One-minute bars | NQ 2015 to 2024 (mdelcristo on Hugging Face, MIT licence) |
| Topstep rules | All six help pages opened. The lines that matter for a bot are quoted in `docs/topstep-rules-2026-12-24/`; the others are unchanged since 12-18 |
| ProjectX documentation | Blocked from here. No feed bridge was written |
| The nine videos | Full automatic captions of videos 4, 5 and 8. Earlier notes for 1, 3, 7 and 9. YouTube refused 2 and 6 twice (bot check, not bypassed) |

The two tick days are from 2026, a locked exam year. They were used to check the software and to count signals, **never** to look at profit.

## 2. Results

### R1. Real tapes load and reconcile

NQU6 2026-08-24: 266,862 trades, 381,981 contracts, POC 29,185.00, VAH 29,206.25, VAL 29,054.50. ESZ6 2026-11-09: 437,768 trades,
1,444,967 contracts, POC 7,569.50, VAH 7,600.00, VAL 7,541.75. Longest pause between trades: 4.9 and 8.3 seconds. Every trade has a known aggressor. Neither
day can be traded in the baseline, because the session before it is not in the files.

The order book is rebuilt from single orders, so it was checked: the first print of an aggressive order sits at the rebuilt best price 97.9% (NQ) and 98.6%
(ES) of the time, no quote is locked or crossed, and the longest silence of the whole feed is 0.71 and 0.98 seconds.

### R2. Reward against Price: identical

Measured on 2,340 minute-long windows per market, without looking at what price did next (`selectivity-2026-12-24.json`).

| Confirmation | NQ keeps | ES keeps |
|---|---|---|
| Price control | 2,030 (all) | 1,318 (all) |
| **Reward** | **2,030 (100%)** | **1,318 (100%)** |
| Trapped | 73% | 71% |
| Exhaustion | 17% | 56% |
| Absorption (10 lots) | 10% | 93% |
| Absorption + trapped | 8% | 67% |
| Large trade (40 lots) | 1 of 2,030 | 7% |
| *Large trade, prints of one order joined* | 4 of 2,030 | 11% |
| *Net selling after the high (stricter Reward)* | 77% | 81% |
| *Time-based exhaustion* | 3% | 3% |

**Why:** the price rule already demands a close 3 ticks off the high. Price cannot get there without someone selling 3 ticks off the high, which is
all that Reward asks for. It stays at 99.8 to 100% even with a 30-tick response. One day per market, so the exact percentages will move.

**Consequence:** these sessions give no evidence that tells the two apart, and more data of the same kind will not either. The version that can differ
is "net selling after the high". It was written down as a candidate before any result was read.

**Large trades:** the NQ feed prints one order as several trades. That whole day had 35 single prints of 40 or more, but 143 orders of that size. Joining them
hardly helps, because most of those orders sweep many prices and only a part lands in the top three rows. A separate count by a reviewer gives the same 4 and 11%.

### R3. Bar stand-in: no edge (one look, pre-registered)

Prior-day high and low in place of VAH and VAL, because bars cannot give a volume profile. Rules fixed first in
`prereg-2026-12-24-bar-proxy.md`; 2,081 days; result in `result-2026-12-24-bar-proxy.json`.

| Failed extension (B) | Signals | Move against random levels, about 60 s | Trades | Win rate | Average after costs |
|---|---|---|---|---|---|
| 2015 to 2020 | 962 | -0.57 ticks [-1.77, +0.61] | 773 | 27% | **-0.40R** [-0.50, -0.30] |
| 2021 to 2022 | 500 | +0.40 [-3.24, +4.02] | 356 | 28% | **-0.26R** [-0.39, -0.12] |
| 2023 to 2024 | 513 | +1.62 [-1.31, +4.52] | 339 | 30% | **-0.21R** [-0.37, -0.05] |

Edge rejection (A) +1.90 ticks and continuation (C) -1.67 ticks in the last period, both well inside chance (p 0.28 and 0.29).
This is **not** a verdict on the volume-profile version. It does say the candle shape alone carries nothing.

*Data window:* the house rule says 2021 to 2024. This test also used 2015 to 2020, as its first 60%. The last two rows are exactly the allowed years, and they
say the same thing. Nothing from 2025 or later was downloaded. **These years are now used up for this pattern:** another test of a failed extension at yesterday's high or
low on 2021 to 2024 would no longer be a blind one.

### R4. What costs do to a tight stop (follow-up on R3)

The middle stop was 16 ticks, $80 on one NQ. Costs ate 0.25R of a typical trade (0.29R on average). Before costs the average was -0.03R
[-0.09, +0.04]: a coin flip. So a strategy with this kind of stop needs roughly **+0.4R before costs** just to reach the +0.1R bar.
(`examples/amtflow_proxy_followup_2026-12-24.py`)

### R5. The stand-in through the Topstep 50K simulator

Trades of 2023 to 2024, one NQ, 20,000 paths: first-attempt pass 11%, bust 89%, breach before the second payout 93%, expected value -$663.
**Fails** the gate (pass above 70%, breach below 30%). (`topstep-proxy-2026-12-24.json`)

### R6. How much history an answer needs

Frequency of R3 combined with the pass rates of R2. Rough: one tick day, and value-area edges may be touched more often than daily highs and lows.

| Confirmation (setup B, NQ) | Trades a year | Years for the minimum of 100 final trades | Final trades from 2021 to 2024 |
|---|---|---|---|
| Price, Reward | 147 | 3.4 | 117 |
| Net selling after the high | 123 | 4.1 | 98 |
| Trapped | 117 | 4.3 | 94 |
| Exhaustion | 34 | 15 | 27 |
| Absorption | 20 | 25 | 16 |
| Absorption + trapped | 16 | 30 | 13 |
| Large trade | 0.1 | never | 0 |

**The minimum is not an answer.** It only allows a verdict. With 117 final trades a strategy with a *real* +0.3R edge would still fail to prove it in 6 to 9
of 10 cases (it depends on how wins and losses are spread), because that test is built for 21 tries. So the priority strategy gets one question of its own on
the development and validation days, where nothing was tuned: about 470 trades, which finds a real +0.2R edge in 6 to 8 of 10 cases. The table is in
[SPEC section 8](SPEC.md#8-how-a-result-is-judged-fixed-before-any-tick-test).

### R7. Software checks

- **A random walk pays nobody.** Baseline and 16 single changes on six separate sets of 90 made-up days: every one lost between 2.7 and 3.8 ticks a trade
  before fees. The spread and slippage in the simulation cost exactly 3 ticks, and every setting is within chance of that. (Composite and overnight need other
  tapes.) My first version of this check looked like several runs but was one: neighbouring seeds shared nearly all their days. Now they share none.
- **Two fill simulators agree** on all 240 test orders on the two real tapes (120 each, results not printed), and on made-up tapes for every kind of stop, target and entry.
- **The autonomous loop gives the backtest's trades**, on made-up days, on rough ones with jumps and late quotes, when it is killed and restarted up to ten times a
  day, and in 8 of 8 runs on the real tapes (made-up levels, results not printed).
- **Independent reviewers** (other AI agents, with their own code) tried to break it. After the fixes in section 4:
  - Signals rewritten from the specification alone: 13,614 chances over 400 deliberately nasty sessions, no difference.
  - Looking ahead: the future after a random moment was swapped for another one. 2,412 decisions and 3,347 finished trades, none changed.
  - Crashes at 130 different points and thousands of random days with lost messages, late reports and restarts: no order sent twice, no wrong result, nothing left
    open. One limit remains: if the exchange loses the stop order *and* stops answering, a trade can be without a stop for more than 3 seconds. No program can repair that.
  - Luck: a false PASS for 21 strategies without an edge came up in 0 to 6% of the runs, depending on the shape of the results (5% is the design), and in 2% for the
    first question. The Topstep gate passed 0 of 420 such strategies.
- **Nearly 400 planted bugs,** about 150 by me and 244 by a reviewer. Close to 40 of them slipped through the tests at first. Each got a test, was planted again, and
  is now caught. Two more stay unnoticed because they change no result.

### R8. The last completed session (context only)

Wed 2026-12-23, SPY and QQQ price bars from a read-only brokerage feed. These bars contain no order flow and no full volume, so there is no profile and no signal.

| | Open | High | Low | Last | Day |
|---|---|---|---|---|---|
| QQQ | 668.00 | 677.74 | 666.40 | 677.23 | +1.20% |
| SPY | 728.48 | 734.81 | 726.95 | 734.46 | +0.79% |

Both opened inside the prior day's range, were above its high from late morning on, and closed at 96% of the day's range. In auction words: acceptance
above the prior day, not a failed extension.

## 3. Changes to the baseline before any profit test on ticks

| Change | Why |
|---|---|
| Stop triggers on a trade **or** on the executable quote | Trades alone let price sit beyond the stop without an exit |
| Everything about an order is decided on the quote at the decision; the fill comes 100 ms later at any price | The first version also cancelled orders on what happened *during* those 100 ms. That is hindsight: on the real NQ day it would have dropped 5% of test orders, mostly just before a loss |
| A stop fills at the worst of the stop, the quote and the trades of that instant | When the quote arrived after the trade, the fill was better than possible |
| Beyond the edge before the first contact = no setup, in A, B and C alike | The rule was in the specification but was only applied some of the time |
| Development, validation and final days are split by fixed dates | A split by share moves when data is added, so days already seen could count as sealed |
| The bootstrap is studentized | See the table below |
| A strategy with too few trades counts as p = 1 in the correction for 21 tries | One lucky small sample could loosen the bar for the others |
| The nine strategies with 10 and 40 lots do not run on ES, MNQ or MES | Those numbers were made for NQ |
| The priority strategy gets one question of its own, asked once, on days nobody tuned it on | The strict test on the final days alone would miss most real edges |

All of this was decided on how markets and statistics work, before any profit number on ticks existed.

**Why studentized.** 100 days, a true average of exactly zero. How often does each version still report an edge at the 5% level? (5% is right.)

| Shape of the results | Simple bootstrap | Studentized |
|---|---|---|
| 80% wins of 0.275R, losses of 1.1R | 7.4% | 4.4% |
| 95% wins of 0.1R, losses of 1.9R | 14.2% | 4.0% |
| Wins of 1.9R, losses of 1.1R | 4.6% | 4.7% |
| Bell curve | 4.8% | 4.6% |
| Rare wins of 11R | 2.8% | 4.4% |

## 4. Faults found and fixed

Found by my own checks, by two rounds of independent review and by planting bugs. Every line has a test now.

**Orders and money**
- A result the exchange had not confirmed yet could reach the journal and make it unreadable for good.
- An order still pending at 15:55 could turn into a position that nobody closed. An order still on its way could be written off as never filled.
- A fill was not counted when a halt came first, so a loss was missing from the daily limit.
- Your own kill switch ended overnight if the daily loss limit had been hit before it. Starting the same day twice gave fresh limits.
- A restart with an open trade closed it for no reason. A full disk stopped the emergency exit. A crash during a journal repair could wipe the journal.
- The order manager believed whatever loss the caller named. It now works it out itself from stop, slippage, gap allowance and fees.
- A drawdown lock left at 0 switched the drawdown floor off. Now the limits file is refused.

**Prices and signals**
- Quotes looked stale when the price simply had not changed. The importer now confirms a standing quote at least every 250 ms.
- A stop set off by a trade could fill at the older, better quote. A moved stop was not checked against the quote at the moment it arrived.
- The loop traded a signal from a minute in which the feed had been silent. After the first fix it still missed three cases: only the trades going silent while
  quotes kept coming, a hole in the minutes *before* the signal, and a whole attempt hidden in the hole. Now every signal after a silence is refused until that edge
  has been quiet for two complete minutes.
- After a restart an ordinary pause between two trades looked like a silent feed, so good signals were refused. The restart now also reads when quotes arrived.
- The loop and the backtest disagreed about a print exactly on the time limit, and about when an intrabar trade ends.

**Locks and seals**
- The sealed final days could be opened by calling the code directly, by using only part of the tapes, or by adding one made-up tape. All three are closed, and there is one log
  for every folder.
- The observer and the bar test could show locked years. Both now check the dates inside the data, not the file name.
- An overnight tape, the wrong contract or a renamed level file was accepted as "yesterday". Now it is refused.
- News windows typed backwards were accepted and did nothing.
- The first question could be asked again with every new batch of days, for another market, or after editing the baseline. Now it waits for complete data,
  belongs to one market and one frozen file, and every asking is logged. The log also recognises the same dates with repaired or swapped data, and pass
  criteria that were changed in memory.
- A broken import could use up that one question without showing anything. Now only days with usable data count as covered.

**Statistics and reports**
- The simple bootstrap passed strategies with many small wins and rare big losses too often (table above).
- The sentence about Reward against Price could say the opposite of its own numbers, and one kept trade was enough for a claim. Now 50 are needed on each side.
- Trades that Reward confirmed a moment later were counted as rejected by it.
- Strategies without a trade vanished from the report, and the reasons for skipped signals were not shown.
- The observer mixed the three setups in one comparison and gave a verdict on incomplete sessions.
- Drawdown was measured on day totals only, which hides a loss that was won back the same day.
- This journal claimed that split prints were joined before the 40-lot test. They were not. Joining is now a separate experiment.

## 5. Data options

Found on 2026-12-24. **Nothing was bought, and I advise against buying now:** the closest free test was a coin flip before costs.

| Source | What | Cost | Fits |
|---|---|---|---|
| Log live trades and quotes on your own PC | NQ from now on, about 150 failed extensions a year | No extra cost with a feed you already have | Forward test. Slow, but nobody has seen those days |
| Databento | NQ trades and quotes from CME, many years | By size; the exact price shows before you buy | Best for the backtest |
| ticksstart | NQ market-by-order files, 2022 to 2026 | One week free by email; $299 for 52 weeks; $1,199 for all | Works with the importer today |
| TopstepX API | Live trades and quotes | $14.50 a month with the Topstep code, plus an active account | Forward test, and the only data its orders may be based on |

## 6. Sources

- Topstep: [API access](https://help.topstep.com/en/articles/11187768-topstepx-api-access),
  [Live Funded parameters](https://help.topstep.com/en/articles/10657969-live-funded-account-parameters),
  [what and when to trade](https://help.topstep.com/en/articles/8284206-when-and-what-products-can-i-trade),
  [prohibited conduct](https://help.topstep.com/en/articles/10296582-prohibited-conduct)
- Data: [NQ market by order](https://huggingface.co/datasets/ticksstart/cme-nq-futures-order-book-mbo-1-day),
  [NQ one-minute bars](https://huggingface.co/datasets/mdelcristo/NQ-F_1min_OHLCV_Parquet),
  [Databento CME](https://databento.com/docs/venues-and-datasets/glbx-mdp3), [Databento prices](https://databento.com/pricing-preview)
- Holidays: [CME calendar](https://www.cmegroup.com/tools-information/holiday-calendar/) (blocked from here; the short session on 12-24 was confirmed with
  [a third-party calendar](https://www.financecalendar.com/event/cme-futures-christmas-eve-2026-early-close/))
