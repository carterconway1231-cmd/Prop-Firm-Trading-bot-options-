"""Command line: python -m propbot <command>

  synth        write synthetic 1-minute bars to data/ (for testing code only)
  grid         run the pre-registered grid on the development set + screening gate
  validate     run the top dev candidate on the validation year, no tuning
  holdout      same, on the most recent year (final proof; run once)
  lifecycle    Monte Carlo the evaluation + funded phases for a candidate

The gate is judged per market (Carter, 2026-12-07). Research data stops at 2024-12-31 by
default; 2025-26 are locked exam years, opened only with --exam (Carter's OK only).
"""
from __future__ import annotations

import argparse
import json
import sys

import pandas as pd

from . import data as D
from . import lifecycle as L
from . import research as R


def _proto(args) -> dict:
    proto = R.load_protocol()
    proto["_end"] = getattr(args, "end", None)
    proto["_exam"] = bool(getattr(args, "exam", False))
    if proto["_exam"]:
        print("WARNING: --exam reads the locked 2025-26 exam years. Carter's OK only; every look uses up "
              "the untouched test.", file=sys.stderr)
    try:
        D.apply_lock(pd.DataFrame(index=pd.DatetimeIndex([])), proto["_end"], allow_locked=proto["_exam"])
    except D.LockedDataError as e:
        raise SystemExit(str(e)) from None
    except ValueError as e:
        raise SystemExit(f"--end {proto['_end']!r} is not a date (YYYY-MM-DD): {e}") from None
    return proto


def cmd_synth(args):
    R.DATA.mkdir(exist_ok=True)
    proto = R.load_protocol()
    for i, sym in enumerate(proto["data"]["instruments"]):
        df = D.synthetic_bars(sym, start_year=args.start_year, years=args.years, seed=args.seed + i)
        df.to_csv(R.DATA / f"{sym}.csv")
        print(f"wrote data/{sym}.csv  {len(df):,} bars  {df.index[0]} .. {df.index[-1]}")


def _print_rows(rows):
    cols = ["instrument", "timeframe", "days", "trades", "win_rate", "mean_daily", "t_stat", "sharpe",
            "max_dd", "top1pct_share"]
    print(pd.DataFrame(rows)[cols].to_string(index=False, float_format=lambda v: f"{v:,.2f}"))


