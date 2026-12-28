"""Grid search on the development set, the screening gate, and locked validation/holdout runs."""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import data as D
from .engine import RunConfig, run
from .instruments import get as get_instrument
from .metrics import summarize
from .strategies import STRATEGIES, STRATEGY_PARAMS

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
LOOKS = ROOT / "looks"        # tracked by git, unlike results/: the count of looks must survive a fresh copy
DATA = ROOT / "data"


def load_protocol(path: Path = ROOT / "protocol.toml") -> dict:
    raw = path.read_bytes()
    proto = tomllib.loads(raw.decode())
    proto["_hash"] = hashlib.sha256(raw).hexdigest()[:12]
    return proto


def grid_points(proto: dict) -> list[dict]:
    g = proto["grid"]
    keys = list(g)
    return [dict(zip(keys, vals)) for vals in itertools.product(*(g[k] for k in keys))]


_bars_cache: dict = {}


def lock_settings(proto: dict) -> tuple[str | None, bool]:
    """(end, allow_locked) for this run. Set by the CLI as proto['_end'] / proto['_exam'];
    the default is end 2024-12-31 with the 2025-26 exam years locked."""
    return proto.get("_end"), bool(proto.get("_exam", False))


def data_window(proto: dict) -> str:
    end, exam = lock_settings(proto)
    if end is not None:
        return str(pd.Timestamp(end).date())
    return "all" if exam else str(D.RESEARCH_END.date())


def bars(proto: dict, symbol: str, tf: int, split: str) -> pd.DataFrame:
    end, exam = lock_settings(proto)
    tail = (proto["session"]["start"], proto["session"]["end"], str(end), exam)
    key = (symbol, tf, split, *tail)
    if key not in _bars_cache:
        df = D.load_bars(DATA / f"{symbol}.csv")
        df = D.apply_lock(df, end, allow_locked=exam)
        df = D.session_filter(df, proto["session"]["start"], proto["session"]["end"])
        parts = D.split_years(df)
        for name in ("dev", "validation", "holdout"):
            _bars_cache[(symbol, tf, name, *tail)] = D.resample(parts[name], tf)
    return _bars_cache[key]


def run_one(proto: dict, params: dict, symbol: str, tf: int, split: str, daily_limits: bool = True):
    strat = proto["hypothesis"]["name"]
    s, r = proto["session"], proto["risk"]
    df = bars(proto, symbol, tf, split)
    sp = {k: v for k, v in params.items() if k in STRATEGY_PARAMS[strat]}
    sig = STRATEGIES[strat](df, session_start=s["start"], **sp)
    cfg = RunConfig(
        instrument=get_instrument(symbol),
        stop_usd=params.get("stop_usd", r["stop_usd"]),
        target_usd=params.get("target_usd", r["target_usd"]),
        contracts=r["contracts"],
        slippage_ticks=r["slippage_ticks"],
        last_entry=s["last_entry"],
        flatten=s["flatten"],
        max_trades_per_day=s["max_trades_per_day"],
        daily_loss_limit=r["daily_loss_limit"] if daily_limits else math.inf,
        daily_profit_cap=r["daily_profit_cap"] if daily_limits else math.inf,
    )
    return run(df, sig, cfg)


TRIAL_FIELDS = ["logged_at", "protocol", "split", "strategy", "instrument", "timeframe", "params",
                "days", "trades", "win_rate", "mean_daily", "t_stat", "sharpe", "max_dd", "total",
                "top1pct_share"]


def log_trial(row: dict):
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / "trials.csv"
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TRIAL_FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k) for k in TRIAL_FIELDS})


def evaluate(proto: dict, params: dict, split: str, markets: list[str] | None = None,
             daily: dict | None = None) -> list[dict]:
    """Summary rows, one per (market, timeframe). Pass a dict as daily to also get each run's daily
    P&L series keyed (market, timeframe) (2026-12-21, for the overfit report); the return is unchanged."""
    rows = []
    for sym in markets or proto["data"]["instruments"]:
        for tf in proto["data"]["timeframes"]:
            res = run_one(proto, params, sym, tf, split)
            if daily is not None:
                daily[(sym, tf)] = res.daily["pnl"]
            m = summarize(res.daily, res.trades)
            row = {"logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "protocol": proto["_hash"], "split": split, "strategy": proto["hypothesis"]["name"],
                   "instrument": sym, "timeframe": tf, "params": json.dumps(params, sort_keys=True), **m}
            log_trial(row)
            rows.append(row)
    return rows


