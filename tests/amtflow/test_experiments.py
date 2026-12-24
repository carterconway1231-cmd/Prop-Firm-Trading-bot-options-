"""The one-change experiments, the sealed final split and the prop bridge."""
import copy
import json
from datetime import date

import numpy as np
import pytest

import reference

from amtflow import backtest, config, profile, prop, report, synthetic
from amtflow import calendar as cal
from amtflow.signals import VARIATIONS, run_tape
from amtflow.tape import DataError

EV, NQ, S = config.evaluation(), config.instrument("NQ"), 10**9


def cfg(name):
    return config.load(config.DIR / "experiments" / f"{name}.toml")


def splice(a, b, at):
    """Day `a` up to `at`, then a different future taken from day `b`."""
    i, j, k, m = (np.searchsorted(x, at, side="right") for x in (a.t_ts, b.t_ts, a.q_ts, b.q_ts))
    out = copy.copy(a)
    for f in ("t_ts", "t_px", "t_sz", "t_side"):
        setattr(out, f, np.r_[getattr(a, f)[:i], getattr(b, f)[j:]])
    for f in ("q_ts", "q_bid", "q_ask"):
        setattr(out, f, np.r_[getattr(a, f)[:k], getattr(b, f)[m:]])
    return out


@pytest.fixture(scope="module")
def day():
    a, b = synthetic.days(2, seed=61, per_second=3, pull=0.0005)
    return a, b, synthetic.session(b.day, b.symbol, int(b.t_px[0]), 999, 3)


@pytest.mark.parametrize("name", ["intrabar", "developing_60", "composite_5"])
def test_nothing_after_the_decision_matters(day, name):
    a, b, other = day
    c, lv = cfg(name), profile.levels(a)
    full = run_tape(b, lv, c)
    assert len(full) > 3
    for hhmm in ("11:07", "13:30"):
        cut = cal.ns(b.day, hhmm)
        got = run_tape(splice(b, other, cut), lv, c)
        assert [o for o in got if o.decision_ts <= cut] == [o for o in full if o.decision_ts <= cut]


def test_developing_levels_come_from_finished_minutes(day):
    _, b, _ = day
    for o in run_tape(b, None, cfg("developing_60")):
        start = o.decision_ts - 60 * S
        assert start >= cal.ns(b.day, "10:30")
        m = b.t_ts < start
        assert (o.lv.poc, o.lv.vah, o.lv.val) == profile.value_area(*profile.by_price(b.t_px[m], b.t_sz[m]))


def test_intrabar_fires_at_the_first_print_where_the_rule_holds(day):
    a, b, _ = day
    lv = profile.levels(a)
    slow = [o for o in run_tape(b, lv, config.load()) if o.signals["price"]]
    fast = run_tape(b, lv, cfg("intrabar"))
    df, checked = reference.frame(b), 0
    for o in slow[:4]:
        m = o.decision_ts - 60 * S                             # the contact minute
        w = df[(df.ts >= m - 120 * S) & (df.ts < o.decision_ts)]
        want = {}
        for ts in w.ts[w.ts >= o.contact_ts].unique():
            for r in reference.signals(w[w.ts <= ts], lv.vah, lv.val, m - 120 * S, 3):
                if r["level"] == o.level:
                    for v in VARIATIONS:
                        if r[v]:
                            want.setdefault((r["setup"], v), int(ts))
        got = {(f.setup, v): f.decision_ts for f in fast if f.level == o.level and m <= f.decision_ts < o.decision_ts
               for v in VARIATIONS if f.signals[v]}
        assert want and got == want
        checked += min(want.values()) < o.decision_ts - S
    assert checked                                              # and it really is earlier than the minute close


def test_composite_profile(day):
    d = synthetic.days(4, seed=61, per_second=3)
    lv = profile.composite(d[:3])
    px, sz = (np.concatenate([getattr(t, f) for t in d[:3]]) for f in ("t_px", "t_sz"))
    assert (lv.poc, lv.vah, lv.val) == profile.value_area(*profile.by_price(px, sz)) and lv.volume == sz.sum()
    assert profile.composite([d[0]]) == profile.levels(d[0])
    d[1].symbol = "NQM3"
    with pytest.raises(DataError):
        profile.composite(d[:3])


def test_composite_run_keeps_the_same_calendar(tmp_path):
    for t in synthetic.days(5, seed=61, per_second=3):
        t.save(tmp_path / f"{t.day}.npz")
    c = cfg("composite_5")
    c["profile"]["sessions"] = 3
    a, b = (backtest.run_files(tmp_path.glob("*.npz"), x, NQ) for x in (config.load(), c))
    assert [d["day"] for d in a["days"]] == [d for d, _ in b["excluded"]] + [d["day"] for d in b["days"]]
    assert {w for _, w in b["excluded"]} == {"fewer than 3 earlier sessions"} and len(b["days"]) == 2


