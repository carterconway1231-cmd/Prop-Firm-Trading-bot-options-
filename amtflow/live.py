"""Read-only session observer. It consumes events; it does not connect to anything and cannot place an order.

An event is a dict:  {"k": "t", "ts": ns, "rx": ns, "px": ticks, "sz": n, "side": 1|-1|0}
                or   {"k": "q", "ts": ns, "rx": ns, "bid": ticks, "ask": ticks}
`ts` is the exchange time and `rx` the arrival time here. Rules run on arrival time, because that is what is knowable.
A feed bridge on Carter's own device writes these lines; see docs/amtflow/OPERATING.md.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np

from . import calendar as cal
from .config import instrument
from .observer import MidpointScorer, by_setup
from .profile import Levels, levels
from .signals import SignalEngine
from .tape import DataError, Tape, validate


class LevelStore:
    """Frozen levels on disk, one file per dated contract and session. Written once, never overwritten."""

    def __init__(self, folder: str | Path):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, symbol: str, day: date) -> Path:
        return self.dir / f"{symbol}_{day}.json"

    def save(self, lv: Levels) -> None:
        with open(self.dir / f"{lv.symbol}_{lv.day}.json", "x") as f:
            json.dump(lv.__dict__, f)

    def for_session(self, symbol: str, day: date) -> Levels:
        """Levels for trading `day`: only from the immediately preceding complete session of the same contract."""
        ok, why = cal.baseline_eligible(day)
        if not ok:
            raise DataError(f"{day} is not a baseline day: {why}")
        p = self.path(symbol, cal.step(day, -1))
        if not p.exists():
            raise DataError(f"no profile for {symbol} on {cal.step(day, -1)}: collect it first, do not substitute")
        d = json.loads(p.read_text())
        lv = Levels(**{**d, "hvn": tuple(d["hvn"])})
        if (lv.symbol, lv.day) != (symbol, str(cal.step(day, -1))) or not lv.val <= lv.poc <= lv.vah or lv.volume <= 0:
            raise DataError(f"{p.name} does not hold the levels its name promises")
        return lv


class Observer:
    def __init__(self, symbol: str, day: date, cfg: dict, store: LevelStore):
        self.symbol, self.day, self.cfg, self.store = symbol, day, cfg, store
        self.o, self.c = cal.ns(day, cfg["session"]["open"]), cal.ns(day, cfg["session"]["close"])
        self.trades, self.quotes, self.lag = [], [], []
        self.scorer = MidpointScorer(cfg)
        try:
            self.engine, self.mode = SignalEngine(store.for_session(symbol, day), self.o, self.c, cfg), "observing"
        except DataError as e:
            self.engine, self.mode = None, f"collecting only ({e})"
        self.last_rx = 0

    def on_event(self, e: dict) -> list:
        rx = e["rx"]
        if rx < self.last_rx:
            raise DataError("events must arrive in receive order")
        self.last_rx = rx
        new = self.on_clock(rx)
        if self.o <= rx < self.c:
            self.lag.append(rx - e["ts"])
            if e["k"] == "t":
                self.trades.append((rx, e["px"], e["sz"], e["side"]))
                if self.engine:
                    self.engine.on_trade(rx, e["px"], e["sz"], e["side"])
            else:
                self.quotes.append((rx, e["bid"], e["ask"]))
                self.scorer.on_quote(rx, e["bid"], e["ask"])
        return new

    def on_clock(self, now: int) -> list:
        new = self.engine.on_clock(now) if self.engine else []
        for o in new:
            self.scorer.add(o)
        return new

    def finish(self) -> dict:
        """Close the session: score it, validate it, and store its profile only if it was complete."""
        self.on_clock(self.c)
        self.scorer.finish()
        t, q = (np.array(x, np.int64).reshape(-1, w) for x, w in ((self.trades, 4), (self.quotes, 3)))
        tape = Tape(self.symbol, self.day, *t.T, *q.T, source="live observer")
        check, saved = validate(tape), ""
        if check["ok_profile"]:
            try:
                self.store.save(levels(tape, self.cfg["profile"]["value_area_pct"]))
                saved = "stored"
            except FileExistsError:
                saved = "already stored, left unchanged"
        lag = np.array(self.lag) / 1e6
        return {"day": str(self.day), "symbol": self.symbol, "mode": self.mode, "data": check, "profile": saved,
                "feed_latency_ms": {"median": float(np.median(lag)), "p99": float(np.quantile(lag, .99))} if len(lag) else None,
                "opportunities": [o.to_dict() for o in self.engine.opportunities] if self.engine else [],
                "excluded": "" if check["ok_signals"] else "the session is not usable: " + "; ".join(check["errors"]),
                "comparison": by_setup(self.scorer.all) if self.engine and check["ok_signals"] else None, "ambiguous": self.scorer.ambiguous,
                "thresholds_calibrated": instrument(self.symbol[:-2]).calibrated,       # the 10 and 40 lots are NQ numbers
                "note": "midpoint moves, not trading profit"}
