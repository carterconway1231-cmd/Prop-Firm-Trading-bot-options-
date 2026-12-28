"""Footprint and delta calculations from trades with a known aggressor."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .tape import BUY, SELL, Tape

MIN = 60_000_000_000


@dataclass
class Footprint:
    start: int
    open: int
    high: int
    low: int
    close: int
    buy: dict[int, int]         # price -> aggressive buy volume
    sell: dict[int, int]        # price -> aggressive sell volume
    unknown: int

    @property
    def delta(self) -> int:
        return sum(self.buy.values()) - sum(self.sell.values())

    def row_delta(self, p: int) -> int:
        return self.buy.get(p, 0) - self.sell.get(p, 0)

    @property
    def poc(self) -> int:
        """Candle POC; ties go to the lower price."""
        v = {p: self.buy.get(p, 0) + self.sell.get(p, 0) for p in self.buy.keys() | self.sell.keys()}
        return min(v, key=lambda p: (-v[p], p))


def footprint(ts, px, sz, side, start: int) -> Footprint:
    buy, sell, unk = {}, {}, 0
    for p, z, s in zip(px.tolist(), sz.tolist(), side.tolist()):
        if s == BUY:
            buy[p] = buy.get(p, 0) + z
        elif s == SELL:
            sell[p] = sell.get(p, 0) + z
        else:
            unk += z
    return Footprint(start, int(px[0]), int(px.max()), int(px.min()), int(px[-1]), buy, sell, unk)


def footprints(t: Tape, minutes: int = 1) -> list[Footprint]:
    b = t.t_ts // (MIN * minutes)
    cuts = np.flatnonzero(np.diff(b)) + 1
    out = []
    for idx in np.split(np.arange(len(b)), cuts):
        s = slice(idx[0], idx[-1] + 1)
        out.append(footprint(t.t_ts[s], t.t_px[s], t.t_sz[s], t.t_side[s], int(b[idx[0]]) * MIN * minutes))
    return out


def cvd(t: Tape) -> np.ndarray:
    return np.cumsum(t.t_sz * t.t_side)


def stacked_imbalances(f: Footprint, ratio: float = 3.0, min_vol: int = 10, stack: int = 3) -> dict:
    """Diagonal imbalances: buys at p vs sells at p-1 (and the mirror), at least `stack` rows in a row."""
    def runs(rows):
        out, cur = [], []
        for p in sorted(rows):
            cur = cur + [p] if cur and p == cur[-1] + 1 else [p]
            if len(cur) == stack:
                out.append(cur)
            elif len(cur) > stack:
                out[-1] = cur
        return [(r[0], r[-1]) for r in out]
    up = [p for p, v in f.buy.items() if v >= min_vol and v >= ratio * f.sell.get(p - 1, 0)]
    dn = [p for p, v in f.sell.items() if v >= min_vol and v >= ratio * f.buy.get(p + 1, 0)]
    return {"buy": runs(up), "sell": runs(dn)}


def aggregate_aggressor(ts, px, sz, side) -> tuple:
    """Join prints with the same exchange time and aggressor into one order (its last price kept).

    Feeds differ: one 40-lot market order can print as many small trades. Use this to see how much the
    40-contract rule depends on the provider."""
    new = np.r_[True, (np.diff(ts) != 0) | (np.diff(side) != 0)]
    i = np.flatnonzero(new)
    return ts[i], px[np.r_[i[1:], len(ts)] - 1], np.add.reduceat(sz, i), side[i]
