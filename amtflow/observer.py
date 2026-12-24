"""Forward test scoring: direction-adjusted midpoint change over 60 seconds, Price vs Reward. Not profit."""
from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, median

import numpy as np

MS = 1_000_000


@dataclass
class Score:
    decision_ts: int
    side: int
    signals: dict
    status: str = "pending"             # pending -> scored | missing_start | missing_end
    start_ts: int | None = None
    start_mid: float | None = None
    end_ts: int | None = None
    move_ticks: float | None = None


class MidpointScorer:
    """Feed it every quote in time order. Works the same live and on replay."""

    def __init__(self, cfg: dict):
        self.o, self.max_spread = cfg["observer"], cfg["execution"]["max_spread_ticks"]
        self.open: list[Score] = []
        self.all: list[Score] = []

    def add(self, opp) -> None:
        if opp.signals.get("price") and not opp.ambiguous:
            s = Score(opp.decision_ts, opp.side, dict(opp.signals))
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
    cut = [s for s in scores if not s.signals.get(variation)]
    out = {"price_all": _stats(scores), f"{variation}_retained": _stats(kept), f"{variation}_rejected": _stats(cut)}
    if not scores:
        out["verdict"] = "no signals: no evidence either way"
    elif not cut:
        out["verdict"] = "identical selections: this session gives no evidence distinguishing the two"
    else:
        out["verdict"] = "descriptive only until the pre-registered sample size is reached"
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
