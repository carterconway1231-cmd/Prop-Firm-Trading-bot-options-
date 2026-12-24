"""Fixes from the 2026-12-24 review: dates that slip past the data lock, looks at the reserved years that were
never counted, and a gate that passed accounts which were never paid."""
import json
import re
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from propbot import __main__ as cli
from propbot import data as D
from propbot import research as R
from topstep_sim import report
from topstep_sim.engine import simulate
from topstep_sim.inputs import LockedDataError, ParametricInput, TradeLogInput
from topstep_sim.rules import make_config

ROOT = Path(__file__).resolve().parents[1]


# --- a date must show its full year ----------------------------------------------------------

def bars_csv(tmp_path, stamps):
    path = tmp_path / "MES.csv"
    path.write_text("timestamp,open,high,low,close,volume\n" + "".join(f"{s},10,11,9,10,5\n" for s in stamps))
    return path


NO_FULL_YEAR = ["26-11-12 08:30:00", "26-11-12", "261112", "12-Nov-26", "26-11-12 20:26:00",
                "26-11-12 2030", "26-11-12T2030", "261112 2030", "26-11-12 2012", "11/12/26 2024", "Nov 12 26 2024"]


@pytest.mark.parametrize("stamp", NO_FULL_YEAR)
def test_bars_without_a_four_digit_year_are_refused(tmp_path, stamp):
    """pandas reads '26-11-12' as 2012-11-26, so a 2026 bar passed the 2025-26 lock."""
    with pytest.raises(ValueError, match="four-digit year"):
        D.load_bars(bars_csv(tmp_path, [stamp]))


@pytest.mark.parametrize("stamp", NO_FULL_YEAR)
def test_trade_logs_without_a_four_digit_year_are_refused(stamp):
    with pytest.raises(ValueError, match="four-digit year"):
        TradeLogInput.from_frame(pd.DataFrame({"date": [stamp], "pnl": [100.0]}))


def test_one_bad_row_among_good_ones_is_named(tmp_path):
    with pytest.raises(ValueError, match="26-11-12"):
        D.load_bars(bars_csv(tmp_path, ["2024-11-11 08:30:00", "2024-11-12 08:30:00", "26-11-12 08:30:00"]))


@pytest.mark.parametrize("stamp,day", [("2024-11-12 08:30:00", "2024-11-12"), ("20241112", "2024-11-12"),
                                       ("11/12/2024 08:30", "2024-11-12"), ("2024-11-12T08:30:00", "2024-11-12"),
                                       ("20241112 083000", "2024-11-12"), ("2024/11/12 08:30", "2024-11-12"),
                                       ("12-Nov-2024 08:30", "2024-11-12"), ("Nov 12 2024 08:30", "2024-11-12"),
                                       ("2024-11-12 2030", "2024-11-12")])
def test_full_years_are_read_as_before(tmp_path, stamp, day):
    assert str(D.load_bars(bars_csv(tmp_path, [stamp])).index[0].date()) == day


def test_compact_dates_are_dates_and_not_nanoseconds(tmp_path):
    """The number 20261112 was read as 1970, so a 2026 log opened without --exam."""
    path = tmp_path / "log.csv"
    path.write_text("date,pnl\n20261112,100\n20261113,-50\n")
    with pytest.raises(LockedDataError):
        TradeLogInput.from_csv(path)
    assert len(TradeLogInput.from_csv(path, exam=True).days) == 2


def test_a_row_without_a_date_is_refused_and_not_dropped(tmp_path):
    with pytest.raises(ValueError, match="no date"):
        TradeLogInput.from_frame(pd.DataFrame({"date": ["2024-01-02", None], "pnl": [100.0, -900.0]}))
    with pytest.raises(ValueError, match="no date"):
        D.load_bars(bars_csv(tmp_path, ["2024-01-02 08:30:00", ""]))


# --- every look at a reserved year passes the first gate and is counted -----------------------

