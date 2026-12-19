"""Per-market prop gate (Carter 2026-12-07), placeholder firm rules, and the 2025-26 data lock."""
import json

import pandas as pd
import pytest

from propbot import __main__ as cli
from propbot import data as D
from propbot import research as R


def row(mkt, tf, t=2.5, mean=10.0, share=0.2):
    return {"instrument": mkt, "timeframe": tf, "t_stat": t, "mean_daily": mean, "top1pct_share": share}


GATE = dict(min_t=1.5, max_share=0.5, all_positive=True, min_timeframes=2)


# --- per-market gate -------------------------------------------------------------------------

def test_single_market_can_pass_alone():
    out = R.gate([row("MES", 1), row("MES", 5)], **GATE)
    assert out == {"MES": (True, [])}


def test_markets_judged_separately():
    rows = [row("MES", 1), row("MES", 5), row("MNQ", 1, t=0.3), row("MNQ", 5, mean=-1.0)]
    out = R.gate(rows, **GATE)
    assert out["MES"][0] is True
    assert out["MNQ"][0] is False
    assert any("MNQ/1m t" in w for w in out["MNQ"][1])
    assert any("MNQ/5m mean" in w for w in out["MNQ"][1])


def test_each_market_still_needs_two_timeframes():
    ok, why = R.gate([row("MES", 5)], **GATE)["MES"]
    assert not ok and "at least 2 timeframes" in why[0]


def test_every_timeframe_on_the_market_must_clear():
    ok, why = R.gate([row("MES", 1), row("MES", 5, share=0.6)], **GATE)["MES"]
    assert not ok and why == ["MES/5m top-1% share 0.60 >= 0.5"]


def test_t_must_be_strictly_above_bar():
    assert R.gate([row("MES", 1, t=1.5), row("MES", 5)], **GATE)["MES"][0] is False


def test_protocol_has_no_two_market_rule_and_per_market_timeframes():
    proto = R.load_protocol()
    assert proto["gate"]["min_timeframes_per_market"] == 2


# --- placeholder firm rules ------------------------------------------------------------------

GOOD = {"eval_pass_rate": 0.9, "funded_breach_before_goal": 0.1}
BAD = {"eval_pass_rate": 0.5, "funded_breach_before_goal": 0.1}


def firm(ev_ph, fu_ph):
    return {"evaluation": {"placeholder": ev_ph}, "funded": {"placeholder": fu_ph}}


def test_shipped_firm_rules_are_marked_placeholder():
    proto = R.load_protocol()
    assert proto["firm"]["evaluation"]["placeholder"] is True
    assert proto["firm"]["funded"]["placeholder"] is True
    assert R.lifecycle_verdict(GOOD, proto["firm"])[0] == "NOT-EVALUATED"


@pytest.mark.parametrize("ev,fu", [(True, False), (False, True), (True, True)])
def test_any_placeholder_section_means_not_evaluated_even_if_numbers_pass(ev, fu):
    verdict, why = R.lifecycle_verdict(GOOD, firm(ev, fu))
    assert verdict == "NOT-EVALUATED" and "placeholder" in why


def test_missing_flag_counts_as_placeholder():
    assert R.lifecycle_verdict(GOOD, {"evaluation": {}, "funded": {"placeholder": False}})[0] == "NOT-EVALUATED"


def test_real_rules_give_pass_or_fail():
    assert R.lifecycle_verdict(GOOD, firm(False, False))[0] == "PASS"
    assert R.lifecycle_verdict(BAD, firm(False, False))[0] == "FAIL"


# --- 2025-26 lock ----------------------------------------------------------------------------

def frame(days):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    return pd.DataFrame({"close": range(len(idx))}, index=idx)


def test_default_end_is_2024_12_31_by_date():
    df = frame(["2024-12-31 08:30", "2024-12-31 14:59", "2025-01-02 08:30", "2026-03-02 09:00"])
    out = D.apply_lock(df)
    assert list(out.index.date.astype(str)) == ["2024-12-31", "2024-12-31"]


