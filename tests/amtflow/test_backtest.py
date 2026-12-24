from datetime import date

import numpy as np
import pytest

from amtflow import backtest, stats, synthetic
from amtflow import calendar as cal
from amtflow.config import evaluation, instrument, load
from amtflow.observer import compare, replay
from amtflow.profile import Levels
from amtflow.signals import VARIATIONS, Opportunity
from amtflow.tape import Tape

CFG, NQ, EV = load(), instrument("NQ"), evaluation()
D = date(2023, 1, 9)
T0 = cal.ns(D, "10:00")
S = 10**9
LV = Levels(poc=950, vah=1000, val=900, volume=1)


def tape(quotes, trades=()):
    q = np.array(quotes, float)
    t = np.array(trades or [(3000, 990, 1, 1)], float)
    return Tape("NQH3", D, T0 + (t[:, 0] * S).astype(np.int64), t[:, 1], t[:, 2], t[:, 3],
                T0 + (q[:, 0] * S).astype(np.int64), q[:, 1], q[:, 2])


def opp(side=-1, extreme=1003, setup="B"):
    return Opportunity("VAH", 1000, side, T0 - 50 * S, T0, setup, extreme, 997, dict.fromkeys(VARIATIONS, True))


def sim(quotes, trades=(), o=None, cfg=CFG):
    return backtest.simulate(tape(quotes, trades), LV, o or opp(), "price", cfg, NQ)


def test_target_fill_and_costs():
    r = sim([(0, 996, 997), (5, 949, 950), (6, 948, 949)])
    assert (r.entry, r.stop, r.target, r.risk_ticks) == (995, 1004, 950, 9)       # bid 996 less one tick
    assert r.exit_reason == "target" and r.exit_ts == T0 + 6 * S                   # needs ask one tick through
    assert r.net == 45 * 5 - 3.78 and r.r == pytest.approx(r.net / 45)


def test_stop_slippage_gap_and_trade_trigger():
    r = sim([(0, 996, 997), (5, 1003, 1004)])
    assert r.exit_reason == "stop" and r.exit == 1005
    assert sim([(0, 996, 997), (5, 1020, 1021)]).exit == 1022                      # gap fills at the quote
    r = sim([(0, 996, 997), (9, 1000, 1001)], [(5, 1004, 1, 1)])                    # a print through the stop
    assert r.exit_ts == T0 + 5 * S and r.exit == 1005


def test_stop_wins_a_tie_and_long_mirror():
    r = sim([(0, 996, 997), (5, 947, 948)], [(5, 1004, 1, 1)])
    assert r.exit_reason == "stop"
    o = opp(1, 897, "B")
    r = sim([(0, 903, 904), (5, 951, 952)], [(9, 951, 1, 1)], o)
    assert (r.entry, r.stop, r.target, r.exit_reason, r.gross_ticks) == (905, 896, 950, "target", 45)


def test_skips():
    assert sim([(0, 995, 1000)]) == "spread"
    assert sim([(-3, 996, 997)]) == "stale quote"
    assert sim([(0, 1004, 1005)]) == "already through stop"
    assert sim([(0, 950, 951)]) == "target already passed"
    assert sim([(0, 996, 997), (0.05, 940, 941)]) == "target already passed"      # quote moved inside the latency


def test_time_exit_and_continuation_target():
    r = sim([(0, 996, 997), (1000, 990, 991), (1801, 988, 989)])
    assert r.exit_reason == "time" and r.exit == 992 and r.exit_ts >= T0 + 1800 * S
    r = sim([(0, 1003, 1004), (5, 1021, 1022)], [(9, 1021, 1, 1)], opp(1, 999, "C"))
    assert (r.entry, r.stop, r.target, r.exit_reason) == (1005, 998, 1019, "target")


def test_breakeven_variant():
    cfg = load()
    cfg["exits"]["breakeven_at_r"] = 1.0
    r = sim([(0, 996, 997), (5, 984, 985), (9, 995, 996)], [(30, 990, 1, 1)], cfg=cfg)
    assert r.exit_reason == "breakeven" and r.exit == 997


def pairs(n, **kw):
    d = synthetic.days(n, **kw)
    return list(zip(d, d[1:]))


@pytest.fixture(scope="module")
def result():
    return backtest.run(pairs(25, per_second=5, pull=0.0003), CFG, NQ)


