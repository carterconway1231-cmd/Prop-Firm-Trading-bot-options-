# Testing and development journal

Newest entries go at the top of each list. Failed tests stay in. The command or file behind a result is named next to it. The checks in R7, the table in R8 and the
table "Why studentized" came from one-off scripts that are not in the repository; the tests repeat smaller versions of most of them.

## Where things stand (2026-12-24)

- **No edge has been shown.** The volume-profile strategy has never been tested for profit: that needs tick history, which is not here.
- **Reward against Price has a first answer.** On two real days Reward kept practically every random moment that Price confirmed. As written it does almost nothing.
  Real signals at a value-area edge have not been compared yet.
- **The nearest test possible with free data failed.** Ten years of the failed-extension *shape* on one-minute bars: no sign that it beats random
  levels, and a clear loss after costs.
- **The software was attacked on purpose.** My own checks and independent reviewers found more than 60 real faults. All are fixed, and every fault in the code has a test (section 4).
- **Nothing is connected or running.** No live feed, no broker, no background job.

## 1. What was available on 2026-12-24

| Needed | Result |
|---|---|
| Date and session | Thursday, short session. Last full session: Wed 2026-12-23. Front contract NQH7. Next day the baseline may trade: Tue 2026-12-29 |
| Live NQ trades and quotes | **None.** TopstepX needs a subscription and must run on your own device |
| Tick history | Two free full days: NQU6 on 2026-08-24 and ESZ6 on 2026-11-09 (market by order, ticksstart on Hugging Face) |
| One-minute bars | NQ 2015 to 2024 (mdelcristo on Hugging Face, MIT licence) |
| Topstep rules | All six help pages opened. The lines that matter for a bot are quoted in `docs/topstep-rules-2026-12-24/`. The Combine and Express Funded pages are unchanged since 12-18; the other four had not been saved before |
| TopstepX (ProjectX) documentation | [Read](../topstep-rules-2026-12-24/automation-rules.md#what-the-topstepx-projectx-api-offers). It offers live quotes and trades, but only bars as history. A read-only feed is written and was tested with a pretend server. It has never met the real service |
| The nine videos | Full automatic captions of videos 4, 5 and 8. Earlier notes for 1, 3, 7 and 9. YouTube refused 2 and 6 twice (bot check, not bypassed) |

The two tick days are from 2026, a locked exam year. They were used to check the software and to count signals, **never** to look at profit.

## 2. Results

### R1. Real tapes load and reconcile (`validate`, `levels`)

NQU6 2026-08-24: 266,862 trades, 381,981 contracts, POC 29,185.00, VAH 29,206.25, VAL 29,054.50. ESZ6 2026-11-09: 437,768 trades,
1,444,967 contracts, POC 7,569.50, VAH 7,600.00, VAL 7,541.75. Longest pause between trades: 4.9 and 8.3 seconds. Every trade has a known aggressor. Neither
day can be traded in the baseline, because the session before it is not in the files.

The order book is rebuilt from single orders, so it was checked: the first print of an aggressive order sits at the rebuilt best price 97.9% (NQ) and 98.6%
(ES) of the time, no quote is locked or crossed, and the longest silence of the whole feed is 0.71 and 0.98 seconds.

### R2. Reward against Price: practically identical (`selectivity`)

Measured from three random moments in every minute to the end of that minute, looked at as a short and as a long: 2,340 checks per market. These are **not** signals
at the value area, and what price did next was never read (`selectivity-2026-12-24.json`).

| Confirmation | NQ keeps | ES keeps |
|---|---|---|
| Price control | 2,030 (all that passed the price rule) | 1,318 |
| **Reward** | **2,030 (100%)** | **1,318 (100%)** |
| Trapped | 73% | 71% |
| Exhaustion | 17% | 56% |
| Absorption (10 lots) | 10% | 93% |
| Absorption + trapped | 8% | 67% |
| Large trade (40 lots) | 1 of 2,030 | 7% |
| *Large trade, prints of one order joined* | 4 of 2,030 | 11% |
| *Net selling after the high (another reading of Reward)* | 77% | 81% |
| *Time-based exhaustion* | 3% | 3% |

**Why:** the price rule already demands a close 3 ticks off the high. Price almost never gets there without someone selling 3 ticks off the high, which is
all that Reward asks for. With other random draws it kept 2,044 of 2,045 on NQ. It stays above 99% even with a 30-tick response. One day per market, so the
exact percentages will move.

**Consequence:** these sessions give no evidence that tells the two apart, and more data of the same kind will not either. The version that can differ
is "net selling after the high". It was written down as a candidate before any result was read.

**Large trades:** the NQ feed prints one order as several trades. That whole day had 35 single prints of 40 or more, but 143 orders of that size. Joining them
hardly helps, because most of those orders sweep many prices and only a part lands in the top three rows. A separate count by a reviewer gives the same 4 and 11%.

### R3. Bar stand-in: no edge (one look, pre-registered)

Prior-day high and low in place of VAH and VAL, because bars cannot give a volume profile. Rules fixed first in
`prereg-2026-12-24-bar-proxy.md`; 2,081 days; result in `result-2026-12-24-bar-proxy.json`, made with
`python -m amtflow.bar_proxy FOLDER_WITH_BARS result.json proxy_final.csv`.

| Failed extension (B) | Signals | Move against random levels, about 60 s | Trades | Win rate | Average after costs |
|---|---|---|---|---|---|
| 2015 to 2020 | 962 | -0.57 ticks [-1.77, +0.61] | 773 | 27% | **-0.40R** [-0.50, -0.30] |
| 2021 to 2022 | 500 | +0.40 [-3.24, +4.02] | 356 | 28% | **-0.26R** [-0.39, -0.12] |
| 2023 to 2024 | 513 | +1.62 [-1.31, +4.52] | 339 | 30% | **-0.21R** [-0.37, -0.05] |

Edge rejection (A) +1.90 ticks and continuation (C) -1.67 ticks in the last period, both well inside chance (p 0.28 and 0.29).
This is **not** a verdict on the volume-profile version. It found no evidence that the candle shape alone helps. A small effect, up to about 4.5 ticks, is still
possible, and that is about what a trade costs.

*Data window:* the house rule says 2021 to 2024. This test also used 2015 to 2020, as its first 60%. The last two rows are the allowed years, from 2021-01-06 on, and
they say the same thing. No bars from 2025 or later were downloaded. **These years are now used up for this pattern:** another test of a failed extension at yesterday's
high or low on 2021 to 2024 would no longer be a blind one.

### R4. What costs do to a tight stop (follow-up on R3)

The middle stop was 16 ticks, $80 on one NQ. Costs ate 0.25R of a typical trade (0.29R on average). Before costs the average was -0.03R
[-0.09, +0.04]: a coin flip. So a strategy with this kind of stop needs roughly **+0.4R before costs** just to reach the +0.1R bar.
(`examples/amtflow_proxy_followup_2026-12-24.py`)

### R5. The stand-in through the Topstep 50K simulator

Trades of 2023 to 2024, one NQ, 20,000 paths: first-attempt pass 11%, bust 89%, breach before the second payout 93%, expected value -$663.
**Fails** the gate (pass above 70%, breach below 30%). (`topstep-proxy-2026-12-24.json`, from the `proxy_final.csv` that the command in R3 writes)

A warning from the simulator: the luckiest of 21 strategies *without any edge* shows a first-attempt pass rate of 73% in the middle case and up to 91%. A high pass rate
alone proves nothing. The full gate passed 0 of 420 such strategies.

### R6. Which strategies can get a verdict at all

A verdict needs 300 trades on the development days and 100 on the final days. The frequency of R3 combined with the pass rates of R2 gives this for all data from 2021
to 2024 (`followup-2026-12-24-bar-proxy.json`). Rough: one tick day for the pass rates, a ten-year average for the frequency (2021 to 2024 had about 18% more), and
value-area edges may be touched more often than daily highs and lows.

| Confirmation (setup B, NQ) | Trades a year | Development trades (300 needed) | Final trades (100 needed) | Verdict possible? |
|---|---|---|---|---|
| Price, Reward | 172 | 416 | 135 | Yes |
| Trapped | 138 | 333 | 108 | Just about |
| Exhaustion | 39 | 95 | 31 | **No** |
| Absorption | 23 | 57 | 18 | **No** |
| Absorption + trapped | 19 | 47 | 15 | **No** |
| Large trade | 0.1 | 0 | 0 | **No** |
| *Net selling after the high* | 144 | 348 | 113 | Candidate, not judged |

**More data after 2024 does not change the four "No" rows.** The development days end on 2023-05-25, so those strategies never reach 300 trades there. To judge them, their
own question with their own days has to be fixed before anyone looks at a result, for example with tick data from before 2021.

**The minimum is not an answer.** It only allows a verdict. With 117 final trades a strategy with a *real* +0.3R edge would still fail to prove it in about 9 of 10
cases, because that test is built for 21 tries. So the priority strategy gets one question of its own on the development and validation days, where nothing was tuned:
about 470 to 550 trades, which finds a real +0.2R edge in 6 to 8 of 10 cases. The table is in [SPEC section 8](SPEC.md#8-how-a-result-is-judged-fixed-before-any-tick-test).

### R7. Software checks

- **A random walk pays nobody.** Baseline and 16 single changes on six separate sets of 90 made-up days: averaged over the six sets, every one lost between 2.7 and 3.8
  ticks a trade before fees. The spread and slippage in the simulation cost exactly 3 ticks, and every setting is within chance of that. (Composite and overnight need
  other tapes, and the six newest changes came later.) My first version of this check looked like several runs but was one: neighbouring seeds shared nearly all their
  days. Now they share none.
- **Two fill simulators agree** on all 288 test orders on the two real tapes (144 each, made-up signals, results not printed), and on made-up tapes, for every kind of stop,
  target and entry.
- **The autonomous loop gives the backtest's trades**, on made-up days, on rough ones with jumps and late quotes, when it is killed and restarted up to ten times a
  day, and in 8 of 8 runs on the real tapes (made-up levels, results not printed). A crash in the very moment of sending loses that trade or halts the loop
  (24 of 130 crash points), on purpose: it never sends twice.
- **Independent reviewers** (other AI agents, with their own code) tried to break it. After the fixes in section 4:
  - Signals rewritten from the specification: 13,377 chances over 400 deliberately nasty sessions, no difference. The rewrite had first read three rules (Absorption,
    Trapped, Exhaustion) differently, so section 5 of the specification was made clearer.
  - Looking ahead: on two made-up days the future after four fixed times was swapped for another one, in 19 configurations. 2,412 decisions and 3,347 finished trades,
    none changed.
  - Crashes at 130 different points and thousands of random days with lost messages, late reports and restarts: no order sent twice, no wrong result, nothing left
    open. Random days are a coarse net, though: they missed about half of the bugs planted to test them. The hand-made cases caught those. One limit remains: if the
    exchange loses the stop order *and* stops answering, a trade can be without a stop for more than 3 seconds. No program can repair that.
  - Luck: a false PASS for 21 strategies without an edge came up in 0 to 6% of the runs, depending on the shape of the results (5% is the design), and in 2% for the
    first question.
- **More than 600 planted bugs,** about 200 by me and 427 by a reviewer in two rounds. About 85 of them slipped through the tests at first, so the tests were extended.
  In the last rounds (22 by the reviewer, 84 by me) every one was noticed, one of them only after its test was made harder. Two older ones stay unnoticed because they
  change no result.

### R8. The last completed session (context only, read once from the feed)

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
| Everything about an order is decided on the quote at the decision; the fill comes 100 ms later at any price | The first version also cancelled orders on what happened *during* those 100 ms. That is hindsight: on the real NQ day it would have cancelled about 5% of made-up test orders, mostly because price went through the stop in that moment. No result was read |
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

Found by my own checks, by independent reviewers and by planting bugs. Every fault in the code has a test now. The faults in the documents and in the install step were
corrected and checked by hand, the install in an empty environment.

**Orders and money**
- A result the exchange had not confirmed yet could reach the journal and make it unreadable for good.
- An order still pending at 15:55 could turn into a position that nobody closed. An order still on its way could be written off as never filled.
- A fill was not counted when a halt came first, so a loss was missing from the daily limit.
- Your own kill switch ended overnight if the daily loss limit had been hit before it. Starting the same day twice gave fresh limits.
- A restart with an open trade closed it for no reason. A full disk stopped the emergency exit. A crash during a journal repair could wipe the journal.
- The order manager believed whatever loss the caller named. Then it worked the loss out itself but forgot slippage and gaps. Now it uses the same formula as the sizing step.
- A drawdown lock left at 0 switched the drawdown floor off, and a drawdown larger than the balance was accepted. Now such a limits file is refused.
- After 4 losses in a row the loop refused every trade without showing that it was stopped. Now that is a halt like the others.
- The kill switch could only be pressed or cleared from Python. Now there are two commands, `halt` and `reset`.
- The same journal accepted another starting balance or drawdown the next day, which would have moved the floor. An empty line in a journal stopped the program.

**Prices and signals**
- Quotes looked stale when the price simply had not changed. The importer now writes a standing quote again every 250 ms while messages keep coming.
- A stop set off by a trade could fill at the older, better quote. A moved stop was not checked against the quote at the moment it arrived.
- The loop traded a signal from a minute in which the feed had been silent. After the first fix it still missed three cases: only the trades going silent while
  quotes kept coming, a hole in the minutes *before* the signal, and a whole attempt hidden in the hole. Now every signal after a silence is refused until that edge
  has been quiet for two complete minutes.
- After a restart an ordinary pause between two trades looked like a silent feed, so good signals were refused. The restart now also reads when quotes arrived.
- The observer scored signals right after a silence, although the loop refuses them. Both now use the same detector, and such signals are counted apart.
- Trades far away from the market and days full of short holes passed the data check. Now both are refused (limits in [SPEC section 1](SPEC.md#1-market-and-data)).
- A feed that marks the wrong side as the aggressor passed the data check too, although it would turn every order-flow signal around. Now the price moves are
  compared with the side of their trade. On the real days 12% (NQ) and 2% (ES) go against it. Reversed sides give 88% and 98%; above 40% the day is refused.
- My first version of that check compared each trade with the quote just before it and refused above 5%. That would have thrown out good live days: trades that arrive
  0.2 ms after the quotes are enough (9% on NQ, 44% on ES). No signal reads a quote, so this is only a warning now.
- A trade without a known side made its signal count as "rejected by Reward", although Reward could not judge it. Now it is in neither group.
- A signal was scored although the last seconds of its minute were missing, when the feed came back just after the end of that minute. The loop already refused those.
- A feed that runs 15 minutes late, or a wrong clock, would have counted as a good day, and the data of another contract too. Now each line names its contract, and
  the delay of the trades is checked before anything is stored.
- The loop and the backtest disagreed about a print exactly on the time limit, and about when an intrabar trade ends.

**The live feed, before its first use** (three independent reviewers ran it against pretend servers)
- Before Python 3.13 a Windows clock moves in steps of about 16 ms, so quotes and trades would have lost their order. Now each message gets its own, later time.
- The data could stand still while the line still answered, and nobody would have noticed. Now 15 seconds without a quote or a trade lead to a new connection. A line that
  is dead for 40 seconds leaves a hole of 42 seconds, which a day survives (the limit is 60).
- A click into a Windows window holds everything the program prints, and the recording waited with it. In a Linux window held for 35 seconds nothing is lost now.
- After a mistyped key an empty day was written, and then the same command was refused. Now nothing is written without data.
- A redirect would have carried the login token to another address. Now none is followed.
- A slow clock could bring the same trade twice after a short break, and when only one side of a quote moved, the market looked locked for a moment.
- A quote without a time stopped the whole day. The times are only needed on trades.
- A broken connection, a missing library or a cut answer filled the window with program text. Now each is one plain line.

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
- Older tapes in the folder counted as development days. In a test that turned a FAIL of the first question into a PASS. Now days before 2021-01-04 never count.

**Statistics and reports**
- The simple bootstrap passed strategies with many small wins and rare big losses too often (table above).
- The sentence about Reward against Price could say the opposite of its own numbers, and one kept trade was enough for a claim. Now 50 are needed on each side.
- Trades that Reward confirmed a moment later were counted as rejected by it.
- Strategies without a trade vanished from the report, and the reasons for skipped signals were not shown.
- The observer mixed the three setups in one comparison and gave a verdict on incomplete sessions.
- Drawdown was measured on day totals only, which hides a loss that was won back the same day.
- This journal claimed that split prints were joined before the 40-lot test. They were not. Joining is now a separate experiment.
- The observer had no rule for when its forward test is decided, and it threw the day's trades and quotes away. Now the rule is fixed in `config/forward.toml`, and a kept
  day can be run again after a program update.
- The table in R6 was calculated with shares of the days instead of the fixed dates, so it promised verdicts that can never come. Corrected above.
- The research candidates got a verdict although they were never registered for one. Now they show "not judged".
- On a phone the dashboard cut off the answer to the first question, and it accepted a result file of the wrong kind.
- The install instructions left out one of the two requirement files.

## 5. Data options

Found on 2026-12-24. **Nothing was bought, and I advise against buying now:** the closest free test was a coin flip before costs.

| Source | What | Cost | Fits |
|---|---|---|---|
| Log live trades and quotes on your own PC | NQ from now on, about 200 failed extensions a year (about 150 trades) | No extra cost with a feed you already have | Forward test (`observe --tape`). Slow, but nobody has seen those days |
| Databento | NQ trades and quotes from CME, many years | By size; the exact price shows before you buy | Best for the backtest. Take market by order (MBO), the only kind the importer reads |
| ticksstart | NQ market-by-order files, 2022 to 2026 | One week free by email; $299 for 52 weeks; $1,199 for all | Works with the importer today, but 2021 is missing, so the first question would stay "not asked yet" |
| TopstepX API | Live trades and quotes from now on. Its history has bars only | $14.50 a month with the Topstep code, plus an active account | Forward test, and the only data its orders may be based on |

## 6. Sources

- Topstep: [API access](https://help.topstep.com/en/articles/11187768-topstepx-api-access),
  [Live Funded parameters](https://help.topstep.com/en/articles/10657969-live-funded-account-parameters),
  [what and when to trade](https://help.topstep.com/en/articles/8284206-when-and-what-products-can-i-trade),
  [prohibited conduct](https://help.topstep.com/en/articles/10296582-prohibited-conduct)
- TopstepX API: [ProjectX documentation](https://gateway.docs.projectx.com/), and Microsoft's
  [SignalR protocol](https://github.com/dotnet/aspnetcore/blob/main/src/SignalR/docs/specs/HubProtocol.md), which its live feed uses
- Data: [NQ market by order](https://huggingface.co/datasets/ticksstart/cme-nq-futures-order-book-mbo-1-day),
  [NQ one-minute bars](https://huggingface.co/datasets/mdelcristo/NQ-F_1min_OHLCV_Parquet),
  [Databento CME](https://databento.com/docs/venues-and-datasets/glbx-mdp3), [Databento prices](https://databento.com/pricing-preview)
- Holidays: [CME calendar](https://www.cmegroup.com/tools-information/holiday-calendar/) (the site refuses programs, so the short session on 12-24 was confirmed with
  [a third-party calendar](https://www.financecalendar.com/event/cme-futures-christmas-eve-2026-early-close/))
