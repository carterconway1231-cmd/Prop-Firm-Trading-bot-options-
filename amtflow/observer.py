"""Forward test scoring: direction-adjusted midpoint change over 60 seconds, Price vs Reward. Not profit."""
from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, median

import numpy as np

from . import stats
from .tape import DataError

MS = 1_000_000


@dataclass
class Score:
    decision_ts: int
    side: int
    signals: dict
    setup: str = ""
    judged: bool = True                 # False: a trade without a known side, so the order-flow filters could not decide
    status: str = "pending"             # pending -> scored | missing_start | missing_end
    start_ts: int | None = None
    start_mid: float | None = None
    end_ts: int | None = None
    move_ticks: float | None = None


@dataclass
class Move:
    """One scored signal of the forward test, in the shape the statistics expect of a trade: `r` is the move in ticks."""
    day: str
    decision_ts: int
    level: int
    r: float
    reward: bool
    judged: bool


class MidpointScorer:
    """Feed it every quote in time order. Works the same live and on replay."""

    def __init__(self, cfg: dict):
        self.o, self.max_spread = cfg["observer"], cfg["execution"]["max_spread_ticks"]
        self.open: list[Score] = []
        self.all: list[Score] = []
        # Not scored, but counted: both edges fired against each other, or the feed was silent shortly before. The loop trades neither.
        self.ambiguous = self.after_silence = 0

    def add(self, opp, doubtful: bool = False) -> None:
        if opp.signals.get("price") and opp.ambiguous:
            self.ambiguous += 1
        elif opp.signals.get("price") and doubtful:
            self.after_silence += 1
        elif opp.signals.get("price"):
            s = Score(opp.decision_ts, opp.side, dict(opp.signals), opp.setup, opp.of_valid)
            self.open.append(s)
            self.all.append(s)

    def on_quote(self, ts: int, bid: int, ask: int) -> None:
        for s in self.open[:]:
            first = s.start_mid is None
            due = s.decision_ts + self.o["latency_ms"] * MS if first else s.start_ts + self.o["horizon_s"] * 1000 * MS
            if ts < due:
                continue
            if ts > due + self.o["max_wait_ms"] * MS:
                s.status = "missing_start" if first else "missing_end"
                self.open.remove(s)
            elif 0 < ask - bid <= self.max_spread:
                if first:
                    s.start_ts, s.start_mid = ts, (bid + ask) / 2
                else:
                    s.end_ts, s.status = ts, "scored"
                    s.move_ticks = s.side * ((bid + ask) / 2 - s.start_mid)
                    self.open.remove(s)

    def finish(self) -> None:
        for s in self.open:
            s.status = "missing_start" if s.start_mid is None else "missing_end"
        self.open = []


def _stats(xs: list[Score]) -> dict:
    m = [s.move_ticks for s in xs if s.status == "scored"]
    return {"signals": len(xs), "scored": len(m), "missing": len(xs) - len(m), "positive": sum(v > 0 for v in m),
            "negative": sum(v < 0 for v in m), "flat": sum(v == 0 for v in m),
            "mean_ticks": round(mean(m), 3) if m else None, "median_ticks": median(m) if m else None}


def compare(scores: list[Score], variation: str = "reward") -> dict:
    kept = [s for s in scores if s.signals.get(variation)]
    cut = [s for s in scores if s.judged and not s.signals.get(variation)]
    out = {"price_all": _stats(scores), f"{variation}_retained": _stats(kept), f"{variation}_rejected": _stats(cut)}
    if not scores:
        out["verdict"] = "no signals: no evidence either way"
    elif not cut:
        out["verdict"] = "identical selections: this session gives no evidence distinguishing the two"
    else:
        out["verdict"] = "one session proves nothing: `forward` judges the pooled days against config/forward.toml"
    return out


def by_setup(scores: list[Score]) -> dict:
    """Price against Reward for each setup on its own. B is the priority strategy; mixing them would blur it."""
    return {s: compare([x for x in scores if x.setup == s]) for s in "BAC"}


def pool(reports: list[dict], rule: dict, ev: dict) -> dict:
    """The forward test over the saved files of many days. `rule` is config/forward.toml, written before the first live day.

    The verdict uses the days up to the first one on which both minimums are met, so looking again later cannot change it."""
    if len({r["day"] for r in reports}) < len(reports):
        raise DataError("the same day is in there twice")
    if {r["symbol"][:-2] for r in reports} - {rule["market"]} or len(versions := {r["fingerprint"] for r in reports}) > 1:
        raise DataError(f"only {rule['market']} days seen by one and the same version of rules and program belong together; "
                        "after an update run every day again with `observe --replay`")
    usable, s, days = [r for r in sorted(reports, key=lambda r: r["day"]) if r["comparison"] is not None], [], set()
    for r in usable:
        if len(s) >= rule["min_signals"] and len(days) >= rule["min_days"]:
            break
        new = [Move(r["day"], x["decision_ts"], x["side"], x["move_ticks"], x["signals"]["reward"], x["judged"]) for x in r["scores"]
               if x["setup"] == rule["setup"] and x["status"] == "scored"]
        s, days = s + new, days | {t.day for t in new}
    out = {"sessions": len(reports), "usable": len(usable), "signals": len(s), "days": len(days), "last_day": max(days, default=None), "rule": rule,
           "fingerprint": "".join(versions)}
    if not s:
        return {**out, "verdict": "NOT STARTED: no scored signal yet"}
    e = stats.cluster_mean(s, ev["criteria"]["bootstrap_paths"])
    x = stats.incremental([t for t in s if t.judged], {(t.decision_ts, t.level) for t in s if t.reward}, {**ev, "incremental": rule})
    out |= {"move_ticks": {k: e[k] for k in ("mean", "lo", "hi")}, "smallest_provable_ticks": stats.detectable(e, 0.025),
            "reward_vs_price": {k.replace("mean_r", "ticks"): v for k, v in x.items()} | {"note": x["note"].replace("trades", "signals")}}
    if len(s) < rule["min_signals"] or len(days) < rule["min_days"]:
        out["verdict"] = f"TOO EARLY: {len(s)} of {rule['min_signals']} signals on {len(days)} of {rule['min_days']} days. No average here is a result yet"
    else:
        out["verdict"] = ("price moved the expected way" if e["lo"] > 0 else "price moved the wrong way" if e["hi"] < 0 else "no clear direction") \
            + ". This is a midpoint move, not profit"
    return out


def replay(tape, opps, cfg) -> list[Score]:
    """Score a finished tape. Only quotes near each signal are visited."""
    sc = MidpointScorer(cfg)
    for o in opps:
        one = MidpointScorer(cfg)
        one.add(o)
        i = int(np.searchsorted(tape.q_ts, o.decision_ts))
        while one.open and i < len(tape.q_ts):
            one.on_quote(int(tape.q_ts[i]), int(tape.q_bid[i]), int(tape.q_ask[i]))
            i += 1
        one.finish()
        sc.all += one.all
    return sc.all
