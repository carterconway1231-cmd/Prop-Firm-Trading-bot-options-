import io
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from amtflow import __main__ as cli
from amtflow import calendar as cal
from amtflow import config, live, observer, profile, synthetic
from amtflow.execution.adapters import PaperExchange
from amtflow.execution.autopilot import Autopilot, replay
from amtflow.execution.journal import Journal
from amtflow.execution.oms import OrderManager
from amtflow.report import FAMILY
from amtflow.risk import AccountLimits, RiskEngine
from amtflow.signals import Opportunity, candidates, run_tape
from amtflow.tape import DataError, LockedDataError, Tape

CFG, NQ = config.load(), config.instrument("NQ")


def events(t, lag=3_000_000):
    ev = [dict(c=t.symbol, k="t", ts=a - lag, rx=a, px=b, sz=c, side=d) for a, b, c, d in
          zip(t.t_ts.tolist(), t.t_px.tolist(), t.t_sz.tolist(), t.t_side.tolist())]
    ev += [dict(c=t.symbol, k="q", ts=a - lag, rx=a, bid=b, ask=c) for a, b, c in zip(t.q_ts.tolist(), t.q_bid.tolist(), t.q_ask.tolist())]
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
    assert opps and [{**o, "unsure": False} for o in r["opportunities"]] == [o.to_dict() for o in opps]
    heard = [o for o, seen in zip(opps, r["opportunities"]) if not seen["unsure"]]       # made-up feeds pause for up to 3 seconds
    scores = observer.replay(b, heard, CFG)
    assert r["comparison"] == {s: observer.compare([x for x in scores if x.setup == s]) for s in "BAC"}
    assert [(s["decision_ts"], s["move_ticks"], s["status"]) for s in r["scores"]] == [(s.decision_ts, s.move_ticks, s.status) for s in scores]
    assert r["after_silence"] == sum(o.signals["price"] and not o.ambiguous for o in opps) - len(scores)
    fired = [o for o in heard if o.signals["price"]]
    assert sum(c["price_all"]["signals"] for c in r["comparison"].values()) == len(fired) - r["ambiguous"] > 0
    assert r["comparison"]["B"]["price_all"]["signals"] == sum(o.setup == "B" for o in fired) - r["ambiguous"]
    assert r["thresholds_calibrated"] and r["excluded"] == ""


@pytest.mark.parametrize("early, length", [(0, 20), (3.8, 5.3)])
def test_the_observer_doubts_what_the_loop_refuses(two, tmp_path, early, length):
    """Both must know the same silences, or the forward test would score signals that the loop never trades. The short one straddles the end of
    the minute: the feed is back 1.5 seconds later, but nobody saw the last seconds before the decision."""
    a, b = two
    late = [o.decision_ts for o in run_tape(b, profile.levels(a), CFG) if o.setup == "B" and o.signals["price"] and not o.ambiguous]
    holes = np.r_[np.random.default_rng(5).integers(b.t_ts[0], b.t_ts[-1], 60), np.array(late) - int(early * 1e9)]     # one starts right after a signal: that one is good
    keep = lambda ts: ~((ts[:, None] >= holes) & (ts[:, None] < holes + int(length * 1e9))).any(1)
    t, q = keep(b.t_ts), keep(b.q_ts)
    c = Tape(b.symbol, b.day, b.t_ts[t], b.t_px[t], b.t_sz[t], b.t_side[t], b.q_ts[q], b.q_bid[q], b.q_ask[q], synthetic=True)
    ex = PaperExchange(CFG, NQ)
    lim = AccountLimits(max_loss_per_trade=1e6, max_daily_loss=1e6, max_contracts=1, starting_balance=1e7, trailing_drawdown=1e6, max_consecutive_losses=99)
    m = OrderManager(RiskEngine(lim), Journal(tmp_path / "j"), ex, symbol=c.symbol, ins=NQ)
    pilot = Autopilot(c.day, profile.levels(a), CFG, NQ, m, "B", "price")
    replay(c, pilot, ex)
    store = live.LevelStore(tmp_path / "s")
    store.save(profile.levels(a))
    ob = live.Observer(c.symbol, c.day, CFG, store)
    for e in events(c, 0):
        ob.on_event(e)
    r = ob.finish()
    mine = [o for o in r["opportunities"] if o["setup"] == "B" and o["signals"]["price"] and not o["ambiguous"]]
    refused = {ts for ts, why in pilot.log if "silent" in why}
    scored = {s["decision_ts"] for s in r["scores"] if s["setup"] == "B"}
    assert refused and {o["decision_ts"] for o in mine} - scored == refused and r["after_silence"] >= len(refused)
    assert bool(set(late) & scored) == (early == 0)
    assert r["comparison"] is None and "no data for" in r["excluded"] and r["profile"] == ""            # 5% of the day is missing


