import io
import json
from datetime import date

import pytest

from amtflow import __main__ as cli
from amtflow import config, live, observer, profile, synthetic
from amtflow.signals import Opportunity, candidates, run_tape
from amtflow.tape import DataError, LockedDataError

CFG = config.load()


def events(t, lag=3_000_000):
    ev = [dict(k="t", ts=a - lag, rx=a, px=b, sz=c, side=d) for a, b, c, d in
          zip(t.t_ts.tolist(), t.t_px.tolist(), t.t_sz.tolist(), t.t_side.tolist())]
    ev += [dict(k="q", ts=a - lag, rx=a, bid=b, ask=c) for a, b, c in zip(t.q_ts.tolist(), t.q_bid.tolist(), t.q_ask.tolist())]
    return sorted(ev, key=lambda e: (e["rx"], e["k"]))


@pytest.fixture(scope="module")
def two():
    return synthetic.days(2, seed=40, per_second=4, pull=0.0005)


def test_observer_collects_then_observes_and_equals_replay(two, tmp_path):
    store = live.LevelStore(tmp_path)
    a, b = two
    first = live.Observer(a.symbol, a.day, CFG, store)
    assert first.mode.startswith("collecting only")
    for e in events(a):
        assert first.on_event(e) == []
    r = first.finish()
    assert r["profile"] == "stored" and r["comparison"] is None and r["feed_latency_ms"]["median"] == 3.0

    second = live.Observer(b.symbol, b.day, CFG, store)
    assert second.mode == "observing"
    for e in events(b):
        second.on_event(e)
    r = second.finish()
    opps = run_tape(b, profile.levels(a), CFG)
    assert opps and r["opportunities"] == [o.to_dict() for o in opps]
    scores = observer.replay(b, opps, CFG)
    assert r["comparison"] == {s: observer.compare([x for x in scores if x.setup == s]) for s in "BAC"}
    fired = [o for o in opps if o.signals["price"]]
    assert sum(c["price_all"]["signals"] for c in r["comparison"].values()) == len(fired) - r["ambiguous"] > 0
    assert r["comparison"]["B"]["price_all"]["signals"] == sum(o.setup == "B" for o in fired) - r["ambiguous"]
    assert r["thresholds_calibrated"] and r["excluded"] == ""


def test_ambiguous_signals_are_counted_not_hidden():
    sc = observer.MidpointScorer(CFG)
    for amb in (True, False):
        sc.add(Opportunity("VAH", 0, -1, 0, 0, "B", 0, 0, {"price": True, "reward": True}, ambiguous=amb))
    assert (sc.ambiguous, len(sc.all)) == (1, 1)


def test_incomplete_session_is_not_stored(two, tmp_path):
    a = two[0]
    ob = live.Observer(a.symbol, a.day, CFG, live.LevelStore(tmp_path))
    ev = events(a)
    for e in ev[:20_000] + ev[24_000:]:                       # a dropped connection
        ob.on_event(e)
    r = ob.finish()
    assert r["profile"] == "" and not r["data"]["ok_profile"] and not list(tmp_path.iterdir())


def test_an_incomplete_session_gets_no_verdict(two, tmp_path):
    """The backtest leaves such a day out, so the forward test does too. The signals stay in the file."""
    a, b = two
    store = live.LevelStore(tmp_path)
    store.save(profile.levels(a))
    ob = live.Observer(b.symbol, b.day, CFG, store)
    ev = events(b)
    for e in ev[:20_000] + ev[24_000:]:
        ob.on_event(e)
    r = ob.finish()
    assert r["mode"] == "observing" and r["opportunities"] and r["comparison"] is None and "without a trade" in r["excluded"]


def test_store_refuses_substitutes(two, tmp_path):
    s = live.LevelStore(tmp_path)
    s.save(profile.levels(two[0]))
    with pytest.raises(FileExistsError):
        s.save(profile.levels(two[0]))
    with pytest.raises(DataError, match="do not substitute"):
        s.for_session(two[0].symbol, date(2023, 1, 12))       # older profile only
    with pytest.raises(DataError, match="shortened"):
        s.for_session("NQH7", date(2026, 12, 24))
    sym, day = two[0].symbol, two[0].day
    good = s.path(sym, day)
    assert s.for_session(sym, two[1].day) == profile.levels(two[0])
    s.path(sym, date(2023, 1, 11)).write_text(good.read_text())                    # a renamed file does not become another day
    with pytest.raises(DataError, match="does not hold"):
        s.for_session(sym, date(2023, 1, 12))
    d = json.loads(good.read_text())
    for bad in ({"symbol": "ESH3"}, {"vah": d["val"], "val": d["vah"]}, {"volume": 0}):
        good.write_text(json.dumps(d | bad))
        with pytest.raises(DataError, match="does not hold"):
            s.for_session(sym, two[1].day)