def gate(rows: list[dict], min_t: float, max_share: float, all_positive: bool,
         min_timeframes: int = 2) -> dict[str, tuple[bool, list[str]]]:
    """Carter's prop gate (2026-12-06, changed 2026-12-07): judged per strategy AND market.

    Returns {market: (passed, reasons)}. A market passes if it was tested on at least
    min_timeframes timeframes and every timeframe on it clears the bar. Other markets don't
    matter: the old "needs at least two markets" rule was dropped on 2026-12-07.
    """
    by_market: dict[str, list[dict]] = {}
    for r in rows:
        by_market.setdefault(r["instrument"], []).append(r)
    out = {}
    for mkt, mrows in by_market.items():
        why = []
        tfs = {r["timeframe"] for r in mrows}
        if len(tfs) < min_timeframes:
            why.append(f"{mkt}: needs at least {min_timeframes} timeframes, has {len(tfs)}")
        for r in mrows:
            tag = f"{mkt}/{r['timeframe']}m"
            if all_positive and r["mean_daily"] <= 0:
                why.append(f"{tag} mean {r['mean_daily']:.2f} <= 0")
            if not r["t_stat"] > min_t:
                why.append(f"{tag} t {r['t_stat']:.2f} <= {min_t}")
            if not r["top1pct_share"] < max_share:
                why.append(f"{tag} top-1% share {r['top1pct_share']:.2f} >= {max_share}")
        out[mkt] = (not why, why)
    return out


def _gate_args(proto: dict, which: str) -> dict:
    g = proto["gate"]
    return {"min_t": g["min_t_dev"] if which == "dev" else g["min_t_validation"],
            "max_share": g["max_top1pct_share"],
            "all_positive": g["require_all_combos_positive"] if which == "dev" else True,
            "min_timeframes": g.get("min_timeframes_per_market", 2)}


def grid_search(proto: dict) -> pd.DataFrame:
    """One summary row per (params, market). Candidates are kept per market."""
    summary = []
    series = {}   # "market|tf|params" -> dev daily P&L, every variant tried (the overfit report needs them all)
    for params in grid_points(proto):
        daily = {}
        rows = evaluate(proto, params, "dev", daily=daily)
        pj = json.dumps(params, sort_keys=True)
        for (mkt, tf), pnl in daily.items():
            series[f"{mkt}|{tf}|{pj}"] = pnl
        verdicts = gate(rows, **_gate_args(proto, "dev"))
        for mkt, (ok, why) in verdicts.items():
            mrows = [r for r in rows if r["instrument"] == mkt]
            summary.append({"market": mkt, "params": json.dumps(params, sort_keys=True), "passed": ok,
                            "min_t": min(r["t_stat"] for r in mrows),
                            "mean_daily_avg": sum(r["mean_daily"] for r in mrows) / len(mrows),
                            "max_top_share": max(r["top1pct_share"] for r in mrows),
                            "reasons": "; ".join(why[:4])})
    out = pd.DataFrame(summary).sort_values(["min_t"], ascending=False)
    RESULTS.mkdir(exist_ok=True)
    out.to_csv(RESULTS / "grid_summary.csv", index=False)
    cands = {m: [] for m in proto["data"]["instruments"]}
    for row in out.itertuples():
        if row.passed:
            cands[row.market].append(json.loads(row.params))
    (RESULTS / "candidates.json").write_text(json.dumps(
        {"protocol": proto["_hash"], "end": data_window(proto), "exam": lock_settings(proto)[1],
         "candidates": cands}, indent=2))
    grid_overfit(proto, series)
    return out