def test_overnight_profile_is_kept_apart(tmp_path):
    d = synthetic.days(3, seed=61, per_second=3)
    night = [synthetic.session(t.day, t.symbol, int(t.t_px[0]), 7, .5, kind="overnight") for t in d[1:]]
    for k, t in enumerate(d + night[:1]):
        t.save(tmp_path / f"{k}.npz")
    files = list(tmp_path.glob("*.npz"))
    base, over = (backtest.run_files(files, x, NQ) for x in (config.load(), cfg("overnight")))
    assert len(base["days"]) == 2 and base["days"][0]["value"] == (profile.levels(d[0]).val, profile.levels(d[0]).vah)
    assert over["days"][0]["value"] == (profile.levels(night[0]).val, profile.levels(night[0]).vah)
    assert over["excluded"] == [(str(d[2].day), "no overnight tape")]
    for c, p in ((config.load(), night[0]), (cfg("overnight"), d[0])):          # neither can stand in for the other
        assert "preceding session" in backtest.run_pair(p, d[1], c, NQ)["excluded"]


def test_candle_poc_ties_go_low(day):
    a, b, _ = day
    df = reference.frame(b)
    for o in run_tape(b, profile.levels(a), config.load()):
        if o.signals["price"]:
            v = df[(df.ts >= o.decision_ts - 60 * S) & (df.ts < o.decision_ts)].groupby("px").sz.sum()
            assert o.candle_poc == v[v == v.max()].index.min()


@pytest.fixture(scope="module")
def result():
    d = synthetic.days(26, first=date(2023, 1, 9), per_second=4, pull=0.0004)
    return backtest.run(zip(d, d[1:]), config.load(), NQ)


def test_context_tags_are_known_before_the_open(result):
    tags = {d["day"]: d["tags"] for d in result["days"]}
    assert tags["2023-01-12"]["news"] == "CPI" and tags["2023-02-01"]["news"] == "FOMC" and tags["2023-01-13"]["news"] == "none"
    assert result["days"][0]["tags"]["value_migration"] == "unknown"
    for y, r in zip(result["days"], result["days"][1:]):
        if r["day"] != str(cal.step(date.fromisoformat(y["day"]), 1)):
            continue
        lo, hi = (r["value"][k] - y["value"][k] for k in (0, 1))
        assert r["tags"]["value_migration"] == ("up" if lo > 0 < hi else "down" if lo < 0 > hi else "balance")


def test_final_days_stay_sealed(result):
    spoiled = copy.deepcopy(result)
    sealed = set(report.sealed_days(result, EV))
    hit = 0
    for d in spoiled["days"]:
        if d["day"] in sealed:
            for t in d["trades"]:
                t.net, t.r, hit = 1e6, 1e3, hit + 1
    assert hit and len(sealed) == 5
    show = lambda r, **k: json.dumps(report.build(r, EV, **k), default=str)
    assert show(result) == show(spoiled)                        # nothing in the normal report depends on them
    assert show(result, final=True) != show(spoiled, final=True)


def test_every_look_at_the_final_days_is_logged(result, tmp_path):
    assert report.open_final(tmp_path, result, EV) == []
    assert report.open_final(tmp_path, result, EV) == []        # the same configuration again is a reproduction
    other = {**result, "config": {**result["config"], "sha256": "x", "name": "tweaked"}}
    seen = report.open_final(tmp_path, other, EV)
    assert {s["config"] for s in seen} == {"baseline"} and len((tmp_path / "final_looks.jsonl").read_text().splitlines()) == 3
    v = report.build(other, EV, True, seen)["splits"]["final"]["results"]
    assert v and all(x["verdict"].startswith("NOT INDEPENDENT") for x in v.values())


def test_sensitivity_uses_development_days_only(tmp_path, monkeypatch):
    d = synthetic.days(6, seed=61, per_second=2, pull=0.0005)
    for t in d:
        t.save(tmp_path / f"{t.day}.npz")
    used = set()
    real = report.run_files
    monkeypatch.setattr(report, "run_files", lambda *a, only, **k: used.update(only) or real(*a, only=only, **k))
    r = report.experiments(tmp_path.glob("*.npz"), "NQ", EV)
    assert used == {str(t.day) for t in d[1:4]} and r["days"] == 3
    assert set(r["configs"]) == {"baseline"} | {f.stem for f in (config.DIR / "experiments").glob("*.toml")}
    assert r["configs"]["baseline"]


class T:
    def __init__(self, day, net, mae_ticks=0):
        self.day, self.net, self.mae_ticks = day, net, mae_ticks


def test_prop_bridge_counts_real_violations():
    days = [f"2023-03-{i:02d}" for i in range(1, 11)]
    r = prop.account([T(d, -700, -140) for d in days[2:5]], days, NQ, 50)
    assert (r["drawdown_violations"], r["combine_passes"], r["daily_limit_hits"], r["gate"]) == (1, 0, 0, "FAIL")
    r = prop.account([T(d, 1000) for d in days[2:5]], days, NQ, 50)
    assert (r["drawdown_violations"], r["combine_passes"]) == (0, 1) and r["p_pass_first_attempt"] == 1.0
    assert prop.account([T(days[1], 100, -400)], days, NQ, 20)["drawdown_violations"] == 0     # DLL first, not the MLL
    assert prop.account([T(days[1], 100, -400)], days, NQ, 20)["daily_limit_hits"] == 1
