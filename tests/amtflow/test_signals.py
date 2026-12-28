from datetime import date

import numpy as np
import pytest

import reference
from amtflow import calendar as cal
from amtflow import profile, synthetic
from amtflow.config import DIR, load
from amtflow.profile import Levels
from amtflow.signals import SignalEngine, run_tape

CFG = load()
D = date(2023, 1, 9)
O = cal.ns(D, "09:30")
C = cal.ns(D, "16:00")
S = 10**9
LV = Levels(poc=950, vah=1000, val=900, volume=1)


def play(trades, lv=LV, cfg=CFG):
    """trades: (seconds after open, price, size, side)."""
    e = SignalEngine(lv, O, C, cfg)
    for s, *r in trades:
        e.on_trade(O + int(s * S), *r)
    e.on_clock(C)
    return e.opportunities


INSIDE = [(10, 980, 1, 1), (70, 985, 1, 1)]
OUTSIDE = [(10, 1020, 1, 1), (70, 1015, 1, 1)]


def one(tr, **kw):
    o = play(tr, **kw)
    assert len(o) == 1
    return o[0]


def test_failed_extension_short_reward():
    o = one(INSIDE + [(121, 999, 1, 1), (125, 1003, 2, 1), (130, 1000, 1, -1), (140, 997, 1, 1)])
    assert (o.setup, o.side, o.extreme, o.level) == ("B", -1, 1003, "VAH")
    assert o.signals["price"] and o.signals["reward"]
    # Same prices, but every print at or below high-3 is a buy: Price yes, Reward no.
    o = one(INSIDE + [(121, 999, 1, 1), (125, 1003, 2, 1), (130, 1000, 1, 1), (140, 997, 1, 1)])
    assert o.signals["price"] and not o.signals["reward"]


def test_reward_must_follow_the_first_high():
    o = one(INSIDE + [(121, 999, 1, -1), (125, 1003, 1, 1), (140, 998, 1, 1)])
    assert o.signals["price"] and not o.signals["reward"]


def test_edge_rejection_and_boundaries():
    assert one(INSIDE + [(121, 1000, 1, 1), (140, 997, 1, -1)]).setup == "A"
    o = one(INSIDE + [(121, 1000, 1, 1), (140, 998, 1, -1)])            # only 2 ticks of response
    assert not o.signals["price"] and o.reason == "response too small"
    o = one(INSIDE + [(121, 1000, 1, 1), (125, 1005, 1, 1), (140, 1000, 1, -1)])
    assert o.reason == "close not beyond boundary"


def test_continuation_both_ways():
    o = one(OUTSIDE + [(121, 1001, 1, -1), (125, 998, 1, -1), (140, 1002, 1, 1)])
    assert (o.setup, o.side, o.extreme) == ("C", 1, 998) and o.signals["reward"]
    o = one([(10, 880, 1, 1), (70, 885, 1, 1), (121, 899, 1, 1), (140, 895, 1, -1)])
    assert (o.setup, o.side, o.level) == ("C", -1, "VAL") and o.signals["price"]


def test_a_jump_over_the_contact_zone_is_no_setup():
    """From inside, price must meet the edge before it is beyond it. From outside the same, the other way round."""
    o = one(INSIDE + [(121, 1003, 1, 1), (122, 1002, 1, 1), (125, 1001, 1, 1), (140, 997, 1, -1)])
    assert o.reason == "traded beyond before contact" and not o.setup and not any(o.signals.values())
    assert one(INSIDE + [(121, 1000, 1, 1), (122, 1003, 1, 1), (140, 997, 1, -1)]).setup == "B"
    o = one(OUTSIDE + [(121, 997, 1, -1), (125, 999, 1, -1), (140, 1004, 1, 1)])
    assert o.reason == "traded beyond before contact" and not o.setup


