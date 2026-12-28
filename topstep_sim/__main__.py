"""Command line: python -m topstep_sim <command>

  numbers   simulate from typed numbers (win rate, avg win, avg loss, trades per day)
  tradelog  simulate by resampling whole days from a trade-log CSV (date,pnl[,mae])
  optimize  numbers|tradelog ...: grid over contracts and personal daily stops (report only)
  grid      P(pass) over a win-rate x R-multiple grid
  page      write a Plotly HTML page (numbers flags, or --tradelog FILE)

Simulation only: no broker, no orders, no network.
Trade logs with trades dated 2025-01-01 or later are refused: 2025-26 are locked exam years,
opened only with --exam (Carter's OK only).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace

from . import report
from .engine import run_paths, simulate, summarize
from .inputs import LockedDataError, ParametricInput, TradeLogInput
from .optimize import LOSS_STOPS, PROFIT_STOPS, optimize, winrate_r_grid
from .rules import COMMISSION_ES, COMMISSION_MES, GATE_MIN_LOG_DAYS, Controls, make_config


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be a whole number >= 1, got {text}")
    return value


def floats(text: str) -> list[float]:
    return [float(t) for t in text.split(",") if t.strip()]


def add_common(p, default_paths=20_000):
    g = p.add_argument_group("account and run")
    g.add_argument("--path", choices=["naf", "standard"], default="naf", help="Combine purchase path (default naf)")
    g.add_argument("--no-dll", action="store_true", help="model without the optional $1,000 Daily Loss Limit")
    g.add_argument("--xfa-path", choices=["standard", "consistency"], default="standard")
    g.add_argument("--b2f", action="store_true", help="allow Back2Funded reactivations (default off)")
    g.add_argument("--max-months", type=int, default=12, help="give up after this many months of sessions (0 = never)")
    g.add_argument("--max-spend", type=float, default=None, help="give up before spending more than this")
    g.add_argument("--payout-goal", type=positive_int, default=3,
                   help="payouts per XFA before the model stops (the gate needs 2 or more)")
    g.add_argument("--xfa-max-days", type=int, default=252)
    g.add_argument("--rebill-days", type=positive_int, default=21, help="sessions between rebills (30 calendar days)")
    g.add_argument("--profit-stop", type=float, default=None, help="personal daily profit stop $")
    g.add_argument("--loss-stop", type=float, default=None, help="personal daily loss stop $")
    g.add_argument("--contracts", type=positive_int, default=1,
                   help="contracts per trade: minis (Combine max 5), or micros with --micro (max 50)")
    g.add_argument("--micro", action="store_true",
                   help="contracts are micros (MES/MNQ): 10 micros = 1 mini for Topstep's limits")
    g.add_argument("--commission", type=float, default=None,
                   help=f"$ per contract round turn (default ES {COMMISSION_ES}, or MES {COMMISSION_MES} with --micro)")
    g.add_argument("--paths", type=positive_int, default=default_paths)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--json", default=None, help="also write the summary as JSON here")


def add_numbers(p, required=True):
    g = p.add_argument_group("typed numbers (gross $ per contract)")
    g.add_argument("--win-rate", type=float, required=required)
    g.add_argument("--avg-win", type=float, required=required)
    g.add_argument("--avg-loss", type=float, required=required, help="positive number")
    g.add_argument("--trades-per-day", type=float, required=required, help="Poisson mean")
    g.add_argument("--fixed-trades", action="store_true", help="exactly --trades-per-day trades every day")
    g.add_argument("--winner-mae-frac", type=float, default=1.0,
                   help="worst open loss of a winner as a fraction of avg loss (1.0 = conservative)")
    g.add_argument("--win-sd", type=float, default=None)
    g.add_argument("--loss-sd", type=float, default=None)


def add_tradelog_options(p):
    g = p.add_argument_group("trade log")
    g.add_argument("--block", type=int, default=1, help="block bootstrap length in days (1 = iid days)")
    g.add_argument("--mae-unknown", choices=["conservative", "close"], default="conservative")
    g.add_argument("--gross", action="store_true", help="log P&L is gross: subtract commission")
    g.add_argument("--risk-scale", type=float, default=1.0, help="multiply log $ by this (e.g. R x $ risk)")
    g.add_argument("--log-contracts", type=positive_int, default=1,
                   help="contracts per trade the log was made with (default 1); --contracts resizes its P&L from this")
    g.add_argument("--exam", action="store_true",
                   help="read trades in the locked 2025-26 exam years. Carter's OK only.")


def config_from(a, run_xfa=True):
    return make_config(path=a.path, dll=not a.no_dll, xfa_path=a.xfa_path, b2f=a.b2f,
                       profit_stop=a.profit_stop, loss_stop=a.loss_stop,
                       max_months=a.max_months or None, max_spend=a.max_spend,
                       payout_goal=a.payout_goal, xfa_max_sessions=a.xfa_max_days,
                       rebill_every=a.rebill_days, run_xfa=run_xfa)


def commission(a) -> float:
    if a.commission is not None:
        return a.commission
    return COMMISSION_MES if a.micro else COMMISSION_ES


def numbers_input(a):
    return ParametricInput(win_rate=a.win_rate, avg_win=a.avg_win, avg_loss=a.avg_loss,
                           trades_per_day=a.trades_per_day, fixed_trades=a.fixed_trades,
                           contracts=a.contracts or 1, commission=commission(a),
                           winner_mae_frac=a.winner_mae_frac, win_sd=a.win_sd, loss_sd=a.loss_sd,
                           micro=a.micro)


def tradelog_input(a, file):
    if a.exam:
        print("WARNING: --exam reads the locked 2025-26 exam years. Carter's OK only; every look uses up "
              "the untouched test.", file=sys.stderr)
    try:
        source = TradeLogInput.from_csv(file, block=a.block, mae_unknown=a.mae_unknown, gross=a.gross,
                                        commission=commission(a), contracts=a.log_contracts,
                                        risk_scale=a.risk_scale, micro=a.micro, exam=a.exam)
    except LockedDataError as e:
        raise SystemExit(str(e)) from None
    return source.with_contracts(a.contracts or a.log_contracts)


def write_json(path, payload):
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, default=str)
        print(f"\nwrote {path}")


def run_and_print(a, source):
    config = config_from(a)
    t0 = time.perf_counter()
    s = simulate(source, config, a.paths, a.seed)
    print(report.format_summary(s, source.describe(), config))
    print(f"\n({a.paths:,} paths in {time.perf_counter() - t0:.1f} s)")
    write_json(a.json, s)


def cmd_numbers(a):
    run_and_print(a, numbers_input(a))


def cmd_tradelog(a):
    run_and_print(a, tradelog_input(a, a.file))


def stop_text(values) -> str:
    return "/".join("none" if v is None else f"${v:,.0f}" for v in values)


def cmd_optimize(a):
    # Flags that are given pin that dimension of the grid; the others are swept.
    source = numbers_input(a) if a.mode == "numbers" else tradelog_input(a, a.file)
    contracts = [a.contracts] if a.contracts is not None else None
    profit_stops = (a.profit_stop,) if a.profit_stop is not None else PROFIT_STOPS
    loss_stops = (a.loss_stop,) if a.loss_stop is not None else LOSS_STOPS
    config = replace(config_from(a), controls=Controls())
    rows = optimize(source, config, a.paths, a.seed, contracts=contracts,
                    profit_stops=profit_stops, loss_stops=loss_stops)
    unit = "micros" if a.micro else "minis"
    swept = sorted({r["contracts"] for r in rows})
    print(f"Optimizer (report only): {source.describe()}")
    setup = report.describe_setup(config)
    print("\n".join(setup[:2] + [setup[2].split("; personal stops")[0]]))
    print(f"Grid: contracts ({unit}) {', '.join(map(str, swept))}; profit stop {stop_text(profit_stops)}; "
          f"loss stop {stop_text(loss_stops)} ({len(rows)} settings; the contracts in the input line "
          "above are replaced by each row's)")
    print(f"{a.paths:,} paths per setting, seed {a.seed}; best net EV first\n")
    print(report.format_optimizer(rows, top=a.top))
    traded = sum(1 for d in getattr(source, "days", ()) if d)
    if a.mode == "tradelog" and traded < GATE_MIN_LOG_DAYS:
        print(f"gate n/a instead of PASS: the trade log has {traded} traded days; a PASS needs at least {GATE_MIN_LOG_DAYS}")
    print("\nAssumptions (flagged in the spec):")
    print("\n".join(f"  - {x}" for x in report.ASSUMPTIONS))
    write_json(a.json, rows)


def cmd_grid(a):
    config = config_from(a, run_xfa=False)
    wr, rm = floats(a.win_rates), floats(a.r_multiples)
    grid = winrate_r_grid(wr, rm, a.avg_loss, a.trades_per_day, config, a.paths, a.seed,
                          contracts=a.contracts, commission=commission(a),
                          winner_mae_frac=a.winner_mae_frac, micro=a.micro)
    print("\n".join(report.describe_setup(config)))
    print(f"avg loss ${a.avg_loss:,.0f}/contract, {a.trades_per_day} trades/day, {a.paths:,} paths per cell\n")
    print(report.format_grid(grid, wr, rm))
    print("\nAssumptions (flagged in the spec):")
    print("\n".join(f"  - {x}" for x in report.ASSUMPTIONS))
    write_json(a.json, {"win_rates": wr, "r_multiples": rm, "p_pass": grid})


def cmd_page(a):
    if a.tradelog:
        source = tradelog_input(a, a.tradelog)
    else:
        missing = [f for f in ("win_rate", "avg_win", "avg_loss", "trades_per_day") if getattr(a, f) is None]
        if missing:
            sys.exit("page needs --tradelog FILE or all of --win-rate --avg-win --avg-loss --trades-per-day")
        source = numbers_input(a)
    config = config_from(a)
    t0 = time.perf_counter()
    records = run_paths(source, config, a.paths, a.seed)
    s = summarize(records, config, source)
    s["seed"] = a.seed
    opt_rows = None
    if not a.no_optimizer:
        opt_rows = optimize(source, config, a.opt_paths, a.seed)
    grid = wr = rm = None
    if isinstance(source, ParametricInput) and not a.no_grid:
        wr, rm = floats(a.win_rates), floats(a.r_multiples)
        grid = winrate_r_grid(wr, rm, source.avg_loss, source.trades_per_day, config, a.grid_paths, a.seed,
                              contracts=source.contracts, commission=source.commission,
                              winner_mae_frac=source.winner_mae_frac, fixed_trades=source.fixed_trades, micro=source.micro)
    report.build_page(a.out, s, records, source.describe(), config, opt_rows, grid, wr, rm)
    print(report.format_summary(s, source.describe(), config))
    print(f"\nwrote {a.out} in {time.perf_counter() - t0:.1f} s")
    write_json(a.json, s)


def build_parser():
    p = argparse.ArgumentParser(prog="python -m topstep_sim", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("numbers", help="simulate from typed numbers")
    add_numbers(q)
    add_common(q)
    q.set_defaults(func=cmd_numbers)

    q = sub.add_parser("tradelog", help="simulate from a trade-log CSV")
    q.add_argument("file")
    add_tradelog_options(q)
    add_common(q)
    q.set_defaults(func=cmd_tradelog, contracts=None)

    q = sub.add_parser("optimize", help="contracts x daily stops grid (report only)")
    osub = q.add_subparsers(dest="mode", required=True)
    o = osub.add_parser("numbers")
    add_numbers(o)
    add_common(o, default_paths=1000)
    o.add_argument("--top", type=int, default=20)
    o.set_defaults(func=cmd_optimize, contracts=None)
    o = osub.add_parser("tradelog")
    o.add_argument("file")
    add_tradelog_options(o)
    add_common(o, default_paths=1000)
    o.add_argument("--top", type=int, default=20)
    o.set_defaults(func=cmd_optimize, contracts=None)

    q = sub.add_parser("grid", help="P(pass) over win rate x R multiple")
    q.add_argument("--win-rates", default="0.35,0.40,0.45,0.50,0.55,0.60")
    q.add_argument("--r-multiples", default="1,1.5,2,2.5,3,4")
    q.add_argument("--avg-loss", type=float, default=350.0)
    q.add_argument("--trades-per-day", type=float, default=1.0)
    q.add_argument("--winner-mae-frac", type=float, default=1.0)
    add_common(q, default_paths=1000)
    q.set_defaults(func=cmd_grid)

    q = sub.add_parser("page", help="write a Plotly HTML page")
    q.add_argument("out")
    q.add_argument("--tradelog", default=None, help="trade-log CSV instead of typed numbers")
    add_numbers(q, required=False)
    add_tradelog_options(q)
    add_common(q, default_paths=5000)
    q.add_argument("--opt-paths", type=int, default=300, help="paths per optimizer setting")
    q.add_argument("--grid-paths", type=int, default=300, help="paths per heatmap cell")
    q.add_argument("--no-optimizer", action="store_true")
    q.add_argument("--no-grid", action="store_true")
    q.add_argument("--win-rates", default="0.35,0.40,0.45,0.50,0.55,0.60")
    q.add_argument("--r-multiples", default="1,1.5,2,2.5,3,4")
    q.set_defaults(func=cmd_page, contracts=None)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
