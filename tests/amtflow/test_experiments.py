"""The one-change experiments, the sealed final split and the prop bridge."""
import copy
import json
from datetime import date

import numpy as np
import pytest

import reference

from amtflow import backtest, config, profile, prop, report, stats, synthetic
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


def test_candle_poc_is_the_busiest_price(day):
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


def test_market_and_liquidity_tags():
    """Hand-made sessions: 25 rising days on one contract, a roll with a price jump, then falling days and one busy day."""
    def row(i, sym, first, last, size=1000):
        return {"day": str(date(2023, 1, 1).fromordinal(date(2023, 1, 1).toordinal() + i)), "tags": {}, "prior_range": 10,
                "value": (0, 1), "prior": (sym, first, last, size)}
    px, rows = 1000, []
    for i in range(25):
        rows.append(row(i, "NQH3", px + 2, px + 5, 1000))
        px += 5
    rows.append(row(25, "NQM3", px + 400, px + 390, 1600))                      # the 400-tick roll jump is not a market move
    rows += [row(26 + i, "NQM3", 0, px + 390 - 15 * (i + 1), 650 if i == 3 else 1000) for i in range(10)]
    tags = [d["tags"] for d in backtest._collect(rows, config.load(), NQ)["days"]]
    assert [t["market"] for t in tags[:20]] == ["unknown"] * 19 + ["bull"]
    total = [3, *[5] * 24, -10, *[-15] * 10]
    assert [t["market"] for t in tags[19:]] == ["bull" if sum(total[:i + 1]) > 0 else "bear" for i in range(19, 36)]
    assert {t["market"] for t in tags[19:]} == {"bull", "bear"}
    assert [t["liquidity"] for t in tags[:11]] == ["unknown"] * 10 + ["normal"]
    assert [i for i, t in enumerate(tags) if t["liquidity"] == "abnormal"] == [25, 29]


@pytest.fixture(scope="module")
def ev(result):
    """The real criteria with the split moved to 60/20/20 of the made-up days."""
    return stats.by_share([d["day"] for d in result["days"]] + [d for d, _ in result["excluded"]], EV)


def test_final_days_stay_sealed(result, ev):
    spoiled = copy.deepcopy(result)
    sealed = set(report.by_part(result, ev)["final"])
    hit = 0
    for d in spoiled["days"]:
        if d["day"] in sealed:
            for t in d["trades"]:
                t.net, t.r, hit = 1e6, 1e3, hit + 1
    assert hit and len(sealed) == 5
    show = lambda r, **k: json.dumps(report.build(r, ev, **k), default=str)
    assert show(result) == show(spoiled)                        # nothing in the normal report depends on them
    assert show(result, final=True) != show(spoiled, final=True)


def test_every_look_at_the_final_days_is_logged(result, ev, looks):
    meta, mnq = config.load()["meta"], config.instrument("MNQ")
    days = [f"2024-04-{i:02d}" for i in range(1, 21)]
    report.build(result, ev, True)
    assert not looks.exists()                                                               # made-up days are not a look
    assert report.look(meta, NQ, days[:10]) == [] == report.look(meta, NQ, days[:10])       # an exact repeat is a reproduction
    n = lambda *a: len(report.look(*a))
    assert n(meta, NQ, days[:12]) == 2                                                      # the same rules on growing data are not
    assert n({**meta, "fingerprint": "x", "name": "tweaked"}, NQ, days[:10]) == 3           # other rules, criteria or code
    assert n(meta, mnq, days[:10]) == 4 and n(meta, NQ, days[2:3]) == 5                     # the micro is the same market; one day of it
    assert n(meta, NQ, days[15:]) == 0 == n(meta, config.instrument("ES"), days[:10])       # days nobody saw; another market
    log = [json.loads(x) for x in looks.read_text().splitlines()]
    assert len(log) == 8 and log[2]["days"] == 12 and log[4]["symbol"] == "MNQ" and log[4]["market"] == "NQ"
    with pytest.raises(DataError):
        report.look(meta, NQ, [])



def test_opening_the_final_days_logs_itself(ev, looks):
    """Whoever builds the final report leaves a line, also without the command line."""
    res = many({"B/reward": lambda i: .5 + (i % 2) * .1})
    seen = lambda: sum(json.loads(x)["what"] == "sealed days" for x in looks.read_text().splitlines())
    report.build(res, EV)
    assert seen() == 0
    first = report.build(res, EV, True)["splits"]["final"]
    assert first["results"]["B/reward"]["verdict"] == "PASS" and seen() == 1
    b = first["results"]["B/reward"]
    assert b["detectable_r"] == stats.detectable(b["expectancy_r"], .05 / 21) and "detectable_r" not in first["results"]["A/price"]
    with pytest.raises(DataError, match="made-up and real"):                                # a made-up day is no way around the log
        report.build({**res, "days": [{**res["days"][0], "synthetic": True}, *res["days"][1:]]}, EV, True)
    again = report.build({**res, "days": res["days"][:-1]}, EV, True)["splits"]["final"]["results"]
    assert all(x["verdict"].startswith("NOT INDEPENDENT: 1 earlier") for x in again.values())