def test_context_rules():
    late = [(121, 1000, 1, 1), (140, 996, 1, -1)]
    assert not play([(70, 985, 1, 1)] + late)                           # one completed candle only
    assert not play([(10, 980, 1, 1), (70, 999, 1, 1)] + late)          # closed one tick away
    assert not play([(10, 1005, 1, 1), (70, 985, 1, 1)] + late)         # mixed context


def test_absorption_window_and_order():
    base = INSIDE + [(121, 999, 1, 1), (125, 1003, 6, 1)]
    end = [(135, 1000, 1, -1), (140, 997, 1, -1)]
    assert one(base + [(126.9, 1001, 4, 1)] + end).signals["absorption"]
    assert not one(base + [(127.1, 1001, 4, 1)] + end).signals["absorption"]      # outside two seconds
    assert not one(base + [(126, 1000, 4, 1)] + end).signals["absorption"]        # fourth row down
    o = one(base + [(126, 1000, 1, -1), (126.5, 1001, 4, 1), (140, 998, 1, 1)])   # reward came before the threshold
    assert o.signals["reward"] and not o.signals["absorption"]


def test_large_trade_exhaustion_trapped():
    s = one(INSIDE + [(121, 999, 1, 1), (123, 1001, 9, 1), (124, 1002, 5, 1), (125, 1003, 2, 1), (140, 997, 3, -1)]).signals
    assert s["exhaustion"] and s["trapped"] and s["absorption"] is False and not s["large_trade"]
    s = one(INSIDE + [(121, 999, 1, 1), (125, 1003, 40, 1), (140, 997, 3, -1)]).signals
    assert s["large_trade"] and s["absorption"] and s["absorption_trapped"] and not s["exhaustion"]
    # Candle body covers the high rows (open at the high): no trapped rows above the body.
    s = one(INSIDE + [(120, 1001, 5, 1), (140, 997, 3, -1)]).signals
    assert not s["trapped"]


def test_a_large_buy_after_the_last_reward_is_not_yet_a_loser():
    high = INSIDE + [(121, 999, 1, 1), (125, 1003, 1, 1), (130, 1000, 1, -1), (135, 1002, 40, 1)]
    s = one(high + [(140, 998, 1, 1)]).signals                          # nobody sold 3 ticks off the high after the big buy
    assert s["reward"] and not s["large_trade"]
    assert one(high + [(140, 998, 1, -1)]).signals["large_trade"]


def test_opposite_signals_at_both_edges_are_marked():
    both = play(INSIDE + [(121, 1000, 1, 1), (130, 900, 1, -1), (140, 950, 1, 1)])
    assert [(o.level, o.side, o.signals["price"], o.ambiguous) for o in both] == [("VAH", -1, True, True), ("VAL", 1, True, True)]
    near = play(INSIDE + [(121, 1000, 1, 1), (130, 900, 1, -1), (140, 902, 1, 1)])       # 2 ticks off the low: only one of them is a signal
    assert [(o.signals["price"], o.ambiguous) for o in near] == [(True, False), (False, False)]


def test_a_tied_busiest_price_goes_to_the_lower_one():
    o = one(INSIDE + [(121, 999, 2, 1), (125, 1003, 2, 1), (130, 1000, 1, -1), (140, 997, 1, 1)])
    assert o.side == -1 and o.candle_poc == 999
    o = one(INSIDE + [(121, 901, 2, -1), (125, 897, 2, -1), (130, 900, 1, 1), (140, 903, 1, -1)])       # not mirrored for a long
    assert o.side == 1 and o.candle_poc == 897


