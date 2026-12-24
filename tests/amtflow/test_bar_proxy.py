from datetime import date

import numpy as np

from amtflow import bar_proxy, synthetic
from amtflow import calendar as cal
from amtflow.config import load
from amtflow.profile import Levels
from amtflow.signals import run_tape


def bars(t):
    m = (t.t_ts - cal.ns(t.day, "09:30")) // (60 * 10**9)
    s = np.flatnonzero(np.r_[True, np.diff(m) != 0])
    e = np.r_[s[1:], len(m)] - 1
    assert len(s) == 390
    return np.stack([t.t_px[s], np.maximum.reduceat(t.t_px, s), np.minimum.reduceat(t.t_px, s), t.t_px[e]], 1)


def test_bar_scan_equals_tick_engine_price_control():
    """On the same tape the bar version finds the tick engine's Price signals (apart from bars it must drop)."""
    n = 0
    for seed in range(6):
        t = synthetic.session(date(2023, 1, 9), seed=seed, per_second=6)
        m = int(np.median(t.t_px))
        b = bars(t)
        got = {(i, s, d, x) for _, i, s, d, x in bar_proxy.scan(b, np.array([m + 12]), np.array([m - 12]))}
        ref = set()
        for o in run_tape(t, Levels(m, m + 12, m - 12, 1), load()):
            i = (o.decision_ts - cal.ns(t.day, "09:30")) // (60 * 10**9) - 1
            inside_below = (o.level == "VAH") == (o.setup != "C")
            beyond = (b[i, 0] > o.level_px) if inside_below else (b[i, 0] < o.level_px)
            if o.signals["price"] and not beyond:
                ref.add((i, o.setup, o.side, o.extreme))
        assert {(i, s, d) for i, s, d, _ in got} == {(i, s, d) for i, s, d, _ in ref}
        assert {g for g in got if g[1] == "B"} == {g for g in ref if g[1] == "B"}     # extremes too
        n += len(ref)
    assert n > 30


def test_trade_fills():
    b = np.tile(np.array([990, 991, 989, 990]), (390, 1))
    net, r, _ = bar_proxy.trade(b, 10, -1, 1003)                  # nothing happens: time exit costs 4 ticks + fees
    assert net == -4 * 5 - 3.78
    b[12] = [990, 1010, 940, 990]                                 # stop and target in one bar: stop
    assert bar_proxy.trade(b, 10, -1, 1003)[0] == -(1004 + 2 - 988) * 5 - 3.78
    b[12] = [1010, 1011, 1009, 1010]                              # gap through the stop fills at the open
    assert bar_proxy.trade(b, 10, -1, 1003)[0] == -(1012 - 988) * 5 - 3.78
    b[12] = [990, 991, 955, 960]
    assert bar_proxy.trade(b, 10, -1, 1003)[0] == 32 * 5 - 3.78