def forward_day(day, moves, setup="B", **more):
    """One saved observer file: `moves` are (60-second move in ticks, kept by Reward or None when a side was unknown)."""
    return {"day": str(day), "symbol": "NQH7", "fingerprint": "x", "comparison": {}, "scores": [
        {"decision_ts": i, "side": -1, "setup": setup, "status": "scored", "move_ticks": m, "signals": {"price": True, "reward": k}, "judged": k is not None}
        for i, (m, k) in enumerate(moves)], **more}


def test_the_forward_test_is_judged_once():
    from datetime import timedelta
    rule, ev, d0 = {**config.forward(), "min_signals": 60, "min_days": 20, "min_each": 20}, config.evaluation(), date(2027, 1, 4)
    ev = {**ev, "criteria": {**ev["criteria"], "bootstrap_paths": 2000}}
    good = [forward_day(d0 + timedelta(i), [(9 + i % 3, True), (8 + i % 2, True), (-6 - i % 4, False)]) for i in range(20)]
    go = lambda days: observer.pool(days, rule, ev)
    r = go(good[:19])
    assert r["verdict"].startswith("TOO EARLY: 57 of 60 signals on 19 of 20 days")
    r = go(good)
    assert r["verdict"].startswith("price moved the expected way") and (r["signals"], r["days"], r["last_day"]) == (60, 20, "2027-01-23")
    x = r["reward_vs_price"]
    assert (x["kept"], x["rejected"]) == (40, 20) and x["note"] == "the filter removes losing signals; the kept signals did better"
    assert x["kept_ticks"] == pytest.approx(9.2, abs=.1) and x["rejected_ticks"] == pytest.approx(-7.5)
    y = go([forward_day(d0 + timedelta(i), [(9, True), (8, True), (-7, False), (99, None)]) for i in range(20)])            # what Reward could not judge is not rejected
    assert y["signals"] == 80 and (y["reward_vs_price"]["kept"], y["reward_vs_price"]["rejected"], y["reward_vs_price"]["rejected_ticks"]) == (40, 20, -7)
    later = [forward_day(d0 + timedelta(40 + i), [(-500, True)]) for i in range(30)]
    assert go(good + later)["verdict"] == r["verdict"] and go(later[::-1] + good[::-1])["move_ticks"] == r["move_ticks"]      # later days change nothing
    few = go([forward_day(d0 + timedelta(i), [(5, True)] * 9) for i in range(19)])                          # many signals on too few days
    assert few["verdict"].startswith("TOO EARLY: 171 of 60 signals on 19 of 20 days")
    same = go([forward_day(d0 + timedelta(i), [(9 - i % 5, True)] * 3) for i in range(20)])["reward_vs_price"]
    assert same["rejected"] == 0 and "no evidence" in same["note"]
    broken = forward_day(d0 - timedelta(1), [(-900, True)], comparison=None)                                # an unusable session is counted, never scored
    r2 = go([broken, *good])
    assert (r2["sessions"], r2["usable"]) == (21, 20) and r2["move_ticks"] == r["move_ticks"]
    other = [forward_day(d0 + timedelta(60), [(700, True)], setup="A")]
    assert go(good[:5] + other)["signals"] == 15 and go(other)["verdict"].startswith("NOT STARTED")
    for bad in ([good[0], good[0]], [good[0], {**good[1], "fingerprint": "y"}], [{**good[0], "symbol": "ESH7"}]):
        with pytest.raises(DataError):
            go(bad)


def test_ambiguous_signals_are_counted_not_hidden():
    sc = observer.MidpointScorer(CFG)
    for amb in (True, False):
        sc.add(Opportunity("VAH", 0, -1, 0, 0, "B", 0, 0, {"price": True, "reward": True}, ambiguous=amb))
    assert (sc.ambiguous, len(sc.all)) == (1, 1)