def test_one_order_in_many_prints():
    """The feed may split a 40-lot order. The baseline counts prints; the experiment counts orders."""
    joined = load(DIR / "experiments" / "large_trade_joined.toml")

    def big(trades, cfg=joined):
        e = SignalEngine(LV, O, C, cfg)
        for s, *r in [*INSIDE, (121, 999, 1, 1), *trades, (140, 997, 3, -1)]:
            e.on_trade(O + round(s * S), *r)
        e.on_clock(C)
        return e.opportunities[0].signals["large_trade"]
    split = [(125, 1001, 15, 1), (125, 1002, 15, 1), (125, 1003, 10, 1)]
    assert big(split) and not big(split, CFG)
    assert not big([(125, 1001, 15, 1), (125.1, 1002, 15, 1), (125.2, 1003, 10, 1)])        # three orders, not one
    assert not big([(125, 1001, 30, 1), (125, 1002, 5, -1), (125, 1003, 10, 1)])            # a seller in between
    assert not big([(125, 1000, 20, 1), (125, 1001, 10, 1), (125, 1003, 10, 1)])            # only 20 lots inside the top three rows
    assert not big([(124, 1002, 40, 1), (125, 1003, 1, 1)])                                 # finished before the first high
    assert big([(124, 1003, 1, 1), (125, 1002, 20, 1), (125, 1002, 20, 1)])                 # after the high, inside the rows
    one_print = [(125, 1003, 40, 1)]
    assert big(one_print) and big(one_print, CFG)


def test_unknown_aggressor_kills_order_flow_only():
    s = one(INSIDE + [(121, 999, 1, 0), (125, 1003, 40, 1), (140, 997, 3, -1)])
    assert s.signals["price"] and not s.of_valid and sum(s.signals.values()) == 1


def test_rearm_needs_two_complete_quiet_minutes():
    hit = lambda m: [(60 * m + 1, 1000, 1, 1), (60 * m + 20, 985, 1, -1)]
    quiet = lambda m: [(60 * m + 1, 985, 1, 1)]
    for cfg in (CFG, load(DIR / "experiments" / "intrabar.toml")):              # also when it decides print by print
        assert len(play(INSIDE + hit(2) + quiet(3) + hit(4), cfg=cfg)) == 1
        assert len(play(INSIDE + hit(2) + quiet(3) + quiet(4) + hit(5), cfg=cfg)) == 2


def test_no_look_ahead_and_clock_parity():
    t = synthetic.session(D, seed=3)
    lv = profile.levels(t)
    full = run_tape(t, lv, CFG)
    assert len(full) > 5
    for o in full[::3]:                     # cutting the tape at the decision changes nothing already decided
        k = np.searchsorted(t.t_ts, o.decision_ts)
        e = SignalEngine(lv, O, C, CFG)
        for r in zip(t.t_ts[:k].tolist(), t.t_px[:k].tolist(), t.t_sz[:k].tolist(), t.t_side[:k].tolist()):
            e.on_trade(*r)
        e.on_clock(o.decision_ts)
        assert e.opportunities == [x for x in full if x.decision_ts <= o.decision_ts]


def test_out_of_order_trade_is_refused():
    e = SignalEngine(LV, O, C, CFG)
    e.on_trade(O + 5, 950, 1, 1)
    with pytest.raises(ValueError):
        e.on_trade(O + 4, 950, 1, 1)


@pytest.mark.parametrize("seed", range(10))
def test_matches_independent_implementation(seed):
    rough = seed > 4
    t = synthetic.session(D, seed=seed, per_second=2 + seed % 5, pull=0.004 if seed % 2 or rough else 0.0, rough=rough)
    df = reference.frame(t)
    assert tuple(reference.value_area(df)) == (profile.levels(t).poc, profile.levels(t).vah, profile.levels(t).val)
    m = int(np.median(t.t_px))
    lv = Levels(m, m + 9 + seed, m - 9 - seed, 1)
    ref = reference.signals(df, lv.vah, lv.val, O)
    got = [dict(level=o.level, minute=(o.decision_ts - O) // (60 * S) - 1, setup=o.setup, side=o.side,
                extreme=o.extreme, **o.signals) for o in run_tape(t, lv, CFG)]
    assert len(ref) > 5
    assert got == ref
    if rough:
        assert any(not r["setup"] for r in ref) and any(r["setup"] == "B" and r["price"] for r in ref)
