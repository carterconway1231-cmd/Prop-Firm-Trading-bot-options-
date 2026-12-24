import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from amtflow import calendar as cal
from amtflow import orderflow as of
from amtflow import profile, synthetic
from amtflow.config import BASELINE, instrument, load
from amtflow.tape import DataError, LockedDataError, check_lock, to_ticks, validate


def test_baseline_is_frozen():
    assert hashlib.sha256(BASELINE.read_bytes()).hexdigest() == \
        "d20f77273b7f3ec70a5712a54f967369fe8ddaf5fae71a03e22f968bb0119f41", "the baseline changed: put experiments in their own file"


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


def test_aggregation_joins_one_sweep():
    ts, px, sz, sd = of.aggregate_aggressor(np.array([1, 1, 1, 2]), np.array([10, 11, 12, 12]),
                                            np.array([20, 15, 5, 1]), np.array([1, 1, 1, 1]))
    assert sz.tolist() == [40, 1] and px.tolist() == [12, 12]