def grid_overfit(proto: dict, series: dict) -> dict:
    """REPORT ONLY (2026-12-21): the vault's overfitting report (PBO, DSR, SPA, MinTRL) on every dev
    variant, per market and overall. Never touches passed / candidates.json / the gate, and never fails
    the grid: an error is written into grid_overfit.json instead."""
    RESULTS.mkdir(exist_ok=True)
    out = {"protocol": proto["_hash"], "end": data_window(proto), "exam": lock_settings(proto)[1],
           "split": "dev", "report_only": True, "markets": {}, "overall": None}
    try:
        pnl = pd.concat(series, axis=1) if series else pd.DataFrame()
        pnl.index.name = "day"
        pnl.to_csv(RESULTS / "grid_daily.csv")
    except Exception as e:  # noqa: BLE001  the report must never break the grid
        pnl = pd.DataFrame()
        out["daily_error"] = f"{type(e).__name__}: {e}"
    allow = lock_settings(proto)[1]   # same opt-in as the bars, so --exam runs stay consistent
    tried = _dev_trials()   # 2026-12-21: earlier runs and protocol variants count too, so DSR's N isn't just this grid

    def one(cols, n_trials):
        try:
            from .overfit import overfit_report   # inside the try: even a broken vendor copy can't stop the grid
            return overfit_report(pnl[cols], allow_locked=allow, n_trials=n_trials)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    for mkt in proto["data"]["instruments"]:
        rep = one([c for c in pnl.columns if c.split("|", 1)[0] == mkt], tried.get(mkt, 0))
        out["markets"][mkt] = rep
        print(_overfit_line(mkt, rep))
    out["overall"] = one(list(pnl.columns), sum(tried.values()))
    out["dsr_n_trials_note"] = ("lower bound: distinct dev (protocol, market, timeframe, params) rows in trials.csv; "
                                "variants tried outside propbot are not counted")
    (RESULTS / "grid_overfit.json").write_text(json.dumps(out, indent=2, default=_jsonable))
    return out


def _dev_trials() -> dict:
    """Distinct dev variants ever logged in trials.csv, per market. Reruns of the same variant count once."""
    path = RESULTS / "trials.csv"
    if not path.exists():
        return {}
    try:
        t = pd.read_csv(path, usecols=["protocol", "split", "instrument", "timeframe", "params"], dtype=str)
    except Exception:  # noqa: BLE001  a bad log only loses the extra deflation; N falls back to this grid
        return {}
    t = t[t["split"] == "dev"].drop_duplicates()
    return {str(k): int(v) for k, v in t.groupby("instrument").size().items()}


def _jsonable(x):
    return x.item() if hasattr(x, "item") else str(x)


def _overfit_line(mkt: str, rep: dict) -> str:
    if "error" in rep:
        return f"{mkt} overfit report (report only): error {rep['error']}"

    def n(x):
        return "n/a" if x is None else f"{x:.3f}"
    return (f"{mkt} overfit report (report only): {rep.get('n_variants')} variants x {rep.get('n_days')} days, "
            f"PBO {n(rep.get('pbo'))}, DSR {n(rep.get('dsr_best'))} (N >= {rep.get('dsr_n_trials')}), "
            f"SPA p {n(rep.get('spa_p'))}, "
            f"MinTRL {n(rep.get('min_trl_days'))} days")


def _access_log(split: str, proto: dict, params: dict, market: str, years: list[int]) -> int:
    """Write the look down and return how many earlier looks on this market read any of the same years."""
    path = LOOKS / "access_log.csv"
    # rows from before the years column: the default window's years, or else the same split name
    default = {"validation": D.RESEARCH_END.year - 1, "holdout": D.RESEARCH_END.year}
    prior = 0
    for log in (RESULTS / "access_log.csv", path):    # results/ held the log until 2026-12-24
        if not log.exists():
            continue
        # one line at a time: the log is edited and merged by hand, and a cut quote must not swallow the next row
        # without its NULs a log saved as UTF-16 reads the same, because every row is plain ASCII
        for line in log.read_bytes().replace(b"\0", b"").decode("utf-8", errors="replace").splitlines():
            row = next(csv.reader([line]), [])
            read = row[5].split() if len(row) == 6 else []
            if read and all(len(y) == 4 and y.isdecimal() for y in read):
                prior += row[3] == market and bool({int(y) for y in read} & set(years))
                continue
            # years missing or unreadable (an old or damaged row): the same split name counts, or its default year
            cells = [c.strip(' "') for c in line.split(",")]
            if market in cells:
                prior += split in cells or default.get("".join(cells[1:2])) in years
    LOOKS.mkdir(exist_ok=True)
    new = not path.exists()
    cut = not new and not path.read_bytes().endswith(b"\n")
    with path.open("a", newline="") as f:
        if cut:
            f.write("\n")    # or the new row is glued to the last one
        w = csv.writer(f)
        if new:
            w.writerow(["logged_at", "split", "protocol", "market", "params", "years"])
        w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), split, proto["_hash"], market,
                    json.dumps(params, sort_keys=True), " ".join(map(str, years))])
    return prior


