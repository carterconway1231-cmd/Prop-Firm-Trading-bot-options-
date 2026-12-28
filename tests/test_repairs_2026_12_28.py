"""One test per fault repaired on 2026-12-28. Dates are 2015 or 2023: outside the 2025-26 lock."""
import json

import pandas as pd
import pytest

from topstep_sim.__main__ import main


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