def test_the_same_dates_with_other_tapes_are_another_look(looks):
    """20 days unusable in the first run and repaired in the second: the dates are the same, the trades are not. So are looser criteria."""
    z = np.random.default_rng(5).normal(0, 1, 1000)

    def ask(bad, ev=EV):
        r = many({"B/price": lambda i: .5 + z[i]})
        r["excluded"] = [(d["day"], "gap") for d in r["days"][bad:bad + 20]]
        del r["days"][bad:bad + 20]
        r = report.build(r, ev, True)
        return r["first_question"]["verdict"], r["splits"]["final"]["results"]["B/price"]["verdict"]
    assert ask(100) == ask(100) == ("PASS", "PASS")
    assert ask(300) == ("NOT INDEPENDENT: 2 earlier look(s) at this question", "PASS")
    assert ask(900) == ("NOT INDEPENDENT: 3 earlier look(s) at this question", "NOT INDEPENDENT: 3 earlier look(s) at these days")
    looks.unlink()
    loose = {**EV, "criteria": {**EV["criteria"], "alpha": .9}}                             # handed over in memory, no file has changed
    assert ask(100) == ("PASS", "PASS") and all(v.startswith("NOT INDEPENDENT: 1") for v in ask(100, loose))


def test_older_days_never_count():
    """Tapes from before the first development day may only serve as "yesterday". They once entered the first question and turned a FAIL into a PASS."""
    z = np.random.default_rng(5).normal(-.05, 1, 1900)
    old = many({"B/price": lambda i: 2 + z[i]}, first=date(2018, 1, 2), n=700)
    new = many({"B/price": lambda i: z[i]}, first=date(2021, 1, 4), n=1000)
    both = {**new, "days": old["days"] + new["days"], "excluded": [("2017-01-03", "gap")]}
    a, b = report.build(new, EV, prop_paths=20), report.build(both, EV, prop_paths=20)
    assert a["first_question"]["verdict"] == "FAIL" and a.pop("excluded") == []
    assert b.pop("excluded") == [*((d["day"], "before 2021-01-04") for d in old["days"]), ("2017-01-03", "gap")] and old["days"][-1]["day"] < "2021-01-04"
    assert a == b


def test_all_21_are_listed_with_the_reasons_for_no_trade(result, ev):
    r = report.build(many({"B/reward": lambda i: 1}, n=9), EV)["splits"]["development"]["results"]
    assert list(r) == report.FAMILY and {k: v["trades"] for k, v in r.items() if v["trades"]} == {"B/reward": 9}
    r = report.build(result, ev)["splits"]["development"]
    dev = [d for d in result["days"] if d["day"] in stats.split_days([d["day"] for d in result["days"]], ev)["development"]]
    for k in ("B/price", "A/reward", "C/trapped"):
        s, v = k.split("/")
        chances = sum(o.setup == s and o.signals[v] for d in dev for o in d["opportunities"])
        assert r["results"][k]["opportunities"] == chances == r["results"][k]["trades"] + sum(r["skipped"].get(k, {}).values())


def test_every_filter_is_compared_with_the_price_rule(result, ev):
    x, others = report.build(result, ev)["splits"]["development"], [*report.VARIATIONS[2:], *report.CANDIDATES]
    dev = set(report.by_part(result, ev)["development"])
    mine = [(t, next(o for o in d["opportunities"] if (o.decision_ts, o.level) == (t.decision_ts, t.level)))
            for d in result["days"] if d["day"] in dev for t in d["trades"] if report.name(t) == "B/price"]
    assert list(x["filters_vs_price"]) == others and len(mine) == x["results"]["B/price"]["trades"] > 20
    for v, q in [("reward", x["reward_vs_price"]), *x["filters_vs_price"].items()]:
        kept = [bool(o.signals.get(v) or o.extra.get(v)) for _, o in mine]
        assert (q["kept"], q["rejected"]) == (sum(kept), len(mine) - sum(kept)) and q["rejected_losers"] == sum(t.r < 0 for (t, _), k in zip(mine, kept) if not k)
    assert list(report.build({**result, "instrument": "ES"}, ev)["splits"]["development"]["filters_vs_price"]) == ["trapped", "exhaustion", *report.CANDIDATES]