PARAMS = {"orb_minutes": 15, "stop_usd": 150.0, "target_usd": 200.0}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    for name in ("DATA", "RESULTS", "LOOKS"):
        monkeypatch.setattr(R, name, tmp_path / name.lower(), raising=False)
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(R, "_bars_cache", {})
    D.synthetic_bars("MES", start_year=2021, years=4, seed=3).to_csv(tmp_path / "data" / "MES.csv")
    proto = R.load_protocol()
    (tmp_path / "results" / "candidates.json").write_text(json.dumps(
        {"protocol": proto["_hash"], "end": "2024-12-31", "exam": False, "candidates": {"MES": [PARAMS]}}))
    return tmp_path


def lifecycle(splits, params=PARAMS):
    return cli.main(["lifecycle", "--market", "MES", "--splits", splits, "--paths", "5",
                     "--params", json.dumps(params)])


@pytest.mark.parametrize("split", ["holdout", "validation", "dev,holdout"])
def test_lifecycle_refuses_reserved_years_for_params_that_failed_the_first_gate(harness, split):
    with pytest.raises(SystemExit, match="did not pass the dev gate"):
        lifecycle(split, dict(PARAMS, orb_minutes=30))
    assert not list((harness / "looks").iterdir())


def test_lifecycle_counts_every_look_and_warns_on_the_next(harness, capsys):
    lifecycle("holdout")
    assert "before" not in capsys.readouterr().err
    lifecycle("validation,holdout")
    assert "holdout on MES has been run 1 time(s) before" in capsys.readouterr().err
    rows = (harness / "looks" / "access_log.csv").read_text().splitlines()[1:]
    assert [r.split(",")[1] for r in rows] == ["holdout", "validation", "holdout"]


def test_lifecycle_on_the_development_years_stays_free(harness):
    lifecycle("dev", dict(PARAMS, orb_minutes=30))
    assert not list((harness / "looks").iterdir())


def test_lifecycle_names_an_unknown_split(harness):
    with pytest.raises(SystemExit, match="unknown split"):
        lifecycle("dev,houldout")


def test_lifecycle_counts_a_split_named_twice_once(harness, capsys):
    """dev,dev merged the same trades twice, so the printed result came from doubled days."""
    lifecycle("dev")
    once = capsys.readouterr().out
    lifecycle("dev,dev")
    assert capsys.readouterr().out == once
    lifecycle("holdout,holdout")
    assert len((harness / "looks" / "access_log.csv").read_text().splitlines()) == 2      # the header and one look


@pytest.mark.parametrize("end", ["24-12-22", "12/22/24", "22 Dec 24"])
def test_the_end_date_needs_its_full_year_too(harness, end):
    """pandas reads '24-12-22' as 24 December 2022, which moves the years that count as reserved."""
    with pytest.raises(SystemExit, match="four-digit year"):
        cli.main(["lifecycle", "--market", "MES", "--params", json.dumps(PARAMS), "--paths", "5", "--end", end])


def test_looks_in_the_old_log_still_count(harness, capsys):
    (harness / "results" / "access_log.csv").write_text(
        'logged_at,split,protocol,market,params\n2026-12-01T00:00:00+00:00,holdout,abc,MES,"{}"\n')
    lifecycle("holdout")
    assert "holdout on MES has been run 1 time(s) before" in capsys.readouterr().err


def test_the_look_log_is_not_in_an_ignored_folder():
    """results/ is ignored by git, so the count of looks was lost with every fresh copy."""
    path = (R.LOOKS / "access_log.csv").relative_to(ROOT)
    assert subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=ROOT).returncode == 1


# --- the gate needs an answer, not a missing one ----------------------------------------------

def test_an_account_that_is_never_paid_does_not_pass():
    """Wins every time but trades about five times a year: it passes the Combine, then hardly ever gets a second
    payout. The breach rate is 0% only because nothing happened."""
    rare = ParametricInput(win_rate=1.0, avg_win=1500, avg_loss=100, trades_per_day=0.02, commission=0.0,
                           winner_mae_frac=0.0)
    s = simulate(rare, make_config(), n_paths=400)
    assert s["p_first_attempt_pass"] > 0.9 and s["p_breach_before_second_payout"] == 0
    assert s["p_open_before_second_payout"] > 0.9
    assert s["gate_pass"] is None
    line = report.gate_line(s)
    assert "n/a" in line and "PASS" not in line