def cmd_grid(args):
    proto = _proto(args)
    out = R.grid_search(proto)
    n = len(R.grid_points(proto))
    print(f"protocol {proto['_hash']}  data to {R.data_window(proto)}  strategy={proto['hypothesis']['name']}  {n} parameter sets "
          f"x {len(proto['data']['instruments'])} markets x {len(proto['data']['timeframes'])} timeframes")
    print(out.head(10).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
    for mkt in proto["data"]["instruments"]:
        m = out[out["market"] == mkt]
        print(f"{mkt}: {int(m['passed'].sum())}/{len(m)} parameter sets passed the development gate")
    print("Every trial is in results/trials.csv. The gate is per market: a market that passes stands on its own.")
    if not out["passed"].any():
        print("Nothing passed on any market. Per Step 9, accept it and move to a different hypothesis.")


def _warn_looks(split, mkt, prior):
    if prior:
        print(f"WARNING: {split} on {mkt} has been run {prior} time(s) before (every earlier look at the "
              f"same calendar year counts). Repeated looks turn it into a development set.", file=sys.stderr)


def cmd_locked(args, split):
    proto = _proto(args)
    params = json.loads(args.params) if args.params else None
    cands = R.load_candidates()["candidates"]
    markets = [args.market] if args.market else [m for m in proto["data"]["instruments"] if cands.get(m)]
    if not markets:
        raise SystemExit("No market has a dev-gate candidate. Per Step 9: don't touch validation.")
    for mkt in markets:
        ok, why, rows, prior = R.locked_run(proto, split, mkt, params)
        _warn_looks(split, mkt, prior)
        print(f"{split}  market={mkt}  params={rows[0]['params']}")
        _print_rows(rows)
        print(f"{mkt}: PASS\n" if ok else f"{mkt}: FAIL: " + "; ".join(why) + "\n")


def cmd_lifecycle(args):
    proto = _proto(args)
    cands = R.load_candidates()["candidates"] if not args.params else {}
    tf = args.timeframe or proto["data"]["timeframes"][0]
    if args.market:
        markets = [args.market]
    elif args.params:
        markets = list(proto["data"]["instruments"])
    else:
        markets = [m for m in proto["data"]["instruments"] if cands.get(m)]
    if not markets:
        raise SystemExit("No market has a dev-gate candidate; pass --params and --market to simulate anyway.")
    lc = proto["lifecycle"]
    splits = list(dict.fromkeys(s.strip() for s in args.splits.split(",") if s.strip()))   # a split named twice counts once
    unknown = [s for s in splits if s not in ("dev", "validation", "holdout")]
    if unknown or not splits:
        raise SystemExit(f"unknown split {', '.join(unknown) or args.splits!r}; use dev, validation or holdout")
    for mkt in markets:   # gate rule 5 is judged on the market the strategy trades
        if args.params:
            params = json.loads(args.params)
        elif cands.get(mkt):
            params = cands[mkt][0]
        else:
            raise SystemExit(f"No dev-gate candidate on {mkt}; pass --params to simulate anyway.")
        for split in splits:                 # every check comes before any reserved year is read
            if split != "dev":
                _warn_looks(split, mkt, R.open_locked(proto, split, mkt, params)[1])
        merged: dict = {}
        for split in splits:
            res = R.run_one(proto, params, mkt, tf, split, daily_limits=False)
            for d, day in zip(sorted(set(res.daily.index)), L.day_lists(res.trades, res.daily.index)):
                merged.setdefault(d, []).extend(day)
        days = [merged[d] for d in sorted(merged)]
        out = L.simulate(days, proto["firm"], args.paths or lc["paths"], lc["block_days"], lc["seed"])
        print(f"lifecycle  market={mkt}  params={json.dumps(params, sort_keys=True)}  tf={tf}m  "
              f"splits={','.join(splits)}  days={len(days)}")
        for k, v in out.items():
            print(f"  {k:28s} {v:,.3f}" if isinstance(v, float) else f"  {k:28s} {v}")
        verdict, why = R.lifecycle_verdict(out, proto["firm"])
        print(f"{mkt}: {verdict}: {why}\n")


def _lock_args(sp):
    sp.add_argument("--end", help="last date of data to read, YYYY-MM-DD (default 2024-12-31)")
    sp.add_argument("--exam", action="store_true",
                    help="read the locked 2025-26 exam years. Carter's OK only.")


def main(argv=None):
    p = argparse.ArgumentParser(prog="propbot")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth")
    s.add_argument("--start-year", type=int, default=2021)
    s.add_argument("--years", type=int, default=4)
    s.add_argument("--seed", type=int, default=1)
    _lock_args(sub.add_parser("grid"))
    for name in ("validate", "holdout"):
        v = sub.add_parser(name)
        v.add_argument("--params", help="JSON params; must be a dev-gate candidate on that market")
        v.add_argument("--market", help="one market (default: every market with a dev-gate candidate)")
        _lock_args(v)
    lc = sub.add_parser("lifecycle")
    lc.add_argument("--market", help="one market (default: every market with a dev-gate candidate)")
    _lock_args(lc)
    lc.add_argument("--params", help="JSON params (default: top dev candidate)")
    lc.add_argument("--splits", default="dev", help="comma list of dev,validation,holdout")
    lc.add_argument("--timeframe", type=int)
    lc.add_argument("--paths", type=int)
    a = p.parse_args(argv)
    if a.cmd == "synth":
        cmd_synth(a)
    elif a.cmd == "grid":
        cmd_grid(a)
    elif a.cmd in ("validate", "holdout"):
        cmd_locked(a, "validation" if a.cmd == "validate" else "holdout")
    else:
        cmd_lifecycle(a)


if __name__ == "__main__":
    main()