def test_a_signal_without_a_known_side_is_not_called_rejected():
    sc = observer.MidpointScorer(CFG)
    for reward, known in ((True, True), (False, True), (False, False)):
        sc.add(Opportunity("VAH", 0, -1, 0, 0, "B", 0, 0, {"price": True, "reward": reward}, of_valid=known))
    r = observer.compare(sc.all)
    assert [r[k]["signals"] for k in ("price_all", "reward_retained", "reward_rejected")] == [3, 1, 1]


def test_another_contract_is_refused(two, tmp_path):
    """MNQ has the ticks and nearly the prices of NQ, so no check of the data could tell them apart."""
    a = two[0]
    ob, e = live.Observer(a.symbol, a.day, CFG, live.LevelStore(tmp_path)), events(a)[0]
    for bad in ({**e, "c": "M" + a.symbol}, {k: v for k, v in e.items() if k != "c"}):
        with pytest.raises(DataError, match=f"this is the day of {a.symbol}"):
            ob.on_event(bad)
    assert ob.trades == ob.quotes == []


def test_a_late_feed_or_a_wrong_clock_is_not_a_live_day(two, tmp_path):
    """A feed that runs 15 minutes late is perfect in every other way. Its tape is not kept, because it could not tell."""
    a = two[0]
    ev = events(a, 0)

    def day(name, delay):                                       # seconds, by the place in the session from 0 to 1. A quote may have no exchange time
        ob = live.Observer(a.symbol, a.day, CFG, live.LevelStore(tmp_path / name))
        for i, e in enumerate(ev):
            ob.on_event({**e, "ts": e["rx"] - int(delay(i / len(ev)) * 10**9)} if e["k"] == "t" else e)
        return ob.finish(str(tmp_path / f"{name}.npz")), (tmp_path / f"{name}.npz").exists()
    r, kept = day("late", lambda x: 900)
    assert not r["data"]["ok_profile"] and "100% of the trades came more than 5 seconds away" in r["excluded"] and r["profile"] == "" and not kept
    assert r["feed_latency_ms"]["median"] == 900_000
    r, kept = day("set_back", lambda x: -90 if x > .97 else .1)                                  # the clock, shortly before the end
    assert "3% of the trades" in r["excluded"] and r["profile"] == "" and not kept
    r, kept = day("one_stall", lambda x: 25 if .5 < x < .505 else 3)
    assert r["profile"] == "stored" and kept and r["feed_latency_ms"] == {"median": 3000, "p99": 3000}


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
    assert v and all(x["verdict"].startswith("INCONCLUSIVE" if k in FAMILY else "NOT JUDGED") for k, x in v.items())


def test_cli_status_and_observe(two, tmp_path, monkeypatch, capsys):
    """The report of the day is written when the session ends, even if the feed goes on, and also after Ctrl-C."""
    assert cli.main(["status"]) == 0
    a = two[0]
    lines, close = [json.dumps(e) for e in events(a)], cal.ns(a.day, "16:00")

    def feed(upto, then):
        yield from lines[:upto]
        yield then()
        raise AssertionError("read on after the end")

    def stopped():
        raise KeyboardInterrupt
    go = lambda store, *more: cli.main(["observe", a.symbol, str(a.day), str(tmp_path / store), "--out", str(tmp_path / "new" / f"{store}.json"), *more])
    saved = lambda store: json.loads((tmp_path / "new" / f"{store}.json").read_text())
    monkeypatch.setattr("sys.stdin", feed(None, lambda: json.dumps(dict(k="q", ts=close, rx=close, bid=1, ask=2))))
    kept = str(tmp_path / "folder" / "t.npz")
    assert go("s", "--tape", kept) == 0
    assert (tmp_path / "s" / f"{a.symbol}_{a.day}.json").exists() and saved("s")["profile"] == "stored" and saved("s")["data"]["silent_share"] < .01
    t = Tape.read(kept)
    assert all((getattr(t, f) == getattr(a, f)).all() for f in ("t_ts", "t_px", "t_sz", "t_side", "q_ts", "q_bid", "q_ask")) and not t.synthetic
    for name in (kept, kept[:-4]):                              # numpy adds .npz itself, and would have written over the first file
        with pytest.raises(DataError, match="a new .npz file"):
            go("s", "--tape", name)
    monkeypatch.setattr("sys.stdin", feed(60_000, stopped))
    assert go("c") == 0 and saved("c")["profile"] == "" and "without a trade" in saved("c")["excluded"]


