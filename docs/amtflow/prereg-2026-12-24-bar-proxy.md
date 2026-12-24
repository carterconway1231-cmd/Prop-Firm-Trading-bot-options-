# Pre-registration: failed-extension price pattern at prior-day high/low (NQ, 1-minute bars)

Written and committed before the first run. One look. No setting may change after the run.

**Question.** Does the *price shape* of Strategy B (failed extension, Price control) have directional value at a level
that ordinary bars define exactly? Bars cannot give VAH, VAL, POC, delta or footprint, so none is estimated.

**This is a proxy.** It uses the prior regular session's high and low in place of VAH and VAL. A pass or a fail here is
not a pass or a fail of the Volume Profile strategy.

**Data.** `mdelcristo/NQ-F_1min_OHLCV_Parquet` (Hugging Face, MIT on the card), 2015-2024. 2025 is not downloaded
(vault lock). Roll method undocumented, so sessions from the Monday before expiry week through expiry Friday are out,
as are shortened sessions, sessions after one, and any session (or prior session) without all 390 regular-hours bars.

**Rules** (from the frozen baseline): two prior closes strictly between the two levels, the last at least 2 ticks from the
level; the bar trades 1+ tick beyond and closes 1+ tick back inside and 3+ ticks off its extreme; two complete bars clear of the
contact zone before a new attempt. Bars that open beyond the level are dropped, because contact order is unknown.

**Outcomes.**
1. Primary: direction-adjusted move from the next bar's open to that bar's close (about 60 seconds), in ticks, minus the
   same number at placebo levels. Placebo: 40 random offsets per level per day, 10-50% of the prior day's range,
   either direction, seed 20261224, same rules, both shifted levels kept as a pair.
2. Secondary: one trade per signal (at most 2 per day, stop after 2 losses): enter next open plus 2 adverse ticks, stop 1 tick beyond
   the extreme (2 ticks slippage, gaps fill at the open), target 2R (no POC exists here) needing 1 tick through, 30-minute or 15:55 exit
   with 2 ticks slippage, stop first in a tied bar, $3.78 fees.
3. Secondary, Holm-corrected with the primary (3 tests): Strategy A and Strategy C shapes, outcome 1.

**Split.** Days in order: 60% development, 20% validation, 20% final. Nothing is tuned, so all three are reported.

**Decision.** "Directional value" needs: final split primary difference above 0 with the day-bootstrap 95% interval
excluding 0 after Holm, and the same sign in the other two splits. "Tradable" also needs secondary outcome 2 above 0
after costs with an interval excluding 0 in the final split. Anything else is reported as no evidence of an edge.
