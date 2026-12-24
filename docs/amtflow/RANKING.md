# Ranked assessment

**No strategy has earned a rank for robustness yet.** A real ranking needs results after costs on tick data, and there are none. What follows is an
order of *what is worth testing first*, using only facts that do not depend on profit. A high place here is **not** a reason to trade.

## Confirmations on NQ, setup B

| Order | Confirmation | Verdict today | Why |
|---|---|---|---|
| 1 | Price control | Test first | The yardstick, and the only one that can get a real answer soon: about 470 trades up to March 2024 find an edge of +0.2R in 6 to 8 of 10 cases |
| 2 | Net selling after the high (candidate) | Test next | The version of your "are they rewarded?" idea that can really differ: keeps 77%. About 98 of the 100 needed final trades |
| 3 | Trapped | Test next | Keeps 73%, so it filters without starving the test. About 94 of 100 |
| 4 | **Reward as written** | **Same as Price** | Kept 3,348 of 3,348. Cannot add anything |
| 5 | Exhaustion | Too rare to judge | About 27 of the 100 needed final trades from 2021 to 2024 |
| 6 | Absorption (10 lots) | Too rare on NQ, far too common on ES | Keeps 10% on NQ and 93% on ES. The number needs its own calibration |
| 7 | Absorption + trapped | Too rare to judge | 13 of 100 |
| 8 | Large trade (40 lots) | Cannot be tested as written | 1 signal in 2,030, or 4 when the prints of one order are joined. On ES 7 or 11% |

## Setups

| Setup | What the bar stand-in says (2023 to 2024, against random levels) | Verdict |
|---|---|---|
| A Edge rejection | +1.9 ticks, p 0.28, 121 signals | No evidence |
| B Failed extension | +1.6 ticks, p 0.28, 513 signals; -0.21R after costs | No evidence, loses money as a trade |
| C Continuation | -1.7 ticks, p 0.29, 539 signals | No evidence |

## Where I disagree with the framework

1. **"Rewarded participants" is already inside the price rule.** Calling it a filter feels like extra proof. It is the same proof twice.
2. **Tight structural stops are expensive on NQ.** The usual stop is 16 ticks and costs take a quarter of it. The strategy must be right far more often than it looks.
3. **A level alone carries nothing so far.** In the bar stand-in, price did no better after a failed extension at a real level than at a random one. So order flow has
   to supply the whole edge, and that is what the tick test will judge.
4. **More filters means fewer trades.** Combining absorption with trapped buyers leaves so few trades that no honest test could pass or fail it.
5. **21 tries need a stiffer test, and a stiffer test needs more trades.** With 21 strategies and no edge at all, about one would pass the usual 5% test by luck. The higher
   bar means that four years of data can only prove very large edges for 20 of the 21. "Not proven" will not mean "does not work".
6. **The end goal has a ceiling.** Topstep does not allow the API on Live Funded accounts, so full automation stops at the Express Funded stage.

## What would change this page

Tick data for 2021 to 2024. First the one question for setup B with the Price rule, then one look at the sealed final fifth for all 21. A strategy gets a real rank only
when it clears every line in [SPEC section 8](SPEC.md#8-how-a-result-is-judged-fixed-before-any-tick-test). If none does, this page will say so.