def load_candidates() -> dict:
    cands = json.loads((RESULTS / "candidates.json").read_text())
    if not isinstance(cands.get("candidates"), dict):
        raise SystemExit("results/candidates.json is from before the per-market gate. Re-run the grid.")
    return cands


def open_locked(proto: dict, split: str, market: str, params: dict | None = None) -> tuple[dict, int]:
    """The only way to a reserved year (validation or holdout): params must have passed the dev gate on that market,
    on the same protocol and data window, and the look is written down. Returns (params, looks before this one)."""
    cands = load_candidates()
    mine = cands["candidates"].get(market, [])
    if params is None:
        if not mine:
            raise SystemExit(f"No candidate passed the development gate on {market}. Per Step 9: don't "
                             "touch validation; move to a different hypothesis.")
        params = mine[0]
    elif params not in mine:
        raise SystemExit(f"Those params did not pass the dev gate on {market}; refusing to peek at locked data.")
    if cands["protocol"] != proto["_hash"]:
        raise SystemExit("protocol.toml changed since the grid ran. Re-run the grid first.")
    if cands.get("end") != data_window(proto) or bool(cands.get("exam")) != lock_settings(proto)[1]:
        raise SystemExit(f"The grid ran on data window end={cands.get('end')} exam={cands.get('exam')}; this run "
                         f"is end={data_window(proto)}. Use the same --end/--exam or re-run the grid.")
    years = sorted({int(y) for y in bars(proto, market, proto["data"]["timeframes"][0], split).index.year})
    return params, _access_log(split, proto, params, market, years)


def locked_run(proto: dict, split: str, market: str, params: dict | None = None
               ) -> tuple[bool, list[str], list[dict], int]:
    """Validation or holdout for ONE market, with params that passed the dev gate on that market.
    No tuning."""
    params, prior = open_locked(proto, split, market, params)
    rows = evaluate(proto, params, split, markets=[market])
    ok, why = gate(rows, **_gate_args(proto, "validation"))[market]
    return ok, why, rows, prior


STEP6_PASS_RATE = 0.70
STEP6_MAX_BREACH = 0.30


def placeholder_sections(firm: dict) -> list[str]:
    """Firm-rule sections still marked placeholder. A section without the flag counts as a
    placeholder: real rules must say placeholder = false explicitly (Step 8)."""
    return [name for name in ("evaluation", "funded") if firm.get(name, {}).get("placeholder", True)]


def lifecycle_verdict(out: dict, firm: dict) -> tuple[str, str]:
    """Step 6 / gate rule 5 verdict: PASS, FAIL, or NOT-EVALUATED. That is the answer when any firm rule used is
    a placeholder (the numbers then say nothing about a real firm), and when so many accounts ended the horizon
    unpaid and unbreached that the true breach rate could be on either side of the limit."""
    ph = placeholder_sections(firm)
    if ph:
        return "NOT-EVALUATED", (f"firm rules [{', '.join('firm.' + p for p in ph)}] are placeholders; "
                                 "replace them with the firm's written rules and set placeholder = false")
    breach, still_open = out["funded_breach_before_goal"], out.get("funded_timeout_rate", 0.0)
    target = f"pass > {STEP6_PASS_RATE:.0%}, funded breach < {STEP6_MAX_BREACH:.0%}"
    if out["eval_pass_rate"] <= STEP6_PASS_RATE or breach >= STEP6_MAX_BREACH:
        return "FAIL", f"does NOT meet Step 6 targets ({target})"
    if breach + still_open >= STEP6_MAX_BREACH:       # an account that was never paid has not shown it survives
        return "NOT-EVALUATED", (f"{still_open:.0%} of funded accounts were still open without reaching the payout goal, "
                                 f"so the breach rate lies between {breach:.0%} and {breach + still_open:.0%}; use a longer "
                                 "horizon_days or a strategy that trades more often")
    return "PASS", f"meets Step 6 targets ({target})"
