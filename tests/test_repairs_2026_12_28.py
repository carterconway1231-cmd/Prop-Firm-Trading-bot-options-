"""One test per fault repaired on 2026-12-28. Dates are 2015 or 2023: outside the 2025-26 lock."""
import json

import pandas as pd
import pytest

from propbot import __main__ as cli
from propbot import data as D
from propbot import research as R
from test_audit_2026_12_24 import PARAMS, harness  # noqa: F401  (fixture)

from topstep_sim.__main__ import main
from topstep_sim.inputs import TradeLogInput
from topstep_sim.rules import ASSUMPTIONS


def write_log(path, pnls, start="2015-01-05"):
    pd.DataFrame({"date": pd.bdate_range(start, periods=len(pnls)).strftime("%Y-%m-%d"), "pnl": pnls}
                 ).to_csv(path, index=False)
    return str(path)


def run_json(tmp_path, *argv):
    out = tmp_path / "s.json"
    main([*argv, "--json", str(out)])
    return json.loads(out.read_text())


def drop_input(s):
    return {k: v for k, v in s.items() if k != "input"}


# --- --contracts sizes a trade log ------------------------------------------------------------

def test_contracts_multiplies_the_trade_log(tmp_path):
    pnls = [700.0 if i % 2 else -450.0 for i in range(40)]
    one = write_log(tmp_path / "one.csv", pnls)
    three = write_log(tmp_path / "three.csv", [3 * p for p in pnls])
    sized = run_json(tmp_path, "tradelog", one, "--contracts", "3", "--paths", "100")
    by_hand = run_json(tmp_path, "tradelog", three, "--log-contracts", "3", "--paths", "100")
    assert drop_input(sized) == drop_input(by_hand)
    assert sized != run_json(tmp_path, "tradelog", one, "--paths", "100")


def test_gross_commission_uses_the_lot_size_of_the_log(tmp_path, capsys):
    from topstep_sim.__main__ import build_parser, tradelog_input
    f = write_log(tmp_path / "log.csv", [100.0, -100.0])
    a = build_parser().parse_args(["tradelog", f, "--gross", "--commission", "4", "--log-contracts", "2"])
    log = tradelog_input(a, f)
    assert log.contracts == 2                       # no --contracts: the size the log was traded at
    assert log.days[0][0][0] == pytest.approx(92.0)
    a = build_parser().parse_args(["tradelog", f, "--gross", "--commission", "4", "--log-contracts", "2",
                                   "--contracts", "3"])
    assert tradelog_input(a, f).days[0][0][0] == pytest.approx(138.0)


# --- a short log never PASSes the gate --------------------------------------------------------

@pytest.mark.parametrize("n, gate", [(1, None), (99, None), (100, True)])
def test_a_short_trade_log_never_passes_the_gate(tmp_path, capsys, n, gate):
    f = write_log(tmp_path / "log.csv", [400.0] * n)
    s = run_json(tmp_path, "tradelog", f, "--paths", "50")
    assert s["gate_pass"] is gate
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("Carter's gate"))
    if gate is None:
        assert "n/a" in line and f"{n} traded day" in line and "100" in line and "PASS  (" not in line


def test_the_page_and_optimizer_hold_back_a_short_log_too(tmp_path, capsys):
    f = write_log(tmp_path / "log.csv", [400.0] * 5)
    s = run_json(tmp_path, "page", str(tmp_path / "p.html"), "--tradelog", f, "--paths", "50", "--opt-paths", "10")
    assert s["gate_pass"] is None and "PASS  (" not in (tmp_path / "p.html").read_text().split("Carter&#x27;s gate", 1)[1].split("</", 1)[0]
    capsys.readouterr()
    main(["optimize", "tradelog", f, "--paths", "10"])
    out = capsys.readouterr().out
    assert " PASS\n" not in out and "5 traded days" in out and "100" in out


