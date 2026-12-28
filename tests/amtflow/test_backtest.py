import copy
import dataclasses
from datetime import date

import numpy as np
import pytest

import reference

from amtflow import backtest, config, stats, synthetic
from amtflow import calendar as cal
from amtflow.config import DIR, evaluation, instrument, load
from amtflow.observer import compare, replay
from amtflow.profile import Levels, levels
from amtflow.signals import NQ_SIZES, VARIATIONS, Opportunity, run_tape
from amtflow.tape import DataError, LockedDataError, Tape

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
    # A sweep prints first and its quote arrives a moment later: the print shows what the stop would have paid.
    r = sim([(0, 996, 997), (5.001, 1015, 1016)], [(5, 1004, 1, 1), (5, 1015, 9, 1)])
    assert r.exit_ts == T0 + 5 * S and r.exit == 1016


def test_stop_wins_a_tie_and_long_mirror():
    r = sim([(0, 996, 997), (5, 947, 948)], [(5, 1004, 1, 1)])
    assert r.exit_reason == "stop"
    o = opp(1, 897, "B")
    r = sim([(0, 903, 904), (5, 951, 952)], [(9, 951, 1, 1)], o)
    assert (r.entry, r.stop, r.target, r.exit_reason, r.gross_ticks) == (905, 896, 950, "target", 45)


def test_skips():
    assert sim([(0, 995, 1000)]) == sim([(0, 997, 997)]) == sim([(0, 998, 997)]) == "spread"           # too wide, locked, crossed
    assert sim([(-3, 996, 997)]) == "stale quote"
    assert sim([(0, 1004, 1005)]) == "already through stop"
    assert sim([(0, 950, 951)]) == "target already passed"


