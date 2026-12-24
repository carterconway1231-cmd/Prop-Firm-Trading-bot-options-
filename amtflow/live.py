"""Read-only session observer. It consumes events; it does not connect to anything and cannot place an order.

An event is a dict:  {"c": "NQH7", "k": "t", "ts": ns, "rx": ns, "px": ticks, "sz": n, "side": 1|-1|0}
                or   {"c": "NQH7", "k": "q", "ts": ns, "rx": ns, "bid": ticks, "ask": ticks}
`c` is the dated contract, `ts` the exchange time and `rx` the arrival time here. Rules run on arrival time, because that is what is knowable.
`feed/topstepx.py` writes these lines, on the owner's own computer only; see docs/amtflow/OPERATING.md.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np

from . import calendar as cal
from .config import instrument
from .observer import MS, MidpointScorer, by_setup
from .orderflow import MIN
from .profile import Levels, levels
from .signals import Ear, SignalEngine
from .tape import DataError, Tape, validate

LATE_S, LATE = 5, 0.01                  # more than 1% of the trades over 5 seconds from their exchange time: not a live day


def events(t: Tape):
    """The event lines of a tape that `observe --tape` kept, for running a day again with a newer program. Exchange times are not in it."""
    n, ts = len(t.q_ts), np.concatenate([t.q_ts, t.t_ts])
    for i in np.argsort(ts, kind="stable").tolist():            # quotes before trades at one instant
        e = {"c": t.symbol, "ts": int(ts[i]), "rx": int(ts[i])}
        yield {"k": "q", **e, "bid": int(t.q_bid[i]), "ask": int(t.q_ask[i])} if i < n else \
            {"k": "t", **e, "px": int(t.t_px[i - n]), "sz": int(t.t_sz[i - n]), "side": int(t.t_side[i - n])}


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
        self.ear = Ear(self.engine, cfg["execution"]["max_quote_age_ms"] * MS) if self.engine else None
        self.last_rx = 0

    def on_event(self, e: dict) -> list:
        rx = e["rx"]
        if e.get("c") != self.symbol:
            raise DataError(f"this is the day of {self.symbol}, but the feed sends {e.get('c', 'lines without a contract')}")
        if rx < self.last_rx:
            raise DataError("events must arrive in receive order")
        self.last_rx = rx
        new = self.on_clock(rx - rx % MIN)                      # a minute ends on time, also when the next event comes late
        if self.ear:
            self.ear.hear(rx, trade=e["k"] == "t")
            self.ear.tell(())
        if self.o <= rx < self.c:
            if e["k"] == "t":
                self.lag.append(rx - e["ts"])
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
            self.scorer.add(o, self.ear.doubts(o, now))
        return new

    def finish(self, tape_file: str | None = None) -> dict:
        """Close the session: score it, validate it, and store its profile only if it was complete. `tape_file` keeps the raw events too."""
        self.on_clock(self.c)
        self.scorer.finish()
        t, q = (np.array(x, np.int64).reshape(-1, w) for x, w in ((self.trades, 4), (self.quotes, 3)))
        tape = Tape(self.symbol, self.day, *t.T, *q.T, source="live observer")
        check, saved, lag = validate(tape), "", np.array(self.lag) / 1e6
        if len(lag) and (late := (abs(lag) > LATE_S * 1000).mean()) > LATE:
            check["errors"].append(f"{late:.0%} of the trades came more than {LATE_S} seconds away from their exchange time: a late feed, or this computer's clock is wrong")
            check["ok_profile"] = check["ok_signals"] = False
        elif tape_file:                                         # a late tape would pass every check later, because it does not hold the exchange times
            tape.save(tape_file)
        if check["ok_profile"]:
            try:
                self.store.save(levels(tape, self.cfg["profile"]["value_area_pct"]))
                saved = "stored"
            except FileExistsError:
                saved = "already stored, left unchanged"
        return {"day": str(self.day), "symbol": self.symbol, "fingerprint": self.cfg["meta"]["fingerprint"], "mode": self.mode, "data": check, "profile": saved,
                "feed_latency_ms": {"median": float(np.median(lag)), "p99": float(np.quantile(lag, .99))} if len(lag) else None,
                "opportunities": [o.to_dict() for o in self.engine.opportunities] if self.engine else [],
                "excluded": "" if check["ok_signals"] else "the session is not usable: " + "; ".join(check["errors"]),
                "comparison": by_setup(self.scorer.all) if self.engine and check["ok_signals"] else None,
                "scores": [asdict(s) for s in self.scorer.all], "ambiguous": self.scorer.ambiguous, "after_silence": self.scorer.after_silence,
                "thresholds_calibrated": instrument(self.symbol[:-2]).calibrated,       # the 10 and 40 lots are NQ numbers
                "note": "midpoint moves, not trading profit"}