def test_a_day_without_data_leaves_nothing_behind(two, tmp_path, monkeypatch, capsys):
    """After a mistyped key the same command has to work, and `--tape` never writes over a file."""
    a = two[0]
    go = lambda ev: (monkeypatch.setattr("sys.stdin", map(json.dumps, ev)),
                     cli.main(["observe", a.symbol, str(a.day), str(tmp_path / "s"), "--out", str(tmp_path / "r.json"), "--tape", str(tmp_path / "t.npz")]))[1]
    early = cal.ns(a.day, "09:00")
    for ev in ([], [dict(c=a.symbol, k="q", ts=early, rx=early, bid=1, ask=2)]):
        with pytest.raises(DataError, match="nothing was written"):
            go(ev)
        assert ("collecting only" in capsys.readouterr().err) == bool(ev)                # it does not talk while the feed asks for the key
    assert not [f for f in tmp_path.rglob("*") if f.is_file()]
    assert go(events(a)) == 0 and (tmp_path / "t.npz").exists() and (tmp_path / "r.json").exists()


def test_a_refusal_is_one_plain_line(tmp_path):
    p = subprocess.run([sys.executable, "-m", "amtflow", "observe", "NQH7", "2026-08-24", str(tmp_path)], input="", capture_output=True, text=True,
                       cwd=Path(__file__).parents[2])
    assert p.returncode == 1 and p.stderr.startswith("amtflow: ") and p.stderr.count("\n") == 1 and p.stdout == ""


def test_a_kept_day_can_be_run_again(two, tmp_path, monkeypatch, capsys):
    """The forward test takes months. After a program update all its days have to go through the new version."""
    a, b = two
    old, new = tmp_path / "old", tmp_path / "new"
    for t in two:
        monkeypatch.setattr("sys.stdin", (json.dumps(e) for e in events(t)))
        assert cli.main(["observe", t.symbol, str(t.day), str(old), "--out", f"{old}/{t.day}.txt", "--tape", f"{old}/{t.day}.npz"]) == 0
    monkeypatch.setattr("sys.stdin", None)
    again = lambda day, tape, *more: cli.main(["observe", a.symbol, str(day), str(new), "--out", f"{new}/{day}.txt", "--replay", f"{old}/{tape}.npz", *more])
    assert again(a.day, a.day) == again(b.day, b.day) == 0
    first, second = (json.loads((x / f"{b.day}.txt").read_text()) for x in (old, new))
    assert first["scores"] and first.pop("feed_latency_ms")["median"] == 3 and second.pop("feed_latency_ms")["median"] == 0 and first == second
    with pytest.raises(DataError, match=f"holds {a.symbol} on {b.day}"):
        again(a.day, b.day)
    first["fingerprint"] = "older"
    with pytest.raises(DataError, match="observe --replay"):
        observer.pool([first, {**second, "day": str(a.day)}], config.forward(), config.evaluation())


def test_cli_small_things(two, tmp_path, capsys):
    a = two[0]
    a.save(tmp_path / "a.npz"), two[1].save(tmp_path / "b.npz")
    out = lambda *args: (cli.main([str(x) for x in args]), json.loads(capsys.readouterr().out))[1]
    assert set(out("validate", tmp_path / "*.npz")) == {"a.npz", "b.npz"}                    # Windows leaves the pattern to the program
    lv = out("levels", tmp_path / "a.npz")["a.npz"]
    assert lv["price"]["poc"] == lv["in_ticks"]["poc"] / 4 == profile.levels(a).poc / 4
    for i in range(2):
        (tmp_path / f"day{i}.json").write_text(json.dumps(forward_day(date(2027, 1, 4 + i), [(5, True)])))
    r = out("forward", tmp_path / "day*.json", "--out", tmp_path / "f.json")
    assert r["verdict"].startswith("TOO EARLY: 2 of 300 signals on 2 of 100 days") and json.loads((tmp_path / "f.json").read_text()) == r


def test_looking_back_with_the_observer_obeys_the_locks(tmp_path, monkeypatch, looks):
    """The observer prints what price did after each signal, so a recorded day is a look at results. Today's session is not."""
    from datetime import datetime, timezone
    line = lambda t: json.dumps(dict(c="NQH7", k="q", ts=t, rx=t, bid=1, ask=2))
    go = lambda day, *more: (monkeypatch.setattr("sys.stdin", io.StringIO(line(cal.ns(date.fromisoformat(day), "10:00")))),
                             cli.main(["observe", "NQH7", day, str(tmp_path / "s"), *more]))[1]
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
