"""Volume profile from executed volume at every tick. Never built from candles."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .tape import DataError, Tape, validate


@dataclass(frozen=True)
class Levels:
    poc: int
    vah: int
    val: int
    volume: int
    symbol: str = ""
    day: str = ""
    hvn: tuple[int, ...] = ()       # high-volume nodes; only the node_target experiment reads them


def by_price(px: np.ndarray, sz: np.ndarray) -> tuple[int, np.ndarray]:
    """(lowest price, volume per consecutive tick row)."""
    lo = int(px.min())
    return lo, np.bincount(np.asarray(px) - lo, weights=sz).astype(np.int64)


def value_area(lo: int, vol: np.ndarray, pct: float = 0.70) -> tuple[int, int, int]:
    """(POC, VAH, VAL). Ties go to the lower price; one row at a time toward the heavier neighbour."""
    i = int(np.argmax(vol))                 # argmax returns the first, i.e. lowest price
    a = b = i
    cum, need, n = int(vol[i]), pct * int(vol.sum()) - 1e-9, len(vol)
    while cum < need:
        down = vol[a - 1] if a > 0 else -1
        up = vol[b + 1] if b < n - 1 else -1
        if down >= up:
            a -= 1
            cum += int(vol[a])
        else:
            b += 1
            cum += int(vol[b])
    return lo + i, lo + b, lo + a


def levels(t: Tape, pct: float = 0.70) -> Levels:
    """Frozen levels for the NEXT session. Refuses an incomplete or invalid session."""
    return composite([t], pct)


def composite(tapes: list[Tape], pct: float = 0.70) -> Levels:
    """Levels from several complete sessions of the SAME contract. The baseline uses exactly one."""
    if len({t.symbol for t in tapes}) != 1:
        raise DataError("composite profile across different contracts")
    for t in tapes:
        v = validate(t)
        if not v["ok_profile"]:
            raise DataError(f"{t.symbol} {t.day}: {v['errors']}")
    lo, vol = by_price(np.concatenate([t.t_px for t in tapes]), np.concatenate([t.t_sz for t in tapes]))
    poc, vah, val = value_area(lo, vol, pct)
    return Levels(poc, vah, val, int(vol.sum()), tapes[-1].symbol, str(tapes[-1].day), tuple(nodes(lo, vol)[0]))


def nodes(lo: int, vol: np.ndarray, width: int = 8) -> tuple[list[int], list[int]]:
    """(HVN, LVN) as local extremes of the profile smoothed over 2*width+1 rows. Research only."""
    k = np.bartlett(2 * width + 3)[1:-1]
    s = np.convolve(vol, k / k.sum(), "same")
    hv, lv = [], []
    for i in range(width, len(s) - width):
        w = s[i - width:i + width + 1]
        if s[i] == w.max() and w.argmax() == width:
            hv.append(lo + i)
        elif s[i] == w.min() and w.argmin() == width:
            lv.append(lo + i)
    return hv, lv


def shape(lo: int, vol: np.ndarray) -> str:
    """P (volume high in the range), b (low) or D (middle), by POC position in thirds. Descriptive only."""
    x = int(np.argmax(vol)) / max(len(vol) - 1, 1)
    return "P" if x > 2 / 3 else "b" if x < 1 / 3 else "D"
