"""Turns a backtest into the full report. The final 20% of days stays sealed until it is opened on purpose."""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from . import calendar, config, prop, stats
from .backtest import run_files
from .signals import VARIATIONS
from .tape import Tape

FAMILY = [f"{s}/{v}" for s in "ABC" for v in VARIATIONS]        # the 21 baseline combinations


def name(t) -> str:
    return f"{t.setup}/{t.variation}"


def sealed_days(res: dict, ev: dict) -> list[str]:
    """The last 20% of all sessions in the data, counted before any exclusion so every configuration agrees on it."""
    return stats.split_days([d["day"] for d in res["days"]] + [d for d, _ in res["excluded"]], ev)["final"]


def _split(res: list[dict], trades: list, ins, ev: dict) -> dict:
    days = [d["day"] for d in res]
    rows, opp = defaultdict(list), Counter()
    for t in trades:
        rows[name(t)].append(t)
    for d in res:
        for o in d["opportunities"]:
            opp.update(f"{o.setup}/{v}" for v, hit in {**o.signals, **o.extra}.items() if hit)
    kept = {o.decision_ts for d in res for o in d["opportunities"] if o.signals.get("reward")}
    return {"days": len(days), "results": {k: stats.summary(v, days, opp[k], ins, ev) for k, v in sorted(rows.items())},
            "reward_vs_price": stats.incremental(rows["B/price"], kept, ev)}


def build(res: dict, ev: dict, final: bool = False, earlier: list | None = None, prop_paths: int = 0) -> dict:
    """`earlier`: other configurations that already opened these final days (see `open_final`)."""
    ins = config.instrument(res["instrument"])
    split = stats.split_days([d["day"] for d in res["days"]] + [d for d, _ in res["excluded"]], ev)
    sealed = set() if final else set(sealed_days(res, ev))
    seen = [d for d in res["days"] if d["day"] not in sealed]
    trades = [t for d in seen for t in d["trades"]]
    out = {"config": res["config"], "instrument": ins.symbol, "days": len(res["days"]), "excluded": res["excluded"],
           "synthetic": any(t.synthetic for t in trades), "thresholds_calibrated": ins.calibrated, "splits": {}}
    for part, dd in split.items():
        if part == "final" and not final:
            out["splits"][part] = {"days": len(dd), "sealed": "open once with --final, after the configuration is frozen"}
            continue
        keep = set(dd)
        out["splits"][part] = _split([d for d in seen if d["day"] in keep], [t for t in trades if t.day in keep], ins, ev)
    if final:
        f, dev = out["splits"]["final"]["results"], out["splits"]["development"]["results"]
        ps = {k: 1.0 for k in FAMILY} | {k: f[k]["expectancy_r"]["p"] or 1.0 for k in FAMILY if k in f}
        ok = stats.holm(ps, ev["criteria"]["alpha"])
        for k, s in f.items():
            s["verdict"] = stats.verdict(s, dev.get(k, {}).get("trades", 0), ok.get(k, False), ev)
            if k not in FAMILY:
                s["verdict"] += " (research candidate, outside the 21)"
            if earlier:
                s["verdict"] = f"NOT INDEPENDENT: {len(earlier)} other configuration(s) already opened these days"
    tags = {d["day"]: d["tags"] for d in seen}
    by = defaultdict(list)
    for t in trades:
        by[name(t)].append(t)
    hour = lambda t: datetime.fromtimestamp(t.decision_ts / 1e9, calendar.NY).strftime("%H:00")
    out["breakdown"] = {k: {
        "hour": stats.group(v, hour), "weekday": stats.group(v, lambda t: date.fromisoformat(t.day).strftime("%a")),
        "month": stats.group(v, lambda t: t.day[:7]), "exit": stats.group(v, lambda t: t.exit_reason),
        **{g: stats.group(v, lambda t: tags[t.day][g]) for g in next(iter(tags.values()))}} for k, v in sorted(by.items())}
    order = [d["day"] for d in seen]
    out["walk_forward"] = stats.walk_forward_select([t for t in trades if t.variation in VARIATIONS], order, ev["walk_forward"])
    if prop_paths:
        out["prop"] = {k: prop.account(v, order, ins, prop_paths) for k, v in sorted(by.items())}
    return out


def open_final(folder: str | Path, res: dict, ev: dict) -> list[dict]:
    """Logs that a configuration is about to see the final days. Returns earlier looks by OTHER configurations."""
    p = Path(folder) / "final_looks.jsonl"
    old = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    dd = sealed_days(res, ev)
    me = {"sha256": res["config"]["sha256"], "config": res["config"]["name"], "instrument": res["instrument"],
          "first": dd[0], "last": dd[-1], "opened": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with open(p, "a") as f:
        f.write(json.dumps(me) + "\n")
    return [o for o in old if o["sha256"] != me["sha256"] and o["instrument"] == me["instrument"]
            and o["first"] <= me["last"] and me["first"] <= o["last"]]


def experiments(paths, symbol: str, ev: dict, exam: bool = False, workers: int = 1) -> dict:
    """Parameter sensitivity: every one-change configuration next to the baseline, on development days only."""
    paths, ins = list(paths), config.instrument(symbol)
    days = sorted(str(d) for d, s, kind in map(Tape.peek, paths) if s[:-2] == symbol and kind == "rth")[1:]
    dev, out = stats.split_days(days, ev)["development"], {}
    for f in [config.BASELINE, *sorted((config.DIR / "experiments").glob("*.toml"))]:
        res = run_files(paths, config.load(f), ins, exam, workers, only=set(dev))
        s = _split(res["days"], [t for d in res["days"] for t in d["trades"]], ins, ev)["results"]
        out[f.stem] = {k: {"trades": v["trades"], "net": v["net"], **{q: v["expectancy_r"][q] for q in ("mean", "lo", "hi")}}
                       for k, v in s.items()}
    return {"split": "development only", "days": len(dev), "instrument": symbol, "configs": out}


def export_topstep(trades, path: str, ins) -> None:
    """Trade log for: python -m topstep_sim tradelog <path>. P&L is already net of fees."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "pnl", "mae"])
        for t in trades:
            w.writerow([t.day, round(t.net, 2), round(min(t.mae_ticks * ins.tick_value - ins.fee_rt, t.net, 0), 2)])