def test_day_limits_and_nesting(result):
    from collections import Counter
    tr = [t for d in result["days"] for t in d["trades"]]
    assert tr and max(Counter((t.day, t.setup, t.variation) for t in tr).values()) <= 2
    for d in result["days"]:
        for o in d["opportunities"]:
            s = o.signals
            assert s["price"] or not any(s.values())
            assert not s["absorption_trapped"] or (s["absorption"] and s["trapped"])
            assert not any(s[v] for v in VARIATIONS[2:]) or s["reward"]


def test_no_edge_on_random_walk(result):
    """A random walk must lose about its costs. A profit here would mean look-ahead or a fill bug."""
    days = backtest.run(pairs(120, seed=500, per_second=3), CFG, NQ)["days"]
    tr = [t for d in days for t in d["trades"] if t.variation == "price"]
    assert len(tr) > 100
    g = np.array([t.gross_ticks for t in tr])
    se = g.std() / np.sqrt(len(g))
    assert g.mean() < 2 * se                                    # no gross profit
    assert g.mean() > -6 - 3 * se                               # and no more than spread + slippage + stop slippage


def test_pairs_are_checked():
    p = pairs(3)
    assert backtest.run([(p[0][0], p[1][1])], CFG, NQ)["excluded"][0][1] == "previous tape is not the preceding session"
    p[0][0].symbol = "NQM3"
    assert backtest.run(p[:1], CFG, NQ)["excluded"][0][1] == "different contracts"


def test_observer_scores_midpoints():
    o = opp()
    t = tape([(0, 996, 997), (0.1, 995, 996), (60.05, 993, 994), (60.1, 990, 991)])
    s = replay(t, [o], CFG)[0]
    assert s.status == "scored" and s.start_mid == 995.5 and s.move_ticks == 5.0
    assert replay(tape([(0, 996, 997), (0.1, 995, 996), (70, 993, 994)]), [o], CFG)[0].status == "missing_end"
    assert replay(tape([(0, 996, 997), (9, 995, 996)]), [o], CFG)[0].status == "missing_start"
    assert "no evidence" in compare([s])["verdict"]
    q = opp()
    q.signals["reward"] = False
    r = compare([s, replay(t, [q], CFG)[0]])
    assert r["reward_retained"]["signals"] == r["reward_rejected"]["signals"] == 1


def test_split_is_chronological_and_verdicts():
    days = [f"2023-01-{i:02d}" for i in range(1, 21)]
    s = stats.split_days(days, EV)
    assert (len(s["development"]), len(s["validation"]), len(s["final"])) == (12, 4, 4)
    assert max(s["development"]) < min(s["validation"]) < min(s["final"])
    assert stats.holm({"a": .01, "b": .04, "c": .03}, .05) == {"a": True, "c": False, "b": False}
    assert stats.trades_needed(0.1, 1.2) == 576
    assert stats.drawdown(np.array([1, -3, 1, -2.])) == 4 and stats.longest_losing([1, -1, -1, 1, -1]) == 2


def test_bootstrap_detects_edge_and_respects_noise(result):
    class T:
        def __init__(self, d, r):
            self.day, self.r, self.decision_ts, self.net, self.risk_ticks, self.mae_ticks, self.mfe_ticks = \
                f"2023-{d // 28 + 1:02d}-{d % 28 + 1:02d}", r, d, r * 100, 10, 0, 0
    rng = np.random.default_rng(0)
    good = [T(d, r) for d, r in enumerate(rng.normal(0.4, 1.2, 200))]
    flat = [T(d, r) for d, r in enumerate(rng.normal(-0.05, 1.2, 200))]
    days = [t.day for t in good]
    ok = stats.summary(good, days, 200, NQ, EV)
    assert ok["expectancy_r"]["p"] < .001 and stats.verdict(ok, True, EV) == "PASS"
    assert stats.verdict(stats.summary(flat, days, 200, NQ, EV), False, EV) != "PASS"
    assert "INCONCLUSIVE" in stats.verdict(stats.summary(good[:50], days[:50], 50, NQ, EV), True, EV)
    d = stats.incremental(good, {t.decision_ts for t in good}, 2000)
    assert d["difference"] is None and "no evidence" in d["note"]
