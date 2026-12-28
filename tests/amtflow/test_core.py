import dataclasses
import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from amtflow import calendar as cal
from amtflow import orderflow as of
from amtflow import profile, synthetic
from amtflow.config import BASELINE, DIR, instrument, load, read
from amtflow.tape import DataError, LockedDataError, check_lock, to_ticks, validate


def test_baseline_is_frozen():
    assert hashlib.sha256(read(BASELINE)).hexdigest() == \
        "ef476d3e15d9ee8ba587bc4ddc7389b29972a4d0b6fe8b39417cce82d7e7e4df", "the baseline changed: put experiments in their own file"


def test_judging_rules_and_switches_are_frozen():
    """Changing these after a result has been seen would be moving the goalposts. If one must change, say so in the journal."""
    pin = lambda name: hashlib.sha256(read(DIR / name)).hexdigest()[:16]
    assert {n: pin(n) for n in ("evaluation.toml", "options.toml", "instruments.toml", "forward.toml")} == {
        "evaluation.toml": "7324091295c7bdef", "options.toml": "391b54daa90184af", "instruments.toml": "fb567ce230a5d632",
        "forward.toml": "39da7f2e991794cb"}


def test_fingerprint_covers_everything_that_can_change_a_result(tmp_path, monkeypatch):
    import shutil

    from amtflow import config
    root = tmp_path / "amtflow"
    shutil.copytree(DIR.parent, root, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(config, "DIR", root / "config")
    monkeypatch.setattr(config, "__file__", str(root / "config.py"))
    raw = BASELINE.read_bytes()
    mark = lambda: config.fingerprint.__wrapped__(raw)
    seen = [mark()]
    assert seen[0] == load()["meta"]["fingerprint"]                     # same bytes, same mark, wherever the package lives
    for f in ("config/evaluation.toml", "config/options.toml", "config/instruments.toml", "config/events.csv", "signals.py",
              "execution/oms.py"):
        (root / f).write_text((root / f).read_text() + "\n")
        seen.append(mark())
    seen.append(config.fingerprint.__wrapped__(raw + b"#"))
    assert len(set(seen)) == len(seen)
    (root / "config" / "my-limits.toml").write_text("max_contracts = 1\n")                 # account limits change no result
    assert config.fingerprint.__wrapped__(raw + b"#") == seen[-1]


def test_a_windows_checkout_has_the_same_hashes(tmp_path):
    (tmp_path / "b.toml").write_bytes(BASELINE.read_bytes().replace(b"\n", b"\r\n"))
    assert load(tmp_path / "b.toml") == load()


def test_experiment_overrides_only_what_it_lists(tmp_path):
    p = tmp_path / "x.toml"
    p.write_text('[meta]\nparent="baseline"\nname="x"\n[exits]\ntime_exit_minutes=15\n')
    c = load(p)
    assert c["exits"]["time_exit_minutes"] == 15 and c["meta"]["changed"] == ["exits.time_exit_minutes"]
    assert c["confirm"] == load()["confirm"]
    p.write_text('[meta]\nparent="baseline"\n[exits]\ntypo=15\n')
    with pytest.raises(KeyError):
        load(p)


def test_calendar_christmas_2026():
    assert cal.is_early_close(date(2026, 12, 24)) and not cal.is_session(date(2026, 12, 25))
    assert cal.front_contract("NQ", date(2026, 12, 24)) == "NQH7"
    assert cal.front_contract("NQ", date(2026, 8, 24)) == "NQU6"
    assert not cal.baseline_eligible(date(2026, 12, 28))[0]          # previous session was shortened
    assert cal.next_eligible(date(2026, 12, 24)) == date(2026, 12, 29)
    s = cal.status(datetime(2026, 12, 24, 0, 28, tzinfo=ZoneInfo("America/New_York")))
    assert s["last_session"] == "2026-12-23" and not s["regular_hours_open"]


def test_calendar_dst_and_roll():
    assert cal.ns(date(2024, 7, 1), "09:30") % (24 * 3600 * 10**9) == 13.5 * 3600 * 10**9
    assert cal.ns(date(2024, 1, 2), "09:30") % (24 * 3600 * 10**9) == 14.5 * 3600 * 10**9
    assert not cal.baseline_eligible(date(2024, 3, 11))[0]           # Monday of expiry week
    assert not cal.is_session(date(2024, 3, 29)) and cal.is_session(date(2021, 12, 31))


def test_value_area_by_hand_and_ties():
    # rows 100..106: 5 10 20 30 20 10 5 = 100, POC 103; ties go down: 102, then 104 -> 70
    assert profile.value_area(100, np.array([5, 10, 20, 30, 20, 10, 5])) == (103, 104, 102)
    assert profile.value_area(0, np.array([7, 7]))[0] == 0           # POC tie -> lower price
    assert profile.value_area(0, np.array([1, 0, 0, 9])) == (3, 3, 3)
    assert profile.value_area(0, np.array([3, 0, 7, 0, 0]), 0.9) == (2, 2, 0)


def test_profile_refuses_bad_sessions():
    d = date(2023, 1, 9)
    t = synthetic.session(d)
    assert validate(t)["ok_signals"] and profile.levels(t).volume == t.t_sz.sum()
    cut = t.t_ts < cal.ns(d, "14:00")
    for k in ("t_ts", "t_px", "t_sz", "t_side"):
        setattr(t, k, getattr(t, k)[cut])
    with pytest.raises(DataError):
        profile.levels(t)
    assert not validate(synthetic.session(date(2023, 11, 24)))["ok_profile"]      # half day


def test_a_tape_with_wild_prints_wide_quotes_or_many_holes_is_refused():
    """One print far off the market once turned an 11-tick stop into one of 2,011 ticks, and nothing complained."""
    d, real = date(2023, 1, 9), lambda: dataclasses.replace(synthetic.session(date(2023, 1, 9)), synthetic=False)
    t = real()
    assert validate(t)["errors"] == validate(t)["warnings"] == [] and 0 < validate(t)["silent_share"] < .01
    k = int(np.searchsorted(t.t_ts, cal.ns(d, "11:00")))
    for off, bad in ((90, False), (2000, True), (-2000, True)):
        t = real()
        t.t_px[k] += off
        assert (validate(t)["errors"] == ["1 trades more than 100 ticks away from the quotes just before and after"]) == bad == (not validate(t)["ok_profile"])
    t = real()                                                          # a sweep: the quote follows a moment later, so this is a real trade
    i = int(np.searchsorted(t.q_ts, t.t_ts[k], "right"))
    t.t_px[k:] += 2000
    t.q_bid[i:] += 2000
    t.q_ask[i:] += 2000
    assert validate(t)["errors"] == []
    t = real()
    t.q_ask += 80
    assert validate(t)["errors"] == ["bid and ask are 81 ticks apart half of the time"] and validate(t)["ok_profile"] and not validate(t)["ok_signals"]
    for n, bad in ((4, False), (20, True)):                             # 20-second holes: 80 or 400 seconds of 23,400
        t = real()
        for x in range(n):
            a = cal.ns(d, "10:00") + x * 900 * 10**9
            for ts, names in (("t_ts", ("t_px", "t_sz", "t_side")), ("q_ts", ("q_bid", "q_ask"))):
                keep = (getattr(t, ts) < a) | (getattr(t, ts) >= a + 20 * 10**9)
                for f in (*names, ts):
                    setattr(t, f, getattr(t, f)[keep])
        v = validate(t)
        assert any("no data for" in e for e in v["errors"]) == bad == (not v["ok_profile"])


def test_ticks_and_lock():
    assert to_ticks(np.array([100.25]), 0.25)[0] == 401
    with pytest.raises(DataError):
        to_ticks(np.array([100.3]), 0.25)
    with pytest.raises(LockedDataError):
        check_lock(date(2025, 1, 1), False, "x")
    check_lock(date(2024, 12, 31), False, "x")
    with pytest.raises(KeyError):
        instrument("SPX")


def test_footprint_and_imbalance():
    f = of.footprint(*(np.array(v) for v in ([1, 2, 3, 4], [10, 11, 11, 10], [5, 7, 2, 1], [1, 1, -1, 0])), 0)
    assert (f.delta, f.row_delta(11), f.unknown, f.poc) == (10, 5, 1, 11)
    f = of.Footprint(0, 0, 0, 0, 0, {5: 30, 6: 40, 7: 50}, {4: 5, 5: 10, 6: 10}, 0)
    assert of.stacked_imbalances(f) == {"buy": [(5, 7)], "sell": []}


def test_running_delta():
    t = synthetic.session(date(2023, 3, 1), seed=3, per_second=1)
    want, total = [], 0
    for sz, side in zip(t.t_sz.tolist(), t.t_side.tolist()):
        total += sz * side
        want.append(total)
    assert of.cvd(t).tolist() == want


def test_aggregation_joins_one_sweep():
    ts, px, sz, sd = of.aggregate_aggressor(np.array([1, 1, 1, 2]), np.array([10, 11, 12, 12]),
                                            np.array([20, 15, 5, 1]), np.array([1, 1, 1, 1]))
    assert sz.tolist() == [40, 1] and px.tolist() == [12, 12]


def test_sides_without_meaning_are_refused():
    """A flag that means the resting side would turn every order-flow signal around in silence. The price moves give it away without any clock."""
    good = dataclasses.replace(synthetic.session(date(2023, 1, 9)), synthetic=False)
    v = validate(good)
    assert v["ok_signals"] and .15 < v["sides_against_moves"] < .25 and v["sides_against_quotes"] == 0
    turned = validate(dataclasses.replace(good, t_side=-good.t_side))
    assert turned["sides_against_moves"] == pytest.approx(1 - v["sides_against_moves"]) and turned["ok_profile"]       # the volume profile needs no sides
    assert not turned["ok_signals"] and turned["errors"] == ["80% of the price moves go against the side of their trade (sides reversed or without meaning)"]
    rng = np.random.default_rng(0)
    for wrong, ok in ((.2, True), (.5, False)):
        assert validate(dataclasses.replace(good, t_side=np.where(rng.random(len(good.t_ts)) < wrong, -1, 1) * good.t_side))["ok_signals"] == ok
    nobody = validate(dataclasses.replace(good, t_side=good.t_side * 0))
    assert nobody["errors"] == ["no aggressor side"] and nobody["sides_against_moves"] is nobody["sides_against_quotes"] is None


def test_quotes_a_little_out_of_step_are_only_a_warning():
    """Quotes and trades come as two streams. A few milliseconds between them would have refused good live days, and no signal reads a quote."""
    good = dataclasses.replace(synthetic.session(date(2023, 1, 9)), synthetic=False)
    for ms in (-100, 20):
        v = validate(dataclasses.replace(good, q_ts=good.q_ts + ms * 1_000_000))
        assert v["sides_against_quotes"] > .05 and v["ok_signals"] and any("out of step" in w for w in v["warnings"]), ms
