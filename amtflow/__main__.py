"""python -m amtflow <command>. Research only: nothing here connects to a broker or a feed."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import backtest, calendar, config, dashboard, live, profile, report, selectivity, stats, synthetic
from .tape import DataError, Tape, check_lock, validate


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="amtflow", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="date, session, contract, next eligible day")
    q = sub.add_parser("import-mbo", help="market-by-order parquet -> session tape")
    q.add_argument("parquet"), q.add_argument("root"), q.add_argument("out", help="folder for the tapes")
    q.add_argument("days", nargs="+", help="YYYY-MM-DD, all in this file")
    q.add_argument("--exam", action="store_true")
    q.add_argument("--overnight", action="store_true", help="18:00 the evening before to 09:30, for one experiment only")
    for name, h in (("validate", "check tapes"), ("levels", "POC, VAH, VAL"), ("selectivity", "outcome-blind filter rates")):
        q = sub.add_parser(name, help=h)
        q.add_argument("tapes", nargs="+"), q.add_argument("--config", default=str(config.BASELINE))
    q = sub.add_parser("backtest", help="all combinations over a folder of tapes")
    q.add_argument("folder", help="folder of .npz tapes, or the word synthetic")
    q.add_argument("--symbol", default="NQ"), q.add_argument("--config", default=str(config.BASELINE))
    q.add_argument("--out"), q.add_argument("--topstep-csv", help="B/price trades of the unsealed days")
    q.add_argument("--exam", action="store_true"), q.add_argument("--workers", type=int, default=1)
    q.add_argument("--final", action="store_true", help="open the sealed final 20%% (logged; do it once)")
    q.add_argument("--prop-paths", type=int, default=0, help="also run each strategy through the Topstep simulator")
    q = sub.add_parser("experiments", help="every one-change config against the baseline, development days only")
    q.add_argument("folder"), q.add_argument("--symbol", default="NQ"), q.add_argument("--out")
    q.add_argument("--exam", action="store_true"), q.add_argument("--workers", type=int, default=1)
    q = sub.add_parser("observe", help="read-only observer: event lines on standard input")
    q.add_argument("symbol"), q.add_argument("day"), q.add_argument("store"), q.add_argument("--out")
    q.add_argument("--exam", action="store_true"), q.add_argument("--final", action="store_true", help="for a recorded sealed day")
    q = sub.add_parser("autopilot", help="the autonomous loop on a recorded day, simulated fills only")
    q.add_argument("previous", help="tape of the session before"), q.add_argument("tape")
    q.add_argument("--limits", required=True, help="account limits, see config/limits.example.toml")
    q.add_argument("--journal", required=True), q.add_argument("--config", default=str(config.BASELINE))
    q.add_argument("--setup", default="B"), q.add_argument("--variation", default="reward")
    q.add_argument("--no-trade", action="append", default=[], metavar="HH:MM-HH:MM", help="news window, New York time; repeatable")
    q.add_argument("--exam", action="store_true"), q.add_argument("--final", action="store_true", help="for a sealed day (logged)")
    q = sub.add_parser("dashboard", help="one HTML page from saved result files")
    q.add_argument("out")
    for name in ("selectivity", "proxy", "proxy-prop", "report", "experiments"):
        q.add_argument(f"--{name}")
    a = p.parse_args(argv)
    show = lambda x: print(json.dumps(x, indent=1, default=str))

    if a.cmd == "status":
        show(calendar.status(datetime.now(timezone.utc)))
    elif a.cmd == "import-mbo":
        from .adapters import mbo
        Path(a.out).mkdir(parents=True, exist_ok=True)
        kind = "overnight" if a.overnight else "rth"
        for t in mbo.load(a.parquet, a.root, [date.fromisoformat(d) for d in a.days], a.exam, kind=kind):
            t.save(Path(a.out) / f"{t.symbol}_{t.day}{'_overnight' * a.overnight}.npz")
            show({"symbol": t.symbol, "day": t.day, **t.meta, **validate(t)})
    elif a.cmd in ("validate", "levels", "selectivity"):
        cfg = config.load(a.config)
        f = {"validate": validate, "levels": lambda t: profile.levels(t, cfg["profile"]["value_area_pct"]).__dict__,
             "selectivity": lambda t: selectivity.measure(t, cfg)}[a.cmd]
        show({Path(x).name: f(Tape.read(x)) for x in a.tapes})
    elif a.cmd == "backtest":
        cfg, ins, ev = config.load(a.config), config.instrument(a.symbol), config.evaluation()
        if a.folder == "synthetic":
            tapes = synthetic.days(40, pull=0.0003, root=a.symbol)
            res = backtest.run(zip(tapes, tapes[1:]), cfg, ins)
            ev = stats.by_share([d["day"] for d in res["days"]], ev)        # made-up days, so made-up split dates
        else:
            res = backtest.run_files(Path(a.folder).glob("*.npz"), cfg, ins, a.exam, a.workers)
        rep = report.build(res, ev, a.final, a.prop_paths)
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=1, default=str))
        if a.topstep_csv:
            shown = {d for part, dd in report.by_part(res, ev).items() if a.final or part != "final" for d in dd}
            report.export_topstep([t for d in res["days"] if d["day"] in shown for t in d["trades"]
                                   if report.name(t) == "B/price"], a.topstep_csv, ins)
        show(rep)
    elif a.cmd == "experiments":
        rep = report.experiments(Path(a.folder).glob("*.npz"), a.symbol, config.evaluation(), a.exam, a.workers)
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=1))
        show(rep)
    elif a.cmd == "autopilot":
        from .execution import autopilot
        show(autopilot.run_day(Tape.read(a.previous), Tape.read(a.tape), config.load(a.config), config.limits(a.limits),
                               a.journal, a.setup, a.variation, a.exam, a.no_trade, a.final))
    elif a.cmd == "dashboard":
        print(dashboard.build(a.out, selectivity=a.selectivity, proxy=a.proxy, proxy_prop=a.proxy_prop, report=a.report,
                              experiments=a.experiments))
    elif a.cmd == "observe":
        day, cfg = date.fromisoformat(a.day), config.load()
        if day != datetime.now(calendar.NY).date():                         # today is the forward test; anything else is a look back
            check_lock(day, a.exam, a.symbol)
            if stats.part(a.day, config.evaluation()) == "final":
                if not a.final:
                    raise DataError(f"{day} is one of the sealed days")
                report.look(cfg["meta"], config.instrument(a.symbol[:-2]), [a.day])
        ob = live.Observer(a.symbol, day, cfg, live.LevelStore(a.store))
        print(ob.mode, file=sys.stderr)
        for line in sys.stdin:
            for o in ob.on_event(json.loads(line)):
                print(json.dumps(o.to_dict()), flush=True)
        rep = ob.finish()
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=1))
        show(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