def test_drawdown_counts_every_trade_and_not_only_day_totals():
    s = stats.summary([fake("2023-01-04", -3, n=1), fake("2023-01-04", 3, n=2)], ["2023-01-04"], 2, NQ, EV)
    assert (s["max_drawdown"], s["max_drawdown_daily"]) == (300, 0)


def fake(day, r, v="price", setup="B", n=0):
    return backtest.Trade("NQH3", day, setup, v, "VAH", -1, n, 0, 0, 0, 0, 0, 0, "stop", 20, 0, r * 100, r, 0, 0, False)


def many(rows, first=date(2021, 1, 4), n=1000, ins="NQ"):
    """A finished backtest made of hand-written trades: {strategy: function from the day number to R or None}."""
    days, d = [], first
    for i in range(n):
        tr = [fake(str(d), f(i), k.split("/")[1], k[0], i) for k, f in rows.items() if f(i) is not None]
        days.append({"day": str(d), "opportunities": [], "trades": tr, "skips": {}, "tags": {"news": "none"}, "synthetic": False})
        d = cal.step(d, 1)
    return {"days": days, "excluded": [], "config": config.load()["meta"], "instrument": ins}


def test_small_samples_do_not_loosen_the_bar(looks):
    """Holm lets the best result go first. A strategy with too few trades must not use up that place."""
    rng = np.random.default_rng(2)
    z = rng.normal(0, 1, 1000)
    z[804:] = (z[804:] - z[804:].mean()) / z[804:].std()

    def final(by_strategy):
        looks.unlink(missing_ok=True)                                                       # each of these is a world of its own
        return report.build(many(by_strategy), EV, True)["splits"]["final"]["results"]
    for edge in np.arange(.15, .4, .01):                        # a result strong enough for step 5 or later but not for step 1
        good = {"B/reward": lambda i: edge + z[i]}
        p = final(good)["B/reward"]["expectancy_r"]["p"]
        if .05 / 21 < p < .05 / 18:
            break
    else:
        pytest.fail("no such edge")
    lucky = dict.fromkeys(("A/large_trade", "B/large_trade", "C/large_trade", "A/absorption"), lambda i: 2 + z[i] if i > 940 else None)
    r = final(good | lucky)
    assert r["A/large_trade"]["expectancy_r"]["p"] < .001 and r["A/large_trade"]["verdict"].startswith("INCONCLUSIVE (sample")
    assert r["B/reward"]["verdict"] == "INCONCLUSIVE"
    strong = final({k: lambda i: .5 + z[i] for k in ("B/reward", "B/reward_delta")})
    assert strong["B/reward"]["verdict"] == "PASS" and strong["B/price"]["verdict"].startswith("INCONCLUSIVE (sample")
    assert strong["B/reward_delta"]["verdict"] == "NOT JUDGED (research candidate, outside the 21)"        # however good it looks


def test_the_first_question_is_judged_on_the_open_days(looks):
    """Failed extension with the Price rule, alone, on development and validation days. Sealed days and experiments stay out of it."""
    rng = np.random.default_rng(5)
    z = rng.normal(0, 1.2, 1000)
    z[:804] -= z[:804].mean()
    r = lambda edge, tail, n: (lambda i: (edge if i < 804 else tail) + z[i] if i < n else None)

    def ask(edge, tail=0, n=1000):
        looks.unlink(missing_ok=True)                                                       # each of these is a world of its own
        return report.build(many({"B/price": r(edge, tail, n), "B/reward": lambda i: 9}), EV)["first_question"]
    q = ask(.3)
    assert (q["strategy"], q["days"], q["trades"], q["verdict"]) == ("B/price", 804, 804, "PASS")
    assert q == ask(.3, tail=50) and "sealed" in report.build(many({"B/price": lambda i: 1}), EV)["splits"]["final"]
    assert q["expectancy_r"]["mean"] == pytest.approx(.3) and q["detectable_r"] == pytest.approx(q["expectancy_r"]["se"] * (1.95996 + .84162), abs=1e-4)
    assert [ask(e)["verdict"] for e in (-.01, .15)] == ["FAIL", "PASS"] and ask(.09)["verdict"] == "INCONCLUSIVE"     # below the +0.10R bar
    assert ask(.5, n=299)["verdict"].startswith("INCONCLUSIVE (sample")
    looks.unlink()
    r = many({"B/price": lambda i: 1})
    assert report.build(r, EV, True)["first_question"]["trades"] == 804                     # also when the sealed days are open
    assert "first_question" not in report.build({**r, "config": cfg("time_exit_15")["meta"]}, EV)
    assert "first_question" not in report.build({**r, "config": {**r["config"], "sha256": "a baseline edited on these days"}}, EV)
    assert all("first_question" not in report.build({**r, "instrument": s}, EV) for s in ("ES", "MNQ"))
    looks.unlink()
    assert report.build(many({}), EV)["first_question"]["verdict"].startswith("INCONCLUSIVE (sample")


