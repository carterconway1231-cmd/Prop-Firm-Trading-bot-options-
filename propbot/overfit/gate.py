"""Overfitting report for a grid of strategy variants (quant-library, 2026-12-21).

REPORT ONLY: it never says pass or fail and never raises on weak results. Carter (or the note's author)
reads the numbers. Paper/research only; nothing here touches a broker.

    overfit_report(pnl, dates=None, names=None, allow_locked=False, S=16, B=2000, seed=0,
                   undated=False, n_trials=None) -> dict
    format_report(rep) -> markdown block for a vault note
    python gate.py <csv: date column + one column per variant> [--exam] [--undated]
        prints the markdown and writes <csv>.overfit.json

pnl is T days x N variants of daily P&L: EVERY variant tried, not only the survivors, or the selection-bias
numbers mean nothing. Dates 2025-01-01 or later raise LockedDataError (2025-2026 are the Lab's exam years);
allow_locked=True / --exam opens them, Carter's OK only. Rows without real dates (no dates, a RangeIndex,
row numbers in the CSV's first column, NaT or blank entries) raise ValueError, since the lock can't be checked
(2026-12-21: a RangeIndex used to parse as years 0000-0199 and pass); undated=True / --undated runs those rows
anyway with a warning and undated_rows=k. Dates are parsed entry by entry (ISO, yyyymmdd, MM/DD/YYYY and other
common formats), and any real 2025+ date raises LockedDataError whatever undated says: only allow_locked opens it.
n_trials: total variants ever tried if more than this grid's columns (earlier runs, protocol variants); DSR
deflates by max(N, n_trials).
"""
import re
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import validation as V  # noqa: E402  (also puts Tools/book-methods on sys.path)
from book_methods import deflated_sharpe, expected_max_sharpe  # noqa: E402

LOCK = np.datetime64("2025-01-01")
YEARS = (1900, 2100)   # outside this a "date" is a row number or junk, not a trading day
MIN_DAYS_PBO = 500   # below this the CSCV blocks are short and PBO jumps around (Bailey et al. use years of data)

METHOD_NOTES = [
    "PBO: Bailey, Borwein, Lopez de Prado & Zhu (2017), CSCV; share of splits where the in-sample best "
    "variant ranks at or below the out-of-sample median (validation.cscv_pbo).",
    "Best variant = highest Sharpe (mean/sd per day), the same pick DSR's E[max Sharpe] benchmark and SPA's "
    "t-stat assume; DSR and MinTRL are for it. The highest-mean variant is listed too when it differs.",
    "DSR: Bailey & Lopez de Prado (2014), PSR of the best variant against the Sharpe the best of N "
    "zero-skill trials would show by luck (book_methods.deflated_sharpe). N is a lower bound: variants tried "
    "outside this grid count only if passed as n_trials. Var[SR] skips zero-variance (never traded) variants.",
    "SPA: Hansen (2005), studentized test vs a zero benchmark over all variants, stationary bootstrap "
    "(validation.hansen_spa); p_consistent is the headline.",
    "MinTRL: Bailey & Lopez de Prado (2012), days of track record needed for PSR(SR > 0) = 0.95 "
    "(validation.min_track_record_length).",
    "Sources and formulas: Research/Library/Validation/.",
]


class LockedDataError(RuntimeError):
    """Raised when a P&L row dated 2025-01-01 or later reaches the report without allow_locked."""


def _f(x):
    """Plain float for JSON; inf/nan become None."""
    x = float(x)
    return x if np.isfinite(x) else None


def _load(pnl, dates, names):
    if hasattr(pnl, "columns") and hasattr(pnl, "index"):        # pandas DataFrame, no hard pandas import
        if names is None:
            names = [str(c) for c in pnl.columns]
        if dates is None:
            dates = list(pnl.index)
        M = pnl.to_numpy(dtype=float)
    else:
        M = np.asarray(pnl, float)
    if M.ndim == 1:
        M = M[:, None]
    if names is None:
        names = [str(i) for i in range(M.shape[1])]
    if len(names) != M.shape[1]:
        raise ValueError(f"{len(names)} names for {M.shape[1]} variants")
    d, junk = None, 0
    if dates is not None:
        if len(dates) != M.shape[0]:
            raise ValueError(f"{len(dates)} dates for {M.shape[0]} rows")
        d = _parse_dates(dates)
        junk = 0 if _row_numbers(dates) else sum(1 for x, v in zip(dates, d) if np.isnat(v) and not _row_marker(x))
    return M, d, list(names), junk


MAX_ROW = 10_000   # 40 years of trading days; 2025+ starts at 10125 as mmddyy, 20,089 in Unix days, 45,658 in Excel days


