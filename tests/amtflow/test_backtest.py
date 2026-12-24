from datetime import date

import numpy as np
import pytest

import reference

from amtflow import backtest, stats, synthetic
from amtflow import calendar as cal
from amtflow.config import DIR, evaluation, instrument, load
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


def window(t, a, b):
    i, j = np.searchsorted(t.t_ts, [a, b])
    k, m = np.searchsorted(t.q_ts, [a, b])
    return Tape(t.symbol, t.day, t.t_ts[i:j], t.t_px[i:j], t.t_sz[i:j], t.t_side[i:j], t.q_ts[k:m], t.q_bid[k:m], t.q_ask[k:m])


FILL_CONFIGS = ["baseline", "stop_trigger_trade", "breakeven_1r", "partial_1r", "delta_trail", "node_target",
                "candle_poc_entry", "full_rotation", "stop_fixed_40", "time_exit_15"]
MUST_SEE = {"baseline": {"stop", "target", "time", "spread", "target already passed"}, "breakeven_1r": {"breakeven", "stop", "target"},
            "partial_1r": {"target+stop", "stop+stop", "target+target"}, "delta_trail": {"trail", "stop"},
            "node_target": {"no node ahead", "target", "stop"},
            "candle_poc_entry": {"limit not filled", "candle POC is not a retrace", "stop", "target"}}


@pytest.mark.parametrize("name", FILL_CONFIGS)
def test_fills_match_a_second_simulator(name):
    cfg = load(DIR / "experiments" / f"{name}.toml") if name != "baseline" else load()
    rng, seen, n = np.random.default_rng(5), set(), 0
    for seed in range(4):
        t = synthetic.session(D, seed=seed, per_second=1 + seed)
        wide = rng.random(len(t.q_ts)) < .02                              # some spreads too wide to trade
        t.q_ask = t.q_ask + wide * 6
        for _ in range(40):
            k = int(rng.integers(500, len(t.t_ts) - 2))
            dec = int(cal.ns(D, "09:30") + (t.t_ts[k] - cal.ns(D, "09:30")) // (60 * S) * 60 * S)
            side, setup = int(rng.choice([-1, 1])), str(rng.choice(["A", "B", "C"]))
            now = int(t.t_px[np.searchsorted(t.t_ts, dec) - 1])
            o = Opportunity("VAH", 0, side, dec, dec, setup, now - side * int(rng.integers(4, 60)), now, {},
                            candle_poc=now - side * int(rng.integers(0, 12)))
            far = now + side * int(rng.integers(-10, 150))
            nodes = tuple(sorted(int(v) for v in now + rng.integers(-90, 90, 3)))
            lv = Levels(far, max(far, now + 40), min(far, now - 40), 1, hvn=nodes)
            got = backtest.simulate(t, lv, o, "x", cfg, NQ)
            ref = reference.fill(window(t, dec - 10 * S, dec + 2300 * S), lv, o, cfg, cal.ns(D, "15:55"))
            if isinstance(got, str):
                assert got == ref
                seen.add(got)
            else:
                assert (got.entry_ts, got.entry, got.stop, got.target, got.exit_ts, got.exit, got.exit_reason, got.gross_ticks) == ref
                seen.add(got.exit_reason)
                n += 1
    assert n > 40 and MUST_SEE.get(name, {"stop"}) <= seen, (n, seen)


def test_run_files_equals_memory_and_parallel(tmp_path):
    d = synthetic.days(4, seed=90, per_second=4, pull=0.0005) + synthetic.days(2, root="ES", seed=1)
    for t in d:
        t.save(tmp_path / f"{t.symbol}_{t.day}.npz")
    a = backtest.run(list(zip(d[:4], d[1:4])), CFG, NQ)
    files = list(tmp_path.glob("*.npz"))
    b, c = (backtest.run_files(files, CFG, NQ, workers=w) for w in (1, 2))
    assert a == b == c and len(a["days"]) == 3 and a["days"][0]["opportunities"]
    assert a["days"][0]["tags"]["volatility"] == "unknown"
    late = synthetic.session(date(2026, 8, 24), "NQU6")
    late.save(tmp_path / "late.npz")
    from amtflow.tape import LockedDataError
    with pytest.raises(LockedDataError):
        backtest.run_files(tmp_path.glob("*.npz"), CFG, NQ)


def test_walk_forward_picks_on_training_days_only():
    class T:
        def __init__(self, day, variation, r):
            self.day, self.setup, self.variation, self.r = day, "B", variation, r
    days = [str(date.fromordinal(date(2023, 1, 1).toordinal() + i)) for i in range(60)]
    tr = [T(d, "good_then_bad", 1.0 if i < 20 else -1.0) for i, d in enumerate(days)] + [T(d, "flat", 0.1) for d in days]
    w = stats.walk_forward_select(tr, days, dict(train_days=20, test_days=20, min_train_trades=5))
    assert [f["pick"] for f in w["folds"]] == ["B/good_then_bad", "B/flat"]
    assert w["folds"][0]["test_r"] == -1.0 and w["trades"] == 40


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
    assert ok["expectancy_r"]["p"] < .001 and stats.verdict(ok, 300, True, EV) == "PASS"
    assert stats.verdict(stats.summary(flat, days, 200, NQ, EV), 300, False, EV) != "PASS"
    assert "INCONCLUSIVE" in stats.verdict(stats.summary(good[:50], days[:50], 50, NQ, EV), 300, True, EV)
    assert "INCONCLUSIVE" in stats.verdict(ok, 299, True, EV)                     # too little development history
    d = stats.incremental(good, {t.decision_ts for t in good}, EV)
    assert d["difference"] is None and "no evidence" in d["note"]


def test_incremental_answers_the_section_7_question():
    class T:
        def __init__(self, d, r):
            self.day, self.r, self.decision_ts = str(d), r, d
    keep = set(range(300))
    say = lambda kept, cut, n: stats.incremental([T(d, kept) for d in range(300)] + [T(300 + d, cut) for d in range(n)], keep, EV)
    assert say(.2, -1, 80)["note"] == "the filter removes losing trades"
    assert say(.2, 1, 80)["note"] == "the filter removes winning trades"
    assert say(.2, -1, 49)["note"].startswith("inconclusive")
    rng = np.random.default_rng(1)
    same = [T(d, r) for d, r in enumerate(rng.normal(0, 1, 400))]
    assert stats.incremental(same, keep, EV)["note"] == "no meaningful difference shown"
