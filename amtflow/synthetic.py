"""Made-up tapes for testing the software. Every tape says synthetic=True. Never evidence of anything."""
from __future__ import annotations

from datetime import date

import numpy as np

from . import calendar as cal
from .tape import Tape, window


def session(day: date, symbol: str = "NQH4", start: int = 70_000, seed: int = 0, per_second: float = 4.0,
            pull: float = 0.0, kind: str = "rth", rough: bool = False) -> Tape:
    """A random-walk session with no built-in edge. `pull` > 0 adds mean reversion to the start price.

    `rough` adds what real tapes do: jumps over several prices, many prints at one instant and exactly on the minute,
    quotes that arrive just after the trade, and a few trades without a known aggressor."""
    rng = np.random.default_rng(seed)
    o, c = window(day, kind)
    n = int((c - o) / 1e9 * per_second)
    ts = np.sort(rng.integers(o, c - 1_000_000, n))
    step = rng.choice([-1, 0, 1], n, p=[0.25, 0.5, 0.25])
    if rough:
        more = np.random.default_rng([seed, 1])
        ts = ts // 50_000_000 * 50_000_000
        step = step + (more.random(n) < 0.02) * more.integers(-9, 10, n)
    if pull:
        mid = np.empty(n, np.int64)
        x = start
        u = rng.random(n)
        for i in range(n):
            x += step[i] - (1 if u[i] < pull * (x - start) else -1 if u[i] < pull * (start - x) else 0)
            mid[i] = x
    else:
        mid = start + np.cumsum(step)
    side = np.where(rng.random(n) < 0.5, 1, -1)
    bid, ask = mid, mid + 1
    px = np.where(side > 0, ask, bid)
    size = np.minimum(1 + rng.geometric(0.35, n), 200) + (rng.random(n) < 0.003) * 45
    if rough:
        side = np.where(more.random(n) < 0.0005, 0, side)
        return Tape(symbol, day, ts, px, size, side, np.r_[o, ts[:-1] + 1_000_000], bid, ask, "synthetic rough walk", True, kind)
    # The quote is published just before the trade that hits it.
    return Tape(symbol, day, ts, px, size, side, ts - 1000, bid, ask, "synthetic random walk", True, kind)


def days(n: int, first: date = date(2023, 1, 9), **kw) -> list[Tape]:
    """Two seeds never share a day. They once did: seeds 3 to 6 looked like four checks and were one."""
    out, d, px = [], first, 48_000
    root = kw.pop("root", "NQ")
    seed = kw.pop("seed", 0)
    while len(out) < n:
        if cal.is_session(d) and not cal.is_early_close(d):
            t = session(d, cal.front_contract(root, d), px, 1000 * seed + len(out), **kw)
            px = int(t.t_px[-1])
            out.append(t)
        d = cal.step(d, 1)
    return out