def _row_numbers(dates):
    """True for a table numbered 0, 1, 2, ... or 1, 2, 3, ...: that can't be a date column, however long it is."""
    v = list(dates)
    return all(isinstance(x, (int, np.integer)) and not isinstance(x, bool) for x in v) and v in (
        list(range(len(v))), list(range(1, len(v) + 1)))


def _row_marker(x):
    """True for entries that plainly carry no date: blank, NaN/NaT/None, or a row number below MAX_ROW that can't be a year.
    2026-12-21 (review blocker): anything else that doesn't parse as a date (epoch in an odd unit, tuples, junk
    text) may hide a 2025+ day, so undated=True no longer waves it through. 2026-12-24: the bound was 1,000,000,
    which let 251112 (yymmdd) through as a row number; so did 2025 (a bare year), 011526 and 10226 (mmddyy)."""
    if x is None:
        return True
    if isinstance(x, (bool, np.bool_)):
        return False
    if isinstance(x, (float, np.floating)):
        if np.isnan(x):
            return True
        x = int(x) if np.isfinite(x) and x == int(x) else -1
    if isinstance(x, (str, np.str_)):
        t = str(x).strip()
        if t.lower() in ("", "nan", "nat", "none"):
            return True
        x = int(t) if t.isdigit() and str(int(t)) == t else -1            # 011526 is January 15, 2026
    if isinstance(x, (int, np.integer)):
        return 0 <= int(x) < MAX_ROW and not 1900 <= int(x) <= 2100
    return str(x) == "NaT"


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}")
_YMD = re.compile(r"^\d{8}$")
_FORMATS = ("%Y_%m_%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%m-%d-%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y.%m.%d",
            "%d-%b-%Y", "%d %b %Y", "%b %d %Y", "%b %d, %Y")
# a whole date at the start of the text; a year found anywhere else may be a clock time ("26-11-12 2012" is 8:12 PM)
_WHOLE = re.compile(r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,? )?(?:(?:19|20)\d{2}[-/._]\d{1,2}[-/._]\d{1,2}"
                    r"|(?:19|20)\d{6}|\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ](?:19|20)\d{2}"
                    r"|[A-Za-z]{3,9}\.? \d{1,2},? (?:19|20)\d{2})(?=[\sT]|$)", re.I)
_NAT = np.datetime64("NaT", "D")


def _one_date(x):
    """One day date, or NaT if x isn't one (row numbers, blanks, NaN, junk, year outside YEARS).

    2026-12-21: parsed one entry at a time. It used to return None for the whole column on the first bad entry,
    so undated=True then skipped the lock for real 2025 rows next to it (review blocker). MM/DD vs DD/MM can't
    change the year, and the year is all the lock needs. 2026-12-24: so the year must be written out. pandas reads
    26-11-12 as 2012-11-26 and 10:30 as today."""
    import datetime as dt
    v = _NAT
    if isinstance(x, (bool, np.bool_)):
        return _NAT
    if isinstance(x, (bytes, bytearray)):
        x = bytes(x).decode("utf-8", "replace")
    if isinstance(x, (tuple, list)):                                 # MultiIndex entry: latest date inside it
        vs = [v for v in (_one_date(e) for e in x) if not np.isnat(v)]
        return max(vs) if vs else _NAT
    if isinstance(x, (int, np.integer, float, np.floating)):        # yyyymmdd, epoch, or a row number
        if not np.isfinite(x):
            return _NAT
        if x == int(x) and _YMD.match(str(int(x))):
            x = str(int(x))
        elif abs(x) >= 1e9:                                          # epoch by magnitude (2026-12-21 review)
            unit = "s" if abs(x) < 1e11 else "ms" if abs(x) < 1e14 else "us" if abs(x) < 1e17 else "ns"
            try:
                v = np.datetime64(int(x), unit).astype("datetime64[D]")
            except (OverflowError, ValueError):
                return _NAT
            return v if YEARS[0] <= v.astype(object).year <= YEARS[1] else _NAT
        else:
            return _NAT
    if isinstance(x, (str, np.str_)):
        x = str(x).strip()
        try:
            if _ISO.match(x):
                v = np.datetime64(x[:10], "D")
            elif _YMD.match(x):
                v = np.datetime64(f"{x[:4]}-{x[4:6]}-{x[6:]}", "D")
            elif x and not x.isdigit():
                for fmt in _FORMATS:
                    try:
                        v = np.datetime64(dt.datetime.strptime(x, fmt).date(), "D")
                        break
                    except ValueError:
                        pass
                else:
                    try:                                         # anything else pandas can read (fails closed)
                        import pandas as pd
                        t = pd.to_datetime(x, errors="coerce")
                        if t is not pd.NaT and t is not None and _WHOLE.match(x) and str(t.year) in x:
                            v = np.datetime64(str(t)[:10], "D")
                    except (ImportError, ValueError, TypeError, OverflowError):
                        pass
        except ValueError:
            return _NAT
    elif isinstance(x, np.datetime64) or hasattr(x, "year"):       # datetime, date, pd.Timestamp (NaT -> "NaT")
        try:
            v = np.datetime64(str(x)[:10], "D")
        except ValueError:
            return _NAT
    if np.isnat(v) or not YEARS[0] <= v.astype(object).year <= YEARS[1]:
        return _NAT
    return v