def test_the_first_question_is_asked_once(looks):
    """Asked after every new batch of days, a strategy without an edge gets a new chance to pass each time."""
    good = {"B/price": lambda i: .5 + (i % 2) * .1}
    ask = lambda n=1000, **k: report.build({**many(good, n=n), **k}, EV)["first_question"]
    assert ask(700)["verdict"] == "NOT ASKED YET: only 87.2% of the days it can trade from 2021-01-04 to 2024-03-14 are in the data and usable"
    broken = many(good)
    broken["excluded"], broken["days"] = [(d["day"], "crossed quotes") for d in broken["days"][60:]], broken["days"][:60]      # an import gone wrong
    assert "NOT ASKED YET: only 7." in report.build(broken, EV, True)["first_question"]["verdict"]
    assert not looks.exists()                                                               # so none of these was a look
    assert ask()["verdict"] == ask()["verdict"] == "PASS"                                   # an exact repeat is a reproduction
    log = [json.loads(x) for x in looks.read_text().splitlines()]
    assert [(x["what"], x["first"], x["last"], x["days"]) for x in log] == [("first question", "2021-01-04", "2024-03-14", 804)] * 2
    assert ask(config={**config.load()["meta"], "fingerprint": "changed"})["verdict"] == "NOT INDEPENDENT: 2 earlier look(s) at this question"
    assert ask(790)["verdict"].startswith("NOT INDEPENDENT: 3")                             # nearly complete, but other days
    assert report.look(config.load()["meta"], NQ, ["2023-01-10"]) == []                     # the sealed days are counted on their own
    real = many(good)
    real["days"] = [d for d in real["days"] if cal.baseline_eligible(date.fromisoformat(d["day"]))[0]]      # shortened days are nobody's fault
    q = report.build(real, EV)["first_question"]
    assert q["covered"] == 1 and q["days"] == q["trades"] == 783


def test_other_markets_get_no_verdict_on_nq_numbers():
    v = {k: (lambda i: .5 + (i % 2) * .1) for k in ("B/reward", "B/large_trade", "B/absorption")}
    r = report.build(many(v, ins="ES"), EV, True)["splits"]["final"]["results"]
    assert r["B/reward"]["verdict"] == "PASS" and all(r[k]["verdict"].startswith("NOT TESTED") for k in ("B/large_trade", "C/absorption"))
    assert report.build(many(v), EV, True)["splits"]["final"]["results"]["B/large_trade"]["verdict"] == "PASS"


def test_a_later_reward_in_the_same_attempt_counts_as_kept(result, ev):
    """Deciding print by print, Reward can come a moment after Price. That attempt was not rejected by Reward."""
    from amtflow.signals import Opportunity
    day = result["days"][0]["day"]
    sig = lambda *on: {v: v in on for v in VARIATIONS}
    opp = lambda ts, contact, *on, level="VAH": Opportunity(level, 0, -1, contact, ts, "B", 0, 0, sig(*on))
    d = {"day": day, "opportunities": [opp(10, 5, "price"), opp(12, 5, "reward"), opp(50, 40, "price"), opp(52, 41, "reward", level="VAL")],
         "trades": [fake(day, 1, n=10), fake(day, -1, n=50)], "skips": {}, "tags": {"news": "none"}, "synthetic": True}
    q = report.build({**result, "days": [d], "excluded": []}, ev)["splits"]["development"]["reward_vs_price"]
    assert (q["kept"], q["rejected"]) == (1, 1)


def test_sensitivity_uses_development_days_only(tmp_path, monkeypatch):
    d = synthetic.days(6, seed=61, per_second=2, pull=0.0005)
    for t in d:
        t.save(tmp_path / f"{t.day}.npz")
    used = set()
    real = report.run_files
    monkeypatch.setattr(report, "run_files", lambda *a, only, **k: used.update(only) or real(*a, only=only, **k))
    r = report.experiments(tmp_path.glob("*.npz"), "NQ", stats.by_share([str(t.day) for t in d[1:]], EV))
    assert used == {str(t.day) for t in d[1:4]} and r["days"] == 3
    assert set(r["configs"]) == {"baseline"} | {f.stem for f in (config.DIR / "experiments").glob("*.toml")}
    assert r["configs"]["baseline"]
    assert "overnight" in r["no_result"]["overnight"] and "baseline" not in r["no_result"]                 # no silent hole: it says what is missing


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
