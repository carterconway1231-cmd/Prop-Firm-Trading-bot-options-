"""Turns a backtest into the full report. The final 20% of days stays sealed until it is opened on purpose."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from . import calendar, config, prop, stats
from .backtest import run_files
from .signals import CANDIDATES, NQ_SIZES, VARIATIONS
from .tape import DataError, Tape

FAMILY = [f"{s}/{v}" for s in "ABC" for v in VARIATIONS]        # the 21 baseline combinations
LOOKS = Path(__file__).parents[1] / "docs" / "amtflow" / "looks.jsonl"      # one log for every folder of tapes, kept in git


def name(t) -> str:
    return f"{t.setup}/{t.variation}"


def by_part(res: dict, ev: dict) -> dict[str, list[str]]:
    """Which sessions in the data belong to which part of the calendar, excluded ones too."""
    return stats.split_days([d["day"] for d in res["days"]] + [d for d, _ in res["excluded"]], ev)


def made_up(days: list[dict]) -> bool:
    """Whether the data is synthetic. One made-up tape among real ones once opened the sealed days without a log line."""
    kinds = {d["synthetic"] for d in days}
    if len(kinds) > 1:
        raise DataError("made-up and real days do not belong in one report")
    return kinds == {True}


def untested(k: str, ins) -> bool:
    """The 10- and 40-lot numbers are for NQ. Another market does not run them before it has its own."""
    return not ins.calibrated and k.split("/")[1] in NQ_SIZES


def _split(res: list[dict], trades: list, ins, ev: dict) -> dict:
    days = [d["day"] for d in res]
    rows, opp, skips = defaultdict(list), Counter(), defaultdict(Counter)
    for t in trades:
        rows[name(t)].append(t)
    kept = {v: set() for v in (*VARIATIONS[1:], *CANDIDATES) if not untested(f"B/{v}", ins)}
    for d in res:
        for (setup, v, why), n in d["skips"].items():
            skips[f"{setup}/{v}"][why] += n
        for o in d["opportunities"]:
            opp.update(k for v, hit in {**o.signals, **o.extra}.items() if hit and not untested(k := f"{o.setup}/{v}", ins))
        # By attempt, not by moment: when deciding print by print, Reward may confirm an attempt a moment after Price did.
        for v in kept:
            met = {(o.level, o.contact_ts) for o in d["opportunities"] if o.signals.get(v) or o.extra.get(v)}
            kept[v] |= {(o.decision_ts, o.level) for o in d["opportunities"] if (o.level, o.contact_ts) in met}
    out = {k: stats.summary(rows[k], days, opp[k], ins, ev) for k in dict.fromkeys([*FAMILY, *sorted(rows)])}
    for s in out.values():
        if s["trades"]:
            s["detectable_r"] = stats.detectable(s["expectancy_r"], ev["criteria"]["alpha"] / len(FAMILY))
    blind = {(o.decision_ts, o.level) for d in res for o in d["opportunities"] if not o.of_valid}       # a trade without a known side: the filters could not judge it
    judged = [t for t in rows["B/price"] if (t.decision_ts, t.level) not in blind]
    versus = {v: stats.incremental(judged, k, ev) for v, k in kept.items()}
    return {"days": len(days), "results": out, "skipped": {k: dict(v) for k, v in sorted(skips.items())},
            "reward_vs_price": versus.pop("reward"), "filters_vs_price": versus}        # the second is description only, without any correction for so many looks


def _first_question(res: dict, split: dict, parts: dict, trades: list, ins, ev: dict) -> dict:
    """The priority strategy alone, on every open day, with one chance to pass.

    It waits for complete data, or it could be asked again after every new batch of days, or be used up by a broken import.
    Every asking is logged."""
    q, k, keep = ev["first_question"], ev["first_question"]["strategy"], {*split["development"], *split["validation"]}
    mine = [t for t in trades if name(t) == k and t.day in keep]
    a, b = (date.fromisoformat(str(ev["split"][x])) for x in ("development_from", "validation_until"))
    want = {str(d) for d in calendar.sessions(a, b) if calendar.baseline_eligible(d)[0]}
    have = len(want & {d["day"] for d in res["days"]}) / len(want)          # days with a broken tape do not count
    out = {"covered": have, **stats.first_question(mine, [d["day"] for d in res["days"] if d["day"] in keep],
                                                   sum(parts[p]["results"][k]["opportunities"] for p in ("development", "validation")), ins, ev)}
    if have < q["min_coverage"]:
        out["verdict"] = f"NOT ASKED YET: only {have:.1%} of the days it can trade from {a} to {b} are in the data and usable"
    elif not made_up(res["days"]) and (earlier := look(res["config"], ins, sorted(keep), mark(ev, *map(_seen, mine)), "first question")):
        out["verdict"] = f"NOT INDEPENDENT: {len(earlier)} earlier look(s) at this question"
    return out


def build(res: dict, ev: dict, final: bool = False, prop_paths: int = 0) -> dict:
    """`final` opens the sealed days, which is logged unless the data is made up (see `look`)."""
    ins, m, first = config.instrument(res["instrument"]), ev["minimum"], str(ev["split"]["development_from"])
    early = [(d["day"], f"before {first}") for d in res["days"] if d["day"] < first]
    res = {**res, "days": [d for d in res["days"] if d["day"] >= first], "excluded": [*early, *res["excluded"]]}
    parts = by_part(res, ev)
    sealed = set() if final else set(parts["final"])
    seen = [d for d in res["days"] if d["day"] not in sealed]
    trades = [t for d in seen for t in d["trades"]]
    out = {"config": res["config"], "criteria": ev, "instrument": ins.symbol, "days": len(res["days"]), "excluded": res["excluded"],
           "synthetic": made_up(res["days"]), "thresholds_calibrated": ins.calibrated, "splits": {}}
    last = set(parts["final"])
    shown = [t for t in trades if t.day in last]                             # without a single trade there was nothing to see
    earlier = look(res["config"], ins, parts["final"], mark(ev, *map(_seen, shown))) if final and shown and not out["synthetic"] else []
    for part, dd in parts.items():
        if part == "final" and not final:
            out["splits"][part] = {"days": len(dd), "sealed": "open once with --final, after the configuration is frozen"}
            continue
        keep = set(dd)
        out["splits"][part] = _split([d for d in seen if d["day"] in keep], [t for t in trades if t.day in keep], ins, ev)
    if (res["config"]["sha256"], ins.symbol) == (ev["first_question"]["baseline"], ev["first_question"]["market"]):
        out["first_question"] = _first_question(res, parts, out["splits"], trades, ins, ev)     # only the never-tuned baseline
    if final:
        f, dev = out["splits"]["final"]["results"], out["splits"]["development"]["results"]
        enough = lambda k: f[k]["trades"] >= m["trades_final"] and f[k]["trade_days"] >= m["days_final"] and not untested(k, ins)
        ps = {k: f[k]["expectancy_r"]["p"] if enough(k) else 1.0 for k in FAMILY}       # a small lucky sample must not loosen the bar
        ok = stats.holm(ps, ev["criteria"]["alpha"])
        for k, s in f.items():
            s["verdict"] = stats.verdict(s, dev[k]["trades"] if k in dev else 0, ok.get(k, False), ev)
            if untested(k, ins):
                s["verdict"] = "NOT TESTED (its 10 or 40 lots are NQ numbers)"
            elif k not in FAMILY:
                s["verdict"] = "NOT JUDGED (research candidate, outside the 21)"
            elif earlier:
                s["verdict"] = f"NOT INDEPENDENT: {len(earlier)} earlier look(s) at these days"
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


def _seen(t) -> tuple:
    return t.day, t.decision_ts, name(t), t.entry, t.exit, t.net


def is_sealed(day: str, final: bool) -> bool:
    """Whether a recorded day lies in the sealed part of the calendar. Refused unless it is opened on purpose."""
    sealed = stats.part(day, config.evaluation()) == "final"
    if sealed and not final:
        raise DataError(f"{day} is one of the sealed days; --final opens it and logs the look")
    return sealed


def mark(*what) -> str:
    """A fingerprint of what is being looked at. The dates alone cannot show that a tape was repaired or swapped, and the fingerprint
    of the files cannot show criteria that were changed in memory."""
    h = hashlib.sha256()
    for x in what:
        h.update(x if isinstance(x, bytes) else repr(x).encode())
    return h.hexdigest()[:16]


def look(meta: dict, ins, days: list[str], data: str = "", what: str = "sealed days") -> list[dict]:
    """Logs that `days` are about to be judged. Returns the earlier looks that make this one not independent.

    That is every look of the same kind at overlapping days of the same market (a micro counts as its big contract), except an
    exact repeat: same rules, criteria, code, days and `data` (see `mark`)."""
    if not days:
        raise DataError(f"there are no {what} in this data")
    old = [json.loads(x) for x in LOOKS.read_text().splitlines()] if LOOKS.exists() else []
    me = {"what": what, "fingerprint": meta["fingerprint"], "config": meta["name"], "symbol": ins.symbol, "market": ins.micro_of or ins.symbol,
          "days": len(days), "first": days[0], "last": days[-1], "data": data, "opened": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with open(LOOKS, "a") as f:
        f.write(json.dumps(me) + "\n")
    return [o for o in old if (o["what"], o["market"]) == (what, me["market"]) and o["first"] <= me["last"] and me["first"] <= o["last"]
            and any(o[k] != me[k] for k in ("fingerprint", "symbol", "days", "first", "last", "data"))]


def experiments(paths, symbol: str, ev: dict, exam: bool = False, workers: int = 1) -> dict:
    """Parameter sensitivity: every one-change configuration next to the baseline, on development days only."""
    paths, ins = list(paths), config.instrument(symbol)
    days = sorted(str(d) for d, s, kind in map(Tape.peek, paths) if s[:-2] == symbol and kind == "rth")[1:]
    dev, out, empty, fake = stats.split_days(days, ev)["development"], {}, {}, False
    for f in [config.BASELINE, *sorted((config.DIR / "experiments").glob("*.toml"))]:
        res = run_files(paths, config.load(f), ins, exam, workers, only=set(dev))
        fake |= made_up(res["days"])
        s = _split(res["days"], [t for d in res["days"] for t in d["trades"]], ins, ev)["results"]
        out[f.stem] = {k: {"trades": v["trades"], "net": v["net"], **{q: v["expectancy_r"][q] for q in ("mean", "lo", "hi")}}
                       for k, v in s.items() if v["trades"]}
        if not out[f.stem]:
            empty[f.stem] = "; ".join(why for why, _ in Counter(why for _, why in res["excluded"]).most_common(1)) or "no trades"
    return {"split": "development only", "days": len(dev), "instrument": symbol, "synthetic": fake, "no_result": empty, "configs": out}


def export_topstep(trades, path: str, ins) -> None:
    """Trade log for: python -m topstep_sim tradelog <path>. P&L is already net of fees."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "pnl", "mae"])
        for t in trades:
            w.writerow([t.day, round(t.net, 2), round(min(t.mae_ticks * ins.tick_value - ins.fee_rt, t.net, 0), 2)])