def _parse_dates(dates):
    """Day dates, entry by entry; entries that aren't real dates come back NaT."""
    return np.array([_one_date(x) for x in dates], dtype="datetime64[D]")


def overfit_report(pnl, dates=None, names=None, allow_locked=False, S=16, B=2000, seed=0,
                   undated=False, n_trials=None):
    M, d, names, junk = _load(pnl, dates, names)
    if d is not None and not allow_locked and (d >= LOCK).any():   # first, whatever undated says
        raise LockedDataError(f"{int((d >= LOCK).sum())} rows dated {LOCK} or later: 2025-2026 are locked "
                              "(allow_locked=True / --exam is Carter's OK only)")
    if junk and not allow_locked:     # unreadable entries may hide 2025+ days: refused even with undated
        raise ValueError(f"{junk} date entries are neither dates nor row numbers, so the 2025+ lock cannot be "
                         "checked for them; write them with four-digit years (undated=True does not cover these)")
    n_undated = M.shape[0] if d is None else int(np.isnat(d).sum())
    if n_undated and not (undated or allow_locked):
        raise ValueError(f"dates required: {n_undated} rows have no real date, so the 2025+ lock cannot be "
                         "checked for them (pass real dates, or undated=True / --undated to run those rows "
                         "without the check)")
    if d is not None and n_undated == len(d):
        d = None                      # no real dates at all: report as undated
    keep = ~np.isnan(M).all(axis=1)
    M = M[keep]
    if d is not None:
        d = d[keep]
    filled = int(np.isnan(M).sum())
    M = np.nan_to_num(M, nan=0.0)
    T, N = M.shape
    warnings = []
    real = d[~np.isnat(d)] if d is not None else d
    n_undated = T if d is None else int(np.isnat(d).sum())
    rep = dict(n_days=T, n_variants=N, filled_cells=filled, dropped_empty_rows=int((~keep).sum()),
               first_date=str(real.min()) if d is not None and len(real) else None,
               last_date=str(real.max()) if d is not None and len(real) else None,
               undated_rows=n_undated,
               locked_data_used=None if d is None else bool((real >= LOCK).any()))
    if d is None:
        warnings.append("no dates: 2025+ lock NOT checked")
    elif n_undated:
        warnings.append(f"{n_undated} rows without a real date: 2025+ lock NOT checked for them")
    if rep["locked_data_used"]:
        warnings.append("contains 2025+ rows (exam data, opened with allow_locked)")
    if T < 3 or N < 1:
        warnings.append("fewer than 3 days: nothing to report")
        rep.update(best_variant=None, best_sharpe_per_day=None, pbo=None, pbo_reason="too few days",
                   dsr_best=None, dsr_reason="too few days", spa_p=None, min_trl_days=None,
                   warnings=warnings, method_notes=METHOD_NOTES)
        return rep

    mean, sd = M.mean(0), M.std(0, ddof=1)
    sr = np.where(sd > 0, mean / np.where(sd > 0, sd, 1), 0.0)
    b = int(np.argmax(sr))            # 2026-12-21: by Sharpe, the pick DSR's benchmark and SPA assume (was mean)
    bm = int(np.argmax(mean))
    rep.update(best_variant=dict(index=b, name=names[b]), best_mean_per_day=_f(mean[b]),
               best_sharpe_per_day=_f(sr[b]), best_sharpe_annual=_f(sr[b] * np.sqrt(252)),
               best_mean_variant=None if bm == b else dict(index=bm, name=names[bm], mean_per_day=_f(mean[bm])))
    if T < MIN_DAYS_PBO:
        warnings.append(f"fewer than {MIN_DAYS_PBO} days: PBO is noisy")
    if filled:
        warnings.append(f"{filled} missing cells filled with 0 P&L")

    # PBO
    rep.update(pbo=None, pbo_reason=None)
    if N < 2:
        rep["pbo_reason"] = "1 variant: no selection to overfit"
        warnings.append("1 variant: no selection bias to measure")
    elif T < 2 * S:
        rep["pbo_reason"] = f"{T} days < 2*S = {2 * S}"
    else:
        c = V.cscv_pbo(M, S=S)
        rep.update(pbo=_f(c["pbo"]), pbo_splits=c["n_splits"], pbo_p_oos_loss=_f(c["p_oos_loss"]),
                   pbo_degradation_slope=_f(c["degradation_slope"]), pbo_block_days=c["block_len"])

    # DSR of the best variant, deflated for N trials
    rep.update(dsr_best=None, dsr_reason=None)
    if sd[b] <= 0:
        rep["dsr_reason"] = "best variant has zero variance"
    else:
        live = sr[sd > 0]             # never-traded variants (sd 0) would pull Var[SR] toward 0
        var_sr = float(np.var(live, ddof=1)) if len(live) > 1 else 0.0
        nt = max(N, int(n_trials or 0))
        rep.update(dsr_best=_f(deflated_sharpe(M[:, b], nt, var_sr)),
                   dsr_sr_benchmark_per_day=_f(expected_max_sharpe(nt, var_sr)), dsr_n_trials=nt,
                   dsr_n_trials_is_lower_bound=True)
        if nt < 2:
            rep["dsr_reason"] = "1 trial: DSR equals PSR(SR > 0)"
        elif len(live) < 2:           # 2026-12-21 review: no Var[SR], so nothing was deflated
            rep["dsr_reason"] = "Var[SR] unknown (fewer than 2 live variants): DSR equals PSR, not deflated"

    # Hansen SPA vs zero
    spa = V.hansen_spa(M, B=B, seed=seed)
    rep.update(spa_p=_f(spa["p_consistent"]), spa_p_lower=_f(spa["p_lower"]), spa_p_upper=_f(spa["p_upper"]),
               spa_best_index=spa["best"])

    # MinTRL for the best variant
    rep["min_trl_days"] = _f(V.min_track_record_length(M[:, b])) if sd[b] > 0 else None
    if rep["min_trl_days"] is None:
        warnings.append("best variant's Sharpe is not above 0: MinTRL is infinite")
    elif rep["min_trl_days"] > T:
        warnings.append(f"MinTRL {rep['min_trl_days']:.0f} days > {T} days of data")
    rep.update(warnings=warnings, method_notes=METHOD_NOTES)
    return rep


