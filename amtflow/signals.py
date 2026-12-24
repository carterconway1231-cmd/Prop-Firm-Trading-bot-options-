"""The mechanical signal engine: 3 setups x 7 confirmations, one minute at a time.

Fed by events (`on_trade`, `on_clock`), so replay and live use the same code. It never sees a trade after the
minute it is deciding. Short setups at VAH are written out; longs are the same rules on mirrored prices
(price -> -price, buy <-> sell), so there is one copy of the logic.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .orderflow import MIN
from .profile import Levels
from .tape import BUY, SELL, UNKNOWN

VARIATIONS = ("price", "reward", "absorption", "trapped", "exhaustion", "absorption_trapped", "large_trade")
SETUPS = {"A": "edge_rejection", "B": "failed_extension", "C": "continuation"}


@dataclass
class Opportunity:
    """One qualifying contact with a level, resolved at its minute close."""
    level: str                  # "VAH" or "VAL"
    level_px: int
    side: int                   # +1 long, -1 short (intended direction)
    contact_ts: int
    decision_ts: int            # the minute boundary; nothing later was used
    setup: str                  # A, B, C, or "" when no setup's price shape is present
    extreme: int                # post-contact adverse extreme
    close: int
    signals: dict[str, bool] = field(default_factory=dict)
    reason: str = ""
    of_valid: bool = True       # False when any post-contact trade has no aggressor side
    ambiguous: bool = False     # both levels fired opposite signals in one minute

    def to_dict(self) -> dict:
        return asdict(self)


def confirmations(px, sz, side, ts, body_top: int, c: dict) -> tuple[dict[str, bool], bool]:
    """Order-flow variations for a SHORT, given post-contact trades in event order. Price rule already passed."""
    out = {v: False for v in VARIATIONS}
    out["price"] = True
    if UNKNOWN in side:
        return out, False                               # unknown aggressor invalidates every order-flow variation
    h = max(px)
    i0 = px.index(h)                                    # first occurrence of the high
    top = h - (c["rows"] - 1)                           # lowest of the highest three rows
    reward_max = h - c["response_ticks"]
    rewards = [i for i in range(i0 + 1, len(px)) if side[i] == SELL and px[i] <= reward_max]
    if not rewards:
        return out, True
    last_reward = rewards[-1]                           # a condition met at k is rewarded if any reward comes after k
    out["reward"] = True

    cum, end = 0, ts[i0] + c["absorption_window_ms"] * 1_000_000
    for i in range(i0, last_reward):
        if ts[i] > end:
            break
        if side[i] == BUY and px[i] >= top:
            cum += sz[i]
            if cum >= c["absorption_contracts"]:
                out["absorption"] = True
                break
    rows = range(h, top - 1, -1)
    delta = {p: 0 for p in rows}
    buys = {p: 0 for p in rows}
    for p, z, s in zip(px, sz, side):
        if p >= top:
            delta[p] += z * s
            if s == BUY:
                buys[p] += z
    out["trapped"] = any(p > body_top and d > 0 for p, d in delta.items())
    seq = [buys[p] for p in sorted(buys)]               # approaching the high
    out["exhaustion"] = all(v > 0 for v in seq) and all(a > b for a, b in zip(seq, seq[1:]))
    out["absorption_trapped"] = out["absorption"] and out["trapped"]
    out["large_trade"] = any(side[i] == BUY and px[i] >= top and sz[i] >= c["large_trade_contracts"]
                             for i in range(i0, last_reward))
    return out, True


class SignalEngine:
    """One session, one instrument, levels frozen before the open."""

    def __init__(self, levels: Levels, open_ns: int, close_ns: int, cfg: dict):
        if open_ns % MIN or close_ns % MIN:
            raise ValueError("session must start and end on a minute")
        self.lv, self.open, self.close = levels, open_ns, close_ns
        self.x, self.c = cfg["context"], cfg["confirm"]
        self.minute = open_ns
        self.buf: list[tuple[int, int, int, int]] = []
        self.closes: list[int | None] = []              # one per elapsed minute; None = no trade
        self.quiet = {"VAH": 10 ** 9, "VAL": 10 ** 9}   # complete minutes without a print in the zone
        self.last_ts = open_ns
        self.opportunities: list[Opportunity] = []

    def on_trade(self, ts: int, px: int, sz: int, side: int) -> list[Opportunity]:
        if ts < self.last_ts:
            raise ValueError("trade out of order")
        out = self.on_clock(ts)
        if self.open <= ts < self.close:
            self.buf.append((ts, px, sz, side))
        return out

    def on_clock(self, now: int) -> list[Opportunity]:
        """Close every minute that ended at or before `now`."""
        self.last_ts = max(self.last_ts, now)
        out = []
        while self.minute < self.close and now >= self.minute + MIN:
            out += self._close_minute()
        return out

    def _close_minute(self) -> list[Opportunity]:
        end, buf = self.minute + MIN, self.buf
        self.minute, self.buf = end, []
        found = []
        for name, L in (("VAH", self.lv.vah), ("VAL", self.lv.val)):
            touched = any(abs(p - L) <= self.x["contact_ticks"] for _, p, _, _ in buf)
            if not touched:
                self.quiet[name] += 1
                continue
            o = self._evaluate(name, L, buf, end) if self.quiet[name] >= self.x["rearm_minutes"] else None
            # The re-arm clock only starts after an attempt, but any print in the zone restarts it.
            if o:
                found.append(o)
                self.quiet[name] = 0
            elif self.quiet[name] < self.x["rearm_minutes"]:
                self.quiet[name] = 0
        if len(found) == 2 and found[0].side != found[1].side and all(o.signals.get("price") for o in found):
            for o in found:
                o.ambiguous = True
        self.closes.append(buf[-1][1] if buf else None)
        self.opportunities += found
        return found

    def _evaluate(self, name: str, L: int, buf: list, end: int) -> Opportunity | None:
        n = self.x["closes_required"]
        prev = self.closes[-n:]
        if len(prev) < n or None in prev or abs(prev[-1] - L) < self.x["min_distance_ticks"]:
            return None
        if all(self.lv.val < p < self.lv.vah for p in prev):
            rotation = True
        elif all(p > L for p in prev) if name == "VAH" else all(p < L for p in prev):
            rotation = False
        else:
            return None
        side = (-1 if name == "VAH" else 1) if rotation else (1 if name == "VAH" else -1)

        m = 1 if side == -1 else -1                     # mirror longs into shorts
        i = next(k for k, (_, p, _, _) in enumerate(buf) if abs(p - L) <= self.x["contact_ticks"])
        ts = [t for t, _, _, _ in buf[i:]]
        px = [m * p for _, p, _, _ in buf[i:]]
        sz = [z for _, _, z, _ in buf[i:]]
        sd = [m * s for _, _, _, s in buf[i:]]
        lev, hi, close = m * L, max(px), px[-1]
        o = Opportunity(name, L, side, ts[0], end, "", m * hi, m * close, {v: False for v in VARIATIONS})
        if not rotation:
            o.setup = "C"
        elif hi > lev:
            o.setup = "B"
        elif max(m * p for _, p, _, _ in buf) <= lev:
            o.setup = "A"
        else:
            o.reason = "traded beyond before contact"
            return o
        if close > lev - self.c["close_beyond_ticks"]:
            o.reason = "close not beyond boundary"
        elif hi - close < self.c["response_ticks"]:
            o.reason = "response too small"
        else:
            o.signals, o.of_valid = confirmations(px, sz, sd, ts, max(m * buf[0][1], close), self.c)
        return o


def run_tape(tape, levels: Levels, cfg: dict) -> list[Opportunity]:
    from . import calendar as cal
    e = SignalEngine(levels, cal.ns(tape.day, cfg["session"]["open"]), cal.ns(tape.day, cfg["session"]["close"]), cfg)
    for r in zip(tape.t_ts.tolist(), tape.t_px.tolist(), tape.t_sz.tolist(), tape.t_side.tolist()):
        e.on_trade(*r)
    e.on_clock(e.close)
    return e.opportunities