def test_research_candidates():
    c = CFG["confirm"]
    ask = lambda px, sz, side, ts=(0, 1, 2, 3), reward=True: candidates(px, sz, side, [int(t * 10**9) for t in ts], {"reward": reward}, c)
    assert ask([1000, 1003, 1000, 999], [1, 1, 5, 2], [1, 1, -1, 1])["reward_delta"]
    assert not ask([1000, 1003, 1000, 999], [1, 1, 5, 9], [1, 1, -1, 1])["reward_delta"]
    assert not any(ask([1003, 1000], [1, 9], [1, 0], (0, 1)).values())            # unknown aggressor
    # Buying of 9, 5, 2 in the three 2-second windows that end at the first high (t = 6 s).
    px, side, ts = [1000, 1001, 1003, 1000], [1, 1, 1, -1], (0.5, 3, 6, 7)
    assert ask(px, [9, 5, 2, 4], side, ts)["time_exhaustion"]
    assert not ask(px, [9, 5, 5, 4], side, ts)["time_exhaustion"]                 # not strictly falling
    assert not ask(px, [9, 5, 2, 4], side, (0.5, 1, 6, 7))["time_exhaustion"]     # an empty window
    assert not ask(px, [9, 5, 2, 4], side, ts, False)["time_exhaustion"]          # no reward


def test_every_experiment_changes_one_thing():
    files = list((config.DIR / "experiments").glob("*.toml"))
    assert len(files) >= 8
    for f in files:
        c = config.load(f)
        assert len({k.split(".")[0] for k in c["meta"]["changed"]}) == 1 and c["meta"]["name"] == f.stem


def test_cli_backtest_on_synthetic(tmp_path, capsys):
    out, log = tmp_path / "r.json", tmp_path / "t.csv"
    assert cli.main(["backtest", "synthetic", "--out", str(out), "--topstep-csv", str(log), "--prop-paths", "20"]) == 0
    r = json.loads(out.read_text())
    assert r["synthetic"] and r["days"] > 20 and set(r["splits"]) == {"development", "validation", "final"}
    assert "sealed" in r["splits"]["final"] and "results" not in r["splits"]["final"]
    assert set(r["prop"]) == set(r["breakdown"]) and r["prop"]["B/price"]["gate"] == "FAIL"
    from topstep_sim.__main__ import main as topstep                # the export really runs in the prop simulator
    topstep(["tradelog", str(log), "--paths", "50", "--json", str(tmp_path / "s.json")])
    assert json.loads((tmp_path / "s.json").read_text())["n_paths"] == 50
    capsys.readouterr()
    assert cli.main(["backtest", "synthetic", "--final"]) == 0
    v = json.loads(capsys.readouterr().out)["splits"]["final"]["results"]
    assert v and all(x["verdict"].startswith("INCONCLUSIVE") for x in v.values())


def test_cli_status_and_observe(two, tmp_path, monkeypatch, capsys):
    assert cli.main(["status"]) == 0
    a = two[0]
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join(json.dumps(e) for e in events(a))))
    assert cli.main(["observe", a.symbol, str(a.day), str(tmp_path)]) == 0
    assert (tmp_path / f"{a.symbol}_{a.day}.json").exists()


def test_looking_back_with_the_observer_obeys_the_locks(tmp_path, monkeypatch, looks):
    """The observer prints what price did after each signal, so a recorded day is a look at results. Today's session is not."""
    from datetime import datetime, timezone
    go = lambda day, *more: (monkeypatch.setattr("sys.stdin", io.StringIO("")), cli.main(["observe", "NQH7", day, str(tmp_path / "s"), *more]))[1]
    with pytest.raises(LockedDataError):
        go("2026-08-24")
    with pytest.raises(DataError, match="sealed"):
        go("2026-08-24", "--exam")
    with pytest.raises(DataError, match="sealed"):
        go("2024-06-03")
    assert not looks.exists()
    assert go("2024-06-03", "--final") == 0 and len(looks.read_text().splitlines()) == 1

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 30, 2, tzinfo=timezone.utc).astimezone(tz)       # still the 29th in New York
    monkeypatch.setattr(cli, "datetime", Clock)
    assert go("2026-12-29") == 0 and len(looks.read_text().splitlines()) == 1
    with pytest.raises(LockedDataError):
        go("2026-12-30")


def test_selectivity_takes_a_configuration(two, tmp_path, capsys):
    p = tmp_path / "a.npz"
    two[0].save(p)
    count = lambda *more: (cli.main(["selectivity", str(p), *more]), json.loads(capsys.readouterr().out)["a.npz"]["hits"])[1]
    a, b = count(), count("--config", str(config.DIR / "experiments" / "response_12.toml"))
    assert b["price"] < a["price"]