def format_report(rep):
    def n(x, fmt="{:.3f}"):
        return "n/a" if x is None else fmt.format(x)
    bv = rep.get("best_variant") or {}
    span = f" ({rep['first_date']} to {rep['last_date']})" if rep.get("first_date") else ""
    lines = [
        "**Overfit report** (report only, no pass/fail)",
        "",
        f"- Data: {rep['n_days']} days x {rep['n_variants']} variants{span}; {rep['filled_cells']} cells filled",
        f"- Best by Sharpe: `{bv.get('name', 'n/a')}`, Sharpe/day {n(rep.get('best_sharpe_per_day'))}"
        f" (annual {n(rep.get('best_sharpe_annual'), '{:.2f}')})"
        + (f"; best by mean is `{rep['best_mean_variant']['name']}`" if rep.get("best_mean_variant") else ""),
        f"- PBO: {n(rep.get('pbo'))}" + (f" ({rep['pbo_reason']})" if rep.get("pbo_reason") else
                                         f", P(OOS loss) {n(rep.get('pbo_p_oos_loss'))}"),
        f"- DSR (best, {rep.get('dsr_n_trials') or rep['n_variants']}+ trials): {n(rep.get('dsr_best'))}"
        + (f" ({rep['dsr_reason']})" if rep.get("dsr_reason") else ""),
        f"- Hansen SPA p (consistent): {n(rep.get('spa_p'))}"
        f" [lower {n(rep.get('spa_p_lower'))}, upper {n(rep.get('spa_p_upper'))}]",
        f"- MinTRL (best): {n(rep.get('min_trl_days'), '{:.0f}')} days",
    ]
    if rep.get("warnings"):
        lines += ["", "Warnings:"] + [f"- {w}" for w in rep["warnings"]]
    return "\n".join(lines)


def _main(argv):
    import pandas as pd
    args = [a for a in argv if a not in ("--exam", "--undated")]
    if len(args) != 1:
        print("usage: python gate.py <pnl.csv> [--exam] [--undated]", file=sys.stderr)
        return 2
    path = args[0]
    df = pd.read_csv(path)
    df = df.set_index(df.columns[0])
    rep = overfit_report(df, allow_locked="--exam" in argv, undated="--undated" in argv)
    print(format_report(rep))
    with open(path + ".overfit.json", "w") as f:
        json.dump(rep, f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