def test_what_happens_after_sending_cannot_cancel_the_order():
    """The order leaves at the decision. A skip based on the next 100 ms would be hindsight."""
    r = sim([(0, 996, 997), (0.05, 940, 941)])                                     # already beyond the target at the fill
    assert (r.entry, r.target, r.exit_reason, r.exit, r.gross_ticks) == (939, 950, "target", 950, -11)
    r = sim([(0, 996, 997), (0.05, 1006, 1007)])                                   # already beyond the stop: out at once
    assert (r.entry, r.stop, r.exit_reason, r.exit, r.exit_ts) == (1005, 1004, "stop", 1008, T0 + S // 10)
    assert r.risk_ticks == 9 and r.r == pytest.approx((-3 * 5 - 3.78) / 45)          # R uses the risk planned at sending
    r = sim([(0, 996, 997), (0.05, 990, 1003), (3, 948, 949)])                      # the spread blew out: a bad fill, not a skip
    assert (r.entry, r.exit_reason, r.gross_ticks, r.mae_ticks) == (989, "target", 39, -14)
    assert sim([(0, 995, 1000), (0.05, 996, 997)]) == "spread"                      # and what was wrong when sending still refuses
    assert sim([(-3, 996, 997), (0.05, 996, 997)]) == "stale quote"


def test_time_exit_and_continuation_target():
    r = sim([(0, 996, 997), (1000, 990, 991), (1801, 988, 989)])
    assert r.exit_reason == "time" and r.exit == 992 and r.exit_ts >= T0 + 1800 * S
    r = sim([(0, 1003, 1004), (5, 1021, 1022)], [(9, 1021, 1, 1)], opp(1, 999, "C"))
    assert (r.entry, r.stop, r.target, r.exit_reason) == (1005, 998, 1019, "target")


def test_only_what_lies_between_the_fill_and_the_limit_counts():
    stop_at = lambda sec: sim([(0, 996, 997)], [(sec, 1004, 1, 1)])
    assert stop_at(.1).exit_reason == "time" and stop_at(.1 + 1e-6).exit_reason == "stop"       # filled at 0.1 s
    assert stop_at(1800.1 - 1e-6).exit_reason == "stop" and stop_at(1800.1).exit_reason == "time"
    target_at = lambda sec: sim([(0, 996, 997), (sec, 948, 949)])
    assert target_at(1800.1 - 1e-6).exit_reason == "target" and target_at(1800.1).exit_reason == "time"


def test_a_trailed_stop_never_loosens():
    cfg = load(DIR / "experiments" / "delta_trail.toml")
    quotes = [(0, 996, 997), (65, 984, 985), (200, 988, 989), (300, 948, 949)]
    # Minute 2 favours the short, so the stop goes to 986. Before it gets there one trade prints at 995, and minute 3 favours the short again.
    r = sim(quotes, [(70, 985, 5, -1), (120.05, 995, 1, -1), (130, 984, 5, -1)], cfg=cfg)
    assert (r.exit_reason, r.exit, r.exit_ts) == ("trail", 990, T0 + 200 * S)


def test_breakeven_variant():
    cfg = load()
    cfg["exits"]["breakeven_at_r"] = 1.0
    r = sim([(0, 996, 997), (5, 984, 985), (9, 995, 996)], [(30, 990, 1, 1)], cfg=cfg)
    assert r.exit_reason == "breakeven" and r.exit == 997
    r = sim([(0, 996, 997), (5, 984, 985), (5.05, 990, 991), (9, 948, 949)], [(30, 990, 1, 1)], cfg=cfg)
    assert r.exit_reason == "target"
    r = sim([(0, 996, 997), (5, 984, 985), (5.05, 1000, 1001), (5.2, 948, 949)], [(30, 990, 1, 1)], cfg=cfg)
    assert (r.exit_reason, r.exit, r.exit_ts) == ("breakeven", 1002, T0 + 51 * S // 10 + 1)     # on arrival it meets a worse price


def window(t, a, b):
    i, j = np.searchsorted(t.t_ts, [a, b])
    k, m = np.searchsorted(t.q_ts, [a, b])
    return Tape(t.symbol, t.day, t.t_ts[i:j], t.t_px[i:j], t.t_sz[i:j], t.t_side[i:j], t.q_ts[k:m], t.q_bid[k:m], t.q_ask[k:m])


FILL_CONFIGS = ["baseline", "stop_trigger_trade", "breakeven_1r", "partial_1r", "delta_trail", "node_target",
                "candle_poc_entry", "full_rotation", "stop_fixed_40", "stop_volatility", "time_exit_15", "latency_500"]
MUST_SEE = {"baseline": {"stop", "target", "time", "spread", "target already passed"}, "breakeven_1r": {"breakeven", "stop", "target"},
            "partial_1r": {"target+stop", "stop+stop", "target+target"}, "delta_trail": {"trail", "stop"},
            "node_target": {"no node ahead", "target", "stop"},
            "candle_poc_entry": {"limit not filled", "candle POC is not a retrace", "stop", "target"}}


@pytest.mark.parametrize("name", FILL_CONFIGS)
def test_fills_match_a_second_simulator(name):
    cfg = load(DIR / "experiments" / f"{name}.toml") if name != "baseline" else load()
    rng, seen, n = np.random.default_rng(5), set(), 0
    for seed in range(4):
        t = synthetic.session(D, seed=seed, per_second=1 + seed, rough=seed > 1)
        wide = rng.random(len(t.q_ts)) < .06                              # some spreads too wide to trade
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
            ref = reference.fill(window(t, dec - (900 if name == "stop_volatility" else 10) * S, dec + 2300 * S), lv, o, cfg, cal.ns(D, "15:55"))
            if isinstance(got, str):
                assert got == ref
                seen.add(got)
            else:
                assert (got.entry_ts, got.entry, got.stop, got.target, got.exit_ts, got.exit, got.exit_reason, got.gross_ticks,
                        got.risk_ticks) == ref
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
    p[0][1].kind = "overnight"
    assert backtest.run(p[:1], CFG, NQ)["excluded"][0][1] == "previous tape is not the preceding session"
    p[0][1].kind = "rth"
    p[0][0].synthetic = False
    assert backtest.run(p[:1], CFG, NQ)["excluded"][0][1] == "made-up and real data mixed"
    p[0][0].synthetic = True
    p[0][0].symbol = "NQM3"
    assert backtest.run(p[:1], CFG, NQ)["excluded"][0][1] == "different contracts"
    friday = synthetic.days(1, first=date(2023, 4, 6))[0]       # no session: the reason is the calendar, not the pair
    friday.day = date(2023, 4, 7)
    assert backtest.run_pair(p[0][0], friday, CFG, NQ)["excluded"] == "exchange closed"


def test_damaged_tapes_are_not_traded():
    """Crossed quotes spoil a day for trading but not for its volume profile. A hole in the trades spoils both."""
    a, b = pairs(2, per_second=2)[0]
    run = lambda a, b: backtest.run([(a, b)], CFG, NQ)

    def crossed(t):
        t = copy.copy(t)
        t.q_bid = np.where(np.arange(len(t.q_bid)) % 500, t.q_bid, t.q_ask + 1)
        return t

    def hole(t):
        t, keep = copy.copy(t), (t.t_ts < cal.ns(t.day, "11:00")) | (t.t_ts > cal.ns(t.day, "11:02"))
        for f in ("t_px", "t_sz", "t_side", "t_ts"):
            setattr(t, f, getattr(t, f)[keep])
        return t
    assert run(a, b)["days"] and run(crossed(a), b)["days"]
    assert run(a, crossed(b))["excluded"][0][1].endswith("locked or crossed quotes")
    assert run(a, hole(b))["excluded"][0][1].startswith("12") and "without a trade" in run(a, hole(b))["excluded"][0][1]
    assert run(hole(a), b)["excluded"][0][1].startswith("previous: 12")


def test_ambiguous_signals_are_not_traded():
    a, b = synthetic.days(2, seed=61, per_second=3, pull=.0005)
    lv = levels(a)
    o = [x for x in run_tape(b, lv, CFG) if x.setup == "B" and x.signals["price"]][:1]
    assert backtest.run_day(b, lv, CFG, NQ, o)["trades"]
    o[0].ambiguous = True
    r = backtest.run_day(b, lv, CFG, NQ, o)
    assert not r["trades"] and {why for _, _, why in r["skips"]} == {"ambiguous"}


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


def test_the_split_is_a_date_and_does_not_move_with_the_data():
    """Adding days, or looking at a few of them, must never turn a sealed day into an open one."""
    days, d = [], date(2021, 1, 4)
    while d.year < 2025:
        days.append(str(d))
        d = cal.step(d, 1)
    s = stats.split_days(days, EV)
    assert [len(s[p]) for p in ("development", "validation", "final")] == [603, 201, 201] and sum(s.values(), []) == days
    for some in (days[700:], days[::7], [*days, "2026-12-29"], days[-3:]):
        t = stats.split_days(some, EV)
        assert all(set(t[p]) - {"2026-12-29"} <= set(s[p]) for p in s) and sum(t.values(), []) == some
    ev = stats.by_share([f"2023-01-{i:02d}" for i in range(1, 21)], EV)                 # made-up data only
    assert [len(v) for v in stats.split_days([f"2023-01-{i:02d}" for i in range(1, 21)], ev).values()] == [12, 4, 4]


def test_verdict_helpers():
    assert stats.holm({"a": .01, "b": .04, "c": .03}, .05) == {"a": True, "c": False, "b": False}
    assert stats.detectable({"se": .1}, .05) == pytest.approx(.1 * (1.6449 + .8416), abs=1e-4) and stats.detectable({"se": None}, .05) is None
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


class R:
    """A trade with nothing but a result."""
    def __init__(self, d, r):
        self.day, self.r, self.decision_ts, self.level = str(d), r, d, "VAH"


def test_studentized_range_matches_a_plain_loop():
    """The fast version against the textbook one, written out trade by trade."""
    rng = np.random.default_rng(3)
    tr = [R(d, r) for d, r in zip(rng.integers(0, 40, 90), rng.normal(.1, 1, 90))]
    by = {}
    for t in tr:
        by.setdefault(t.day, []).append(t.r)
    days, k = list(by.values()), len(by)

    def one(sample):
        n = sum(map(len, sample))
        m = sum(map(sum, sample)) / n
        return m, (sum((sum(v) - m * len(v)) ** 2 for v in sample) * k / (k - 1)) ** .5 / n
    m, se = one(days)
    ts = []
    for row in np.random.default_rng(7).integers(0, k, (3000, k)):
        a, b = one([days[i] for i in row])
        ts.append((a - m) / b)
    got = stats.cluster_mean(tr, 3000)
    want = (m, m - np.quantile(ts, .975) * se, m - np.quantile(ts, .025) * se, (1 + sum(t >= m / se for t in ts)) / 3001, se)
    assert [got[x] for x in ("mean", "lo", "hi", "p", "se")] == pytest.approx(want)
    # Two groups with nothing in the second day's column give the plain difference of two independent means.
    a, b = [R(d, r) for d, r in enumerate(rng.normal(.2, 1, 150))], [R(200 + d, r) for d, r in enumerate(rng.normal(-.2, 1, 150))]
    d = stats.incremental(a + b, {(t.decision_ts, "VAH") for t in a}, EV)
    ra, rb = (np.array([t.r for t in x]) for x in (a, b))
    half = 1.97 * (ra.var() / 150 + rb.var() / 150) ** .5
    assert d["difference"] == pytest.approx(ra.mean() - rb.mean())
    assert (d["lo"], d["hi"]) == pytest.approx((d["difference"] - half, d["difference"] + half), abs=.06)


def test_ranges_stay_within_what_was_seen():
    few = [R(d, x) for d, x in enumerate([1, 2, -1, 1.5, .5, 1, 1, 1, 1])]
    assert stats.cluster_mean(few, 500) == {"mean": pytest.approx(8 / 9), "lo": None, "hi": None, "p": None, "se": None}
    d = stats.cluster_mean([*few, R(9, 1), R(9, 0)], 500)       # ten days are enough for a range
    assert d["lo"] is not None
    d = stats.cluster_mean([R(d, -3 if d == 7 else .1) for d in range(20)], 2000)      # half the draws miss the only big loss
    assert d["lo"] == -3 and d["hi"] <= .1 and d["p"] > .3


@pytest.mark.parametrize("win,gain,loss", [(.8, .275, -1.1), (.95, .1, -1.9), (1.1 / 3, 1.9, -1.1)])
def test_no_edge_rarely_looks_like_one(win, gain, loss):
    """Many small wins and a rare big loss, true average exactly zero. The plain percentile bootstrap passed these 7 to 14% of the time."""
    rng, hits = np.random.default_rng(11), 0
    for _ in range(300):
        r = np.where(rng.random(100) < win, gain, loss)
        hits += stats.cluster_mean([R(d, x) for d, x in enumerate(r)], 600)["p"] <= .05
    assert hits / 300 < .08                                     # 5% wanted, the rest is luck of 300 tries


def test_incremental_answers_the_section_7_question():
    rng, keep = np.random.default_rng(1), {(d, "VAH") for d in range(300)}
    noise = lambda n: (z := rng.normal(0, .5, n)) - z.mean()

    def say(kept, cut, n, m=300):
        d = stats.incremental([R(300 - m + i, kept + z) for i, z in enumerate(noise(m))]
                              + [R(300 + i, cut + z) for i, z in enumerate(noise(n))], keep, EV)
        assert d["kept"] == m and d["rejected"] == n and d["difference"] == pytest.approx(kept - cut)
        return d["note"]
    assert say(.2, -1, 80) == "the filter removes losing trades; the kept trades did better"
    assert say(.2, 1, 80) == "the filter removes profitable trades; the kept trades did worse"
    # Kept trades clearly better, yet the removed ones made money: the filter threw profit away and the note must say so.
    assert say(1, .3, 80) == "the filter removes profitable trades; the kept trades did better"
    assert say(-1, -.3, 80) == "the filter removes losing trades; the kept trades did worse"
    assert say(0, 0, 80) == ("the removed trades are neither clearly losing nor clearly profitable; "
                             "no meaningful difference from the kept trades")
    assert say(.2, -1, 49).startswith("inconclusive") and say(.2, -1, 80, 49).startswith("inconclusive")
    d = stats.incremental([R(d, 1) for d in range(300)], keep, EV)
    assert d["difference"] is None and "no evidence" in d["note"]
    # The other edge at the same moment is another trade.
    d = stats.incremental([R(d, 1) for d in range(300)], {(d, "VAL") for d in range(300)}, EV)
    assert (d["kept"], d["rejected"]) == (0, 300)


def test_a_trade_without_a_known_side_is_neither_kept_nor_rejected():
    """The filter could not judge it, so it says nothing about what the filter removes. The Price result still counts it."""
    from amtflow import report
    rng = np.random.default_rng(1)
    days = [dataclasses.replace(t, t_side=np.where(rng.random(len(t.t_ts)) < .002, 0, t.t_side)) for t in synthetic.days(12, per_second=5, pull=0.0003)]
    res = backtest.run(list(zip(days, days[1:])), CFG, NQ)["days"]
    trades = [t for d in res for t in d["trades"]]
    known = {(o.decision_ts, o.level) for d in res for o in d["opportunities"] if o.of_valid}
    price = [(t.decision_ts, t.level) in known for t in trades if report.name(t) == "B/price"]
    s = report._split(res, trades, NQ, EV)
    for x in (s["reward_vs_price"], *s["filters_vs_price"].values()):
        assert x["kept"] + x["rejected"] == sum(price) < len(price) == s["results"]["B/price"]["trades"]


def test_locked_days_need_the_exam_flag_on_every_path():
    a, b = synthetic.days(2, first=date(2026, 8, 24), per_second=1)
    assert "excluded" in backtest.run_pair(b, a, CFG, NQ)        # made-up tapes may carry any date
    a.synthetic = b.synthetic = False
    with pytest.raises(LockedDataError):
        backtest.run_pair(a, b, CFG, NQ)
    assert backtest.run_pair(a, b, CFG, NQ, exam=True)["day"] == str(b.day)


def test_empty_and_foreign_folders_are_refused(tmp_path):
    with pytest.raises(DataError, match="at least two NQ"):
        backtest.run_files([], CFG, NQ)
    d = synthetic.days(2, per_second=1)
    for t in d:
        t.save(tmp_path / f"{t.day}.npz")
    with pytest.raises(DataError, match="at least two ES"):
        backtest.run_files(tmp_path.glob("*.npz"), CFG, config.instrument("ES"))
    d[0].symbol = "NQX3H"
    d[0].save(tmp_path / "odd.npz")
    with pytest.raises(DataError, match="unknown contract"):
        backtest.run_files(tmp_path.glob("*.npz"), CFG, NQ)


def test_other_markets_do_not_borrow_the_nq_numbers(result):
    """10 and 40 contracts mean something else in ES or MNQ, so those three confirmations do not run there."""
    d = synthetic.days(8, seed=3, per_second=5, pull=0.0006, root="ES")
    es = backtest.run(zip(d, d[1:]), CFG, config.instrument("ES"))
    seen = lambda r: {t.variation for x in r["days"] for t in x["trades"]} | {v for x in r["days"] for _, v, _ in x["skips"]}
    assert not seen(es) & set(NQ_SIZES) and {"price", "reward", "trapped"} <= seen(es)
    assert any(o.signals["absorption"] for x in es["days"] for o in x["opportunities"])     # there would have been trades
    assert set(NQ_SIZES) & seen(result)