def test_a_clear_fail_is_said_even_when_the_breach_rate_is_not_measured():
    bad = ParametricInput(win_rate=0.2, avg_win=100, avg_loss=500, trades_per_day=2.0)
    s = simulate(bad, make_config(payout_goal=1), n_paths=100)
    assert s["gate_pass"] is False
    line = report.gate_line(s)
    assert "FAIL" in line and "not measured" in line


def test_a_handful_of_paths_never_claims_zero_error():
    good = ParametricInput(win_rate=0.75, avg_win=400, avg_loss=250, trades_per_day=2.0)
    s = simulate(good, make_config(), n_paths=3)
    assert s["p_first_attempt_pass"] == 1.0 and s["p_first_attempt_pass_err"] > 0.5
    assert "Too close to call" in report.gate_line(s)


def test_a_blank_result_in_a_trade_log_is_refused():
    """It became NaN and wiped out the balance of that path, so a passing log printed FAIL."""
    log = pd.DataFrame({"date": ["2023-01-02", "2023-01-03", "2023-01-04"], "pnl": [400.0, None, 400.0]})
    with pytest.raises(ValueError, match="1 row.* pnl"):
        TradeLogInput.from_frame(log)


def test_a_good_strategy_still_passes_and_a_bad_one_still_fails():
    good = ParametricInput(win_rate=0.75, avg_win=400, avg_loss=250, trades_per_day=2.0)
    s = simulate(good, make_config(), n_paths=400)
    assert s["gate_pass"] is True and s["p_open_before_second_payout"] < 0.05
    bad = ParametricInput(win_rate=0.4, avg_win=300, avg_loss=350, trades_per_day=2.0)
    assert simulate(bad, make_config(), n_paths=400)["gate_pass"] is False


def test_the_report_shows_open_accounts_and_the_simulation_error():
    src = ParametricInput(win_rate=0.47, avg_win=1050, avg_loss=350, trades_per_day=0.85)
    cfg = make_config()
    s = simulate(src, cfg, n_paths=400)
    text = report.format_summary(s, src.describe(), cfg)
    assert "still open without a second payout" in text
    p = s["p_first_attempt_pass"]
    assert s["p_first_attempt_pass_err"] == pytest.approx(1.96 * (p * (1 - p) / 400) ** 0.5)
    assert "+/-" in report.gate_line(s)
    few, many = simulate(src, cfg, n_paths=100), simulate(src, cfg, n_paths=1600)
    assert many["p_first_attempt_pass_err"] < few["p_first_attempt_pass_err"] / 3


REAL = {"evaluation": {"placeholder": False}, "funded": {"placeholder": False}}


def test_propbot_verdict_needs_paid_or_failed_accounts():
    never_paid = {"eval_pass_rate": 0.9, "funded_breach_before_goal": 0.0, "funded_timeout_rate": 1.0}
    verdict, why = R.lifecycle_verdict(never_paid, REAL)
    assert verdict == "NOT-EVALUATED" and "still open" in why
    some_open = {"eval_pass_rate": 0.9, "funded_breach_before_goal": 0.1, "funded_timeout_rate": 0.1}
    assert R.lifecycle_verdict(some_open, REAL)[0] == "PASS"
    failed = {"eval_pass_rate": 0.9, "funded_breach_before_goal": 0.35, "funded_timeout_rate": 0.6}
    assert R.lifecycle_verdict(failed, REAL)[0] == "FAIL"


# --- nothing personal in the files -------------------------------------------------------------

def test_no_account_number_or_private_mail_address_in_the_repo():
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    hits = []
    for name in filter(None, names.split("\0")):
        path = ROOT / name
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", "ignore")
        if re.search(r"(?<![\w.])\d{9}(?![\w.])", text) or re.search(r"[\w.+-]+@(gmail|outlook|hotmail|icloud)\.com", text):
            hits.append(name)
    assert not hits
