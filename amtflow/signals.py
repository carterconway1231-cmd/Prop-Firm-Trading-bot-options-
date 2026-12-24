"""The mechanical signal engine: 3 setups x 7 confirmations, one minute at a time.

Fed by events (`on_trade`, `on_clock`), so replay and live use the same code. It never sees a trade after the
minute it is deciding. Short setups at VAH are written out; longs are the same rules on mirrored prices
(price -> -price, buy <-> sell), so there is one copy of the logic.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field

import numpy as np

from .orderflow import MIN
from .profile import Levels, value_area
from .tape import BUY, SELL, UNKNOWN

VARIATIONS = ("price", "reward", "absorption", "trapped", "exhaustion", "absorption_trapped", "large_trade")
CANDIDATES = ("reward_delta", "time_exhaustion")            # measured next to the 21, never part of them
NQ_SIZES = ("absorption", "absorption_trapped", "large_trade")      # these use the 10- or 40-lot number, made for NQ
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
    unsure: bool = False        # live only: the feed was silent shortly before (see SignalEngine.silence)
    extra: dict[str, bool] = field(default_factory=dict)    # research candidates; never part of the baseline 21
    candle_poc: int | None = None       # busiest price of the confirmation minute (ties: lower)
    lv: Levels | None = None    # only with a developing profile: the levels in force at this decision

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
    size, last = 0, None
    for i in range(last_reward):                        # one transaction: one print, or with join_prints all prints of one order
        if side[i] != BUY or px[i] < top:
            last = None
            continue
        size = size + sz[i] if c["join_prints"] and last == ts[i] else sz[i]
        last = ts[i]
        if i >= i0 and size >= c["large_trade_contracts"]:
            out["large_trade"] = True
            break
    return out, True


def candidates(px, sz, side, ts, sig: dict, c: dict) -> dict[str, bool]:
    """Research alternatives for a price-confirmed SHORT, registered 2026-12-24 before any outcome was read.

    reward_delta: after the first high, aggressive selling outweighs aggressive buying. The baseline Reward asks for
    one sell print anywhere 3+ ticks below the high, which real tape almost always has.
    time_exhaustion: Reward, plus aggressive buying that shrinks strictly over the three 2-second windows ending at the
    first high, each window above zero (the baseline Exhaustion does the same across three price rows)."""
    if UNKNOWN in side:
        return {"reward_delta": False, "time_exhaustion": False}
    i0 = px.index(max(px))
    w, v = c["absorption_window_ms"] * 1_000_000, [0, 0, 0]
    for t, z, s in zip(ts[:i0 + 1], sz, side):
        k = (ts[i0] - t) // w                           # 0 = the window that ends at the high
        if s == BUY and k < 3:
            v[k] += z
    return {"reward_delta": sum(z * s for z, s in zip(sz[i0 + 1:], side[i0 + 1:])) < 0,
            "time_exhaustion": sig["reward"] and v[2] > v[1] > v[0] > 0}


class SignalEngine:
    """One session, one instrument, levels frozen before the open.

    Two experiments change that: a developing profile replaces the levels each minute from today's finished minutes,
    and decide = "first_trade" does not wait for the minute close. Both still use only what has already printed."""

    def __init__(self, levels: Levels, open_ns: int, close_ns: int, cfg: dict):
        if open_ns % MIN or close_ns % MIN:
            raise ValueError("session must start and end on a minute")
        if cfg["confirm"]["decide"] not in ("close", "first_trade"):
            raise ValueError(cfg["confirm"]["decide"])
        self.dev, self.pct, self.vol = cfg["profile"]["developing_after_min"], cfg["profile"]["value_area_pct"], Counter()
        self.lv, self.open, self.close = None if self.dev else levels, open_ns, close_ns
        self.x, self.c = cfg["context"], cfg["confirm"]
        self.fast = self.c["decide"] == "first_trade"
        self.fired: dict[str, set] = {}                 # first_trade only: what each touched level already gave this minute
        self.minute = open_ns
        self.buf: list[tuple[int, int, int, int]] = []
        self.closes: list[int | None] = []              # one per elapsed minute; None = no trade
        self.quiet = {"VAH": 10 ** 9, "VAL": 10 ** 9}   # complete minutes without a print in the zone
        self.unsure: dict[str, int] = {}                # after a silence: complete quiet minutes since, per level
        self.last_ts = open_ns
        self.opportunities: list[Opportunity] = []

    def on_trade(self, ts: int, px: int, sz: int, side: int) -> list[Opportunity]:
        if ts < self.open:
            return []                                   # premarket: not part of this session
        if ts < self.last_ts:
            raise ValueError("trade out of order")
        out = self.on_clock(ts)
        if self.open <= ts < self.close:
            self.buf.append((ts, px, sz, side))
            if self.fast and self.lv:
                out += self._intrabar(ts, px)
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
        self.minute, self.buf, self.fired = end, [], {}
        found = []
        for name, L in (("VAH", self.lv.vah), ("VAL", self.lv.val)) if self.lv else ():
            touched = any(abs(p - L) <= self.x["contact_ticks"] for _, p, _, _ in buf)
            unsure = name in self.unsure
            if unsure:
                self.unsure[name] = 0 if touched else self.unsure[name] + 1
                if self.unsure[name] >= max(self.x["rearm_minutes"], self.x["closes_required"]):
                    del self.unsure[name]
            if not touched:
                self.quiet[name] += 1
                continue
            o = self._evaluate(name, L, buf, end) if self.quiet[name] >= self.x["rearm_minutes"] else None
            # The re-arm clock only starts after an attempt, but any print in the zone restarts it.
            if o:
                o.unsure = unsure
                found.append(o)
                self.quiet[name] = 0
            elif self.quiet[name] < self.x["rearm_minutes"]:
                self.quiet[name] = 0
        if len(found) == 2 and found[0].side != found[1].side and all(o.signals.get("price") for o in found):
            for o in found:
                o.ambiguous = True
        self.closes.append(buf[-1][1] if buf else None)
        if self.fast:
            found = []                                  # already decided print by print
        if self.dev:
            self._develop(buf, end)
        self.opportunities += found
        return found

    def silence(self) -> None:
        """The feed was silent: a close, a touch or a whole attempt may be missing. Signals are marked as unsure until the level has
        been quiet for long enough again. The minute in progress does not count."""
        self.unsure = dict.fromkeys(self.quiet, -1)

    def _develop(self, buf: list, end: int) -> None:
        for _, p, z, _ in buf:
            self.vol[p] += z
        if self.vol and end - self.open >= self.dev * MIN:
            lo, hi = min(self.vol), max(self.vol)
            v = np.array([self.vol[p] for p in range(lo, hi + 1)])
            self.lv = Levels(*value_area(lo, v, self.pct), int(v.sum()))

    def _intrabar(self, now: int, px: int) -> list[Opportunity]:
        out = []
        for name, L in (("VAH", self.lv.vah), ("VAL", self.lv.val)):
            if self.quiet[name] < self.x["rearm_minutes"]:
                continue
            if abs(px - L) <= self.x["contact_ticks"]:
                self.fired.setdefault(name, set())      # first contact of this minute
            if name not in self.fired:
                continue
            o = self._evaluate(name, L, self.buf, now)
            if o:
                o.unsure = name in self.unsure
                new = {v for v, hit in {**o.signals, **o.extra}.items() if hit and (o.setup, v) not in self.fired[name]}
                if new:
                    self.fired[name] |= {(o.setup, v) for v in new}
                    o.signals = {v: v in new for v in o.signals}
                    o.extra = {v: v in new for v in o.extra}
                    out.append(o)
        self.opportunities += out
        return out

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
        o = Opportunity(name, L, side, ts[0], end, "", m * hi, m * close, {v: False for v in VARIATIONS},
                        lv=self.lv if self.dev else None)
        if any(m * p > lev for _, p, _, _ in buf[:i]):  # it jumped the zone, so the contact came from the wrong side
            o.reason = "traded beyond before contact"
            return o
        o.setup = "C" if not rotation else "B" if hi > lev else "A"
        if close > lev - self.c["close_beyond_ticks"]:
            o.reason = "close not beyond boundary"
        elif hi - close < self.c["response_ticks"]:
            o.reason = "response too small"
        else:
            o.signals, o.of_valid = confirmations(px, sz, sd, ts, max(m * buf[0][1], close), self.c)
            o.extra = candidates(px, sz, sd, ts, o.signals, self.c)
            vol = Counter()
            for _, p, z, _ in buf:
                vol[p] += z
            o.candle_poc = min(vol, key=lambda p: (-vol[p], p))
        return o


class Ear:
    """Knows when the feed, or its trades, fell silent, and tells the signal engine. The loop and the observer share it.

    Trades can stop while quotes keep coming. The two real days never paused longer than 4.9 (NQ) and 8.3 seconds (ES)."""

    def __init__(self, engine: SignalEngine, heartbeat: int, quiet: int = 15 * 10 ** 9):
        self.engine, self.hb, self.quiet = engine, heartbeat, quiet
        self.heard = self.last_trade = engine.open      # so a feed that starts late counts as silent since the open
        self.silences, self.untold = 0, False           # `untold`: a silence the engine does not know of yet

    def hear(self, ts: int, trade: bool = False) -> None:
        if ts < self.engine.open:
            return
        if ts - self.heard > self.hb or trade and ts - self.last_trade > self.quiet:
            self.silences, self.untold = self.silences + 1, True
        self.heard = ts
        if trade:
            self.last_trade = ts

    def tell(self, opportunities: list[Opportunity]) -> None:
        """Called after the engine, which first has to close the minutes that passed meanwhile."""
        if self.untold:
            self.engine.silence()
            self.untold = False
            for o in opportunities:
                o.unsure = True

    def doubts(self, o: Opportunity, now: int) -> bool:
        """May something be missing behind this signal? A developing profile uses the whole day, so there one silence is enough."""
        return o.unsure or bool(self.engine.dev and self.silences) or now - self.last_trade > self.quiet or now - self.heard > self.hb


def run_tape(tape, levels: Levels, cfg: dict) -> list[Opportunity]:
    from . import calendar as cal
    e = SignalEngine(levels, cal.ns(tape.day, cfg["session"]["open"]), cal.ns(tape.day, cfg["session"]["close"]), cfg)
    for r in zip(tape.t_ts.tolist(), tape.t_px.tolist(), tape.t_sz.tolist(), tape.t_side.tolist()):
        e.on_trade(*r)
    e.on_clock(e.close)
    return e.opportunities