def test_a_short_losing_log_still_fails(tmp_path, capsys):
    f = write_log(tmp_path / "log.csv", [-400.0] * 5)
    assert run_json(tmp_path, "tradelog", f, "--paths", "50")["gate_pass"] is False
    out = capsys.readouterr().out
    assert "Carter's gate: FAIL" in out and "5 traded days" in out


# --- a trade log is grouped by Topstep's trading day (starts 5 PM CT) -------------------------

@pytest.mark.parametrize("evening, morning", [
    ("2015-01-05 19:15", "2015-01-06 10:05"),                 # Monday evening is Tuesday's session
    ("2015-01-05 17:00", "2015-01-06 10:05"),
    ("2015-01-04 18:00", "2015-01-05 09:00"),                 # Sunday evening is Monday's
    ("2015-01-09 18:00", "2015-01-12 09:00"),                 # Friday after 5 PM is Monday's
    ("2015-01-05 20:00:00-05:00", "2015-01-06 10:05:00-05:00"),
])
def test_an_evening_trade_belongs_to_the_next_trading_day(evening, morning):
    log = TradeLogInput.from_frame(pd.DataFrame({"date": [evening, morning], "pnl": [-650.0, -600.0]}))
    assert [[p for p, _ in d] for d in log.days] == [[-650.0, -600.0]]


def test_afternoon_and_date_only_rows_keep_their_day():
    for stamps in (["2015-01-05 16:59", "2015-01-06 09:00"], ["2015-01-05", "2015-01-06"]):
        log = TradeLogInput.from_frame(pd.DataFrame({"date": stamps, "pnl": [1.0, 2.0]}))
        assert [[p for p, _ in d] for d in log.days] == [[1.0], [2.0]]
    assert any("Chicago" in a for a in ASSUMPTIONS)


# --- the report says how the log was treated --------------------------------------------------

def test_the_input_line_says_how_the_log_was_treated(tmp_path, capsys):
    f = write_log(tmp_path / "log.csv", [400.0, -200.0, 300.0])

    def line(*flags):
        s = run_json(tmp_path, "tradelog", f, "--paths", "10", *flags)
        printed = capsys.readouterr().out.splitlines()[1]
        assert printed == f"Input: {s['input']}"                    # the saved JSON says it too
        return printed

    plain = line()
    assert "3 of 3 trades without MAE, filled by the conservative rule" in plain
    assert "P&L as net" in plain and "risk scale 1" in plain
    assert "filled by the close rule" in line("--mae-unknown", "close")
    assert "P&L as gross, $3.78/contract RT commission subtracted" in line("--gross")
    assert "risk scale 350" in line("--risk-scale", "350")


def test_a_log_with_every_mae_says_none_was_filled():
    log = TradeLogInput.from_frame(pd.DataFrame({"date": ["2015-01-05"], "pnl": [1.0], "mae": [-1.0]}))
    assert "0 of 1 trades without MAE" in log.describe()


# --- looks at reserved years are counted by the years read ------------------------------------

def lifecycle(split, *extra):
    return cli.main(["lifecycle", "--market", "MES", "--splits", split, "--paths", "5",
                     "--params", json.dumps(PARAMS), *extra])


def grid_ran_to(harness, end, exam=False):
    (harness / "results" / "candidates.json").write_text(json.dumps(
        {"protocol": R.load_protocol()["_hash"], "end": end, "exam": exam, "candidates": {"MES": [PARAMS]}}))


def test_a_year_read_under_another_split_name_still_counts(harness, capsys):
    grid_ran_to(harness, "2023-12-31")
    lifecycle("holdout", "--end", "2023-12-31")               # reads 2023
    assert "before" not in capsys.readouterr().err
    grid_ran_to(harness, "2024-12-31")
    lifecycle("validation")                                   # reads 2023 again
    assert "validation on MES has been run 1 time(s) before" in capsys.readouterr().err
    lifecycle("holdout")                                      # 2024 was never read
    assert "before" not in capsys.readouterr().err


