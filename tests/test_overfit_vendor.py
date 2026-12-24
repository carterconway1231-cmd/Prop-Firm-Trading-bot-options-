"""Vendored vault overfitting report (2026-12-21): pinned bytes, a smoke test, and the grid's report-only hook."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from propbot import data as D
from propbot import overfit as OF
from propbot import research as R

# Refresh by copying the files from the vault (Tools/quant-library/{gate,validation}.py,
# Tools/book-methods/book_methods.py) into propbot/overfit/ and updating the hash here.
VENDORED = {
    "gate.py": "d257bd7a203d6961879e6bdb357d63bb0c82a9776803c4f6ec03e50218dceee5",
    "validation.py": "bea911ee0540aa3fb31ed14601a3596b275ce4b27bfe8f4113ab5f9b8eefad02",
    "book_methods.py": "ce029e9949d622a8b5cd8ac17afd35c656a06e476bcf11236e8e86b62f56844b",
}
HERE = Path(OF.__file__).resolve().parent


@pytest.mark.parametrize("name,sha", VENDORED.items())
def test_vendored_file_is_byte_identical(name, sha):
    assert hashlib.sha256((HERE / name).read_bytes()).hexdigest() == sha


def test_overfit_report_smoke():
    rng = np.random.default_rng(0)
    days = pd.bdate_range("2021-01-04", periods=120)
    pnl = pd.DataFrame(rng.normal(0, 1, (120, 4)), index=days, columns=list("abcd"))
    rep = OF.overfit_report(pnl, S=8, B=200)
    assert rep["n_days"] == 120 and rep["n_variants"] == 4
    assert rep["pbo"] is not None and 0 <= rep["pbo"] <= 1
    with pytest.raises(OF.LockedDataError):
        OF.overfit_report(pnl.set_axis(pd.bdate_range("2025-01-02", periods=120)), B=50)


# --- grid_search hook: report only --------------------------------------------------------------

@pytest.fixture
def small_grid(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "DATA", tmp_path / "data")
    monkeypatch.setattr(R, "_bars_cache", {})
    (tmp_path / "data").mkdir()
    for i, sym in enumerate(("MES", "MNQ")):
        D.synthetic_bars(sym, start_year=2021, years=3, seed=10 + i).to_csv(tmp_path / "data" / f"{sym}.csv")
    proto = R.load_protocol()
    proto["grid"] = {"orb_minutes": [15, 30], "stop_usd": [150.0], "target_usd": [200.0]}
    proto["data"] = dict(proto["data"], timeframes=[5, 15])
    return tmp_path, proto


def _run(tmp_path, monkeypatch, proto, sub):
    out = tmp_path / sub
    monkeypatch.setattr(R, "RESULTS", out)
    R.grid_search(proto)
    return out


def test_grid_writes_overfit_report_and_leaves_gate_alone(small_grid, monkeypatch, capsys):
    tmp_path, proto = small_grid
    real = R.grid_overfit
    monkeypatch.setattr(R, "grid_overfit", lambda proto, series: None)   # the grid as it was before
    before = _run(tmp_path, monkeypatch, proto, "before")
    monkeypatch.setattr(R, "grid_overfit", real)
    after = _run(tmp_path, monkeypatch, proto, "after")

    assert (before / "grid_summary.csv").read_text() == (after / "grid_summary.csv").read_text()
    assert (before / "candidates.json").read_text() == (after / "candidates.json").read_text()
    assert not (before / "grid_overfit.json").exists()

    daily = pd.read_csv(after / "grid_daily.csv", index_col="day", parse_dates=True)
    assert daily.shape[1] == 2 * 2 * 2   # params x markets x timeframes, every variant tried
    assert daily.index.max() < pd.Timestamp("2025-01-01")
    assert all(c.split("|")[0] in ("MES", "MNQ") and c.split("|")[1] in ("5", "15") for c in daily.columns)

    rep = json.loads((after / "grid_overfit.json").read_text())
    assert rep["report_only"] and rep["split"] == "dev" and rep["exam"] is False
    assert set(rep["markets"]) == {"MES", "MNQ"}
    assert rep["markets"]["MES"]["n_variants"] == 4 and rep["overall"]["n_variants"] == 8
    printed = capsys.readouterr().out
    assert "MES overfit report (report only)" in printed and "MNQ overfit report (report only)" in printed


def test_overfit_error_is_logged_not_raised(small_grid, monkeypatch):
    tmp_path, proto = small_grid

    def boom(*a, **k):
        raise ValueError("nope")
    monkeypatch.setattr(OF, "overfit_report", boom)
    out = _run(tmp_path, monkeypatch, proto, "err")
    rep = json.loads((out / "grid_overfit.json").read_text())
    assert rep["markets"]["MES"] == {"error": "ValueError: nope"}
    assert rep["overall"] == {"error": "ValueError: nope"}
    assert (out / "candidates.json").exists()


def test_overfit_refuses_undated_rows():
    """2026-12-21: a RangeIndex used to parse as years 0000-0199 and slip past the 2025+ lock."""
    pnl = pd.DataFrame(np.random.default_rng(0).normal(0.1, 1, (200, 3)))
    with pytest.raises(ValueError, match="dates required"):
        OF.overfit_report(pnl, B=50)


def test_dsr_n_trials_counts_logged_dev_variants_once(small_grid, monkeypatch):
    tmp_path, proto = small_grid
    out = _run(tmp_path, monkeypatch, proto, "rerun")
    rep = json.loads((out / "grid_overfit.json").read_text())
    assert rep["markets"]["MES"]["dsr_n_trials"] == 4 and rep["overall"]["dsr_n_trials"] == 8
    assert "lower bound" in rep["dsr_n_trials_note"]
    R.grid_search(proto)                              # same variants again: no extra trials
    rep = json.loads((out / "grid_overfit.json").read_text())
    assert rep["markets"]["MES"]["dsr_n_trials"] == 4
    R.log_trial({"protocol": "older-protocol", "split": "dev", "instrument": "MES", "timeframe": 5,
                 "params": "{}"})                    # a variant from an earlier protocol counts
    R.log_trial({"protocol": "older-protocol", "split": "validation", "instrument": "MES", "timeframe": 5,
                 "params": "{}"})                    # validation looks are not grid trials
    R.grid_search(proto)
    rep = json.loads((out / "grid_overfit.json").read_text())
    assert rep["markets"]["MES"]["dsr_n_trials"] == 5 and rep["markets"]["MNQ"]["dsr_n_trials"] == 4
    assert rep["overall"]["dsr_n_trials"] == 9