def test_end_inside_lock_refused_without_exam():
    with pytest.raises(D.LockedDataError):
        D.apply_lock(frame(["2024-06-03"]), "2025-01-01")


def test_earlier_end_allowed():
    df = frame(["2023-12-29", "2024-01-02"])
    assert len(D.apply_lock(df, "2023-12-31")) == 1


def test_exam_opt_in_reads_everything():
    df = frame(["2024-12-31", "2025-06-02", "2026-11-02"])
    assert len(D.apply_lock(df, allow_locked=True)) == 3
    assert len(D.apply_lock(df, "2025-12-31", allow_locked=True)) == 2


def test_tz_aware_index_uses_dates():
    idx = pd.DatetimeIndex(["2024-12-31 14:00", "2025-01-02 08:30"]).tz_localize("America/Chicago")
    assert len(D.apply_lock(pd.DataFrame({"close": [1, 2]}, index=idx))) == 1


def test_cli_rejects_locked_end_without_exam():
    with pytest.raises(SystemExit, match="locked exam years"):
        cli.main(["grid", "--end", "2025-03-01"])


def test_tz_aware_end_is_compared_by_date():
    with pytest.raises(D.LockedDataError):
        D.apply_lock(frame(["2024-06-03"]), "2025-01-01T00:00-06:00")
    assert len(D.apply_lock(frame(["2024-12-31", "2025-01-02"]), "2024-12-31T23:00-06:00",
                            allow_locked=True)) == 1


def test_cli_rejects_bad_end_date_cleanly():
    with pytest.raises(SystemExit, match="not a date"):
        cli.main(["grid", "--end", "not-a-date"])


def test_harness_bars_stop_at_2024_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "DATA", tmp_path)
    monkeypatch.setattr(R, "_bars_cache", {})
    D.synthetic_bars("MES", start_year=2021, years=6, seed=3).to_csv(tmp_path / "MES.csv")
    proto = R.load_protocol()
    years = {s: sorted(set(R.bars(proto, "MES", 5, s).index.year)) for s in ("dev", "validation", "holdout")}
    assert years == {"dev": [2021, 2022], "validation": [2023], "holdout": [2024]}
    exam = dict(proto, _exam=True)
    assert sorted(set(R.bars(exam, "MES", 5, "holdout").index.year)) == [2026]


# --- candidates are per market ---------------------------------------------------------------

def test_locked_run_requires_candidate_on_that_market(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RESULTS", tmp_path)
    proto = R.load_protocol()
    params = {"orb_minutes": 15, "stop_usd": 150.0, "target_usd": 200.0}
    (tmp_path / "candidates.json").write_text(json.dumps(
        {"protocol": proto["_hash"], "end": "2024-12-31", "exam": False,
         "candidates": {"MES": [params], "MNQ": []}}))
    with pytest.raises(SystemExit, match="No candidate passed the development gate on MNQ"):
        R.locked_run(proto, "validation", "MNQ")
    with pytest.raises(SystemExit, match="did not pass the dev gate on MNQ"):
        R.locked_run(proto, "validation", "MNQ", params)


def test_locked_run_refuses_different_data_window(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RESULTS", tmp_path)
    proto = R.load_protocol()
    params = {"orb_minutes": 15, "stop_usd": 150.0, "target_usd": 200.0}
    (tmp_path / "candidates.json").write_text(json.dumps(
        {"protocol": proto["_hash"], "end": "2024-12-31", "exam": False, "candidates": {"MES": [params]}}))
    with pytest.raises(SystemExit, match="data window"):
        R.locked_run(dict(proto, _exam=True), "validation", "MES", params)


def test_old_candidates_format_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RESULTS", tmp_path)
    (tmp_path / "candidates.json").write_text(json.dumps({"protocol": "x", "candidates": []}))
    with pytest.raises(SystemExit, match="before the per-market gate"):
        R.load_candidates()