def test_an_old_row_counts_for_its_year_of_the_default_window(harness, capsys):
    (harness / "looks" / "access_log.csv").write_text(
        'logged_at,split,protocol,market,params\n2026-12-01T00:00:00+00:00,validation,abc,MES,"{}"\n')
    grid_ran_to(harness, "2023-12-31")
    lifecycle("holdout", "--end", "2023-12-31")               # 2023, the old default validation year
    assert "1 time(s) before" in capsys.readouterr().err


def test_an_old_holdout_row_counts_when_2024_comes_back_as_validation(harness, capsys):
    (harness / "looks" / "access_log.csv").write_text(
        'logged_at,split,protocol,market,params\n2026-12-01T00:00:00+00:00,holdout,abc,MES,"{}"\n')
    grid_ran_to(harness, "all", exam=True)
    D.synthetic_bars("MES", start_year=2021, years=5, seed=3).to_csv(harness / "data" / "MES.csv")
    lifecycle("validation", "--exam")                         # five years of data: validation is 2024
    assert "1 time(s) before" in capsys.readouterr().err


# --- page with more than 5 micros -------------------------------------------------------------

def test_page_grid_keeps_micro_sizing(tmp_path):
    page = tmp_path / "p.html"
    main(["page", str(page), "--win-rate", "0.5", "--avg-win", "100", "--avg-loss", "80", "--trades-per-day", "1",
          "--micro", "--contracts", "12", "--paths", "10", "--grid-paths", "5", "--no-optimizer",
          "--win-rates", "0.5", "--r-multiples", "2"])
    assert "P(pass the Combine) by win rate" in page.read_text()


# The log is a committed file that people edit and merge: a damaged row must still count and never crash.
LOG_HEAD = "logged_at,split,protocol,market,params,years\n"
ROW = '2026-12-01T00:00:00+00:00,holdout,abc,MES,"{""a"": 1, ""b"": 2}",2024\n'


@pytest.mark.parametrize("damaged", [
    ROW.replace(",2024\n", ",\n"),                      # empty years
    ROW.replace(",2024\n", ",2024.0\n"),                # saved by a spreadsheet
    ROW.split('""b')[0] + "\n",                         # cut inside params
    ROW.split(',"{')[0] + "\n",                         # cut before params
    ROW.replace('"{""a"": 1, ""b"": 2}"', '{"a": 1, "b": 2}'),   # unquoted params
    ROW.replace(",2024\n", ",20242026-12-02T00:00:00+00:00,validation,abc,MES,x,2023\n"),   # two rows run together
])
def test_a_damaged_row_counts_and_does_not_hide_the_rows_after_it(harness, capsys, damaged):
    (harness / "looks" / "access_log.csv").write_text(LOG_HEAD + damaged + ROW)
    lifecycle("holdout")
    assert "holdout on MES has been run 2 time(s) before" in capsys.readouterr().err


def test_a_log_without_a_final_newline_keeps_both_rows(harness, capsys):
    (harness / "looks" / "access_log.csv").write_text(LOG_HEAD + ROW.rstrip("\n"))
    lifecycle("holdout")
    lifecycle("holdout")
    assert "holdout on MES has been run 2 time(s) before" in capsys.readouterr().err
    assert len((harness / "looks" / "access_log.csv").read_text().splitlines()) == 4


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_log_saved_again_in_another_encoding_still_counts(harness, capsys, encoding):
    log = harness / "looks" / "access_log.csv"
    log.write_bytes((LOG_HEAD + ROW + ROW).encode(encoding))
    lifecycle("holdout")
    assert "holdout on MES has been run 2 time(s) before" in capsys.readouterr().err
    lifecycle("holdout")                                # and the row the first run added counts as well
    assert "holdout on MES has been run 3 time(s) before" in capsys.readouterr().err


def test_a_row_with_only_the_market_left_does_not_stop_the_run(harness, capsys):
    (harness / "looks" / "access_log.csv").write_text(LOG_HEAD + ROW + "MES\n")
    lifecycle("holdout")
    assert "holdout on MES has been run 1 time(s) before" in capsys.readouterr().err
