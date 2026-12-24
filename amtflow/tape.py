"""Tick tape: integer-tick prices, UTC nanosecond times, and hard validation. Bad data is refused, not repaired."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from . import calendar as cal

BUY, SELL, UNKNOWN = 1, -1, 0
LOCK_START = date(2025, 1, 1)          # the vault's 2025-26 lock
FAR = 100                               # ticks; on the two real days no trade was more than 32 away from both quotes around it
WIDE = 20                               # ticks between bid and ask; the real days had 1 and 2 most of the time
SILENT = 0.01                           # share of the session spent in pauses of more than 2 seconds; the real days had none


class DataError(ValueError):
    pass


class LockedDataError(DataError):
    pass


def check_lock(d: date, exam: bool, what: str) -> None:
    if d >= LOCK_START and not exam:
        raise LockedDataError(f"{what}: {d} is inside the locked years (2025-26); exam=True needs Carter's OK")


def window(day: date, kind: str = "rth") -> tuple[int, int]:
    """Start and end of a session: regular hours, or the overnight session that leads into `day`."""
    if kind == "overnight":
        return cal.ns(day - timedelta(days=1), "18:00"), cal.ns(day, "09:30")
    return cal.ns(day, "09:30"), cal.ns(day, "16:00")


@dataclass
class Tape:
    """One regular session of one dated contract. Trades and quotes are each sorted by time.

    kind = "overnight" holds 18:00 the evening before to 09:30. Only the overnight-profile experiment may use it."""
    symbol: str
    day: date
    t_ts: np.ndarray
    t_px: np.ndarray
    t_sz: np.ndarray
    t_side: np.ndarray
    q_ts: np.ndarray
    q_bid: np.ndarray
    q_ask: np.ndarray
    source: str = ""
    synthetic: bool = False
    kind: str = "rth"
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        for n in ("t_ts", "t_px", "t_sz", "q_ts", "q_bid", "q_ask"):
            setattr(self, n, np.asarray(getattr(self, n), dtype=np.int64))
        self.t_side = np.asarray(self.t_side, dtype=np.int8)

    def save(self, path: str | Path) -> None:
        np.savez_compressed(path, **{k: getattr(self, k) for k in
                            ("t_ts", "t_px", "t_sz", "t_side", "q_ts", "q_bid", "q_ask")},
                            info=np.array([self.symbol, str(self.day), self.source, str(self.synthetic), self.kind]))

    @staticmethod
    def peek(path: str | Path) -> tuple[date, str, str]:
        """(day, symbol, kind) without loading the ticks."""
        with np.load(path, allow_pickle=False) as z:
            sym, day, _, _, *kind = z["info"].tolist()
        return date.fromisoformat(day), sym, *(kind or ["rth"])

    @classmethod
    def read(cls, path: str | Path) -> "Tape":
        with np.load(path, allow_pickle=False) as z:
            sym, day, src, syn, *kind = z["info"].tolist()
            arr = {k: z[k] for k in z.files if k != "info"}
        return cls(sym, date.fromisoformat(day), source=src, synthetic=syn == "True", kind=(kind or ["rth"])[0], **arr)


def to_ticks(price: np.ndarray, tick: float) -> np.ndarray:
    x = np.asarray(price, dtype=float) / tick
    r = np.rint(x)
    if len(x) and np.abs(x - r).max() > 1e-6:
        raise DataError("price not on the instrument's tick grid")
    return r.astype(np.int64)


def validate(t: Tape) -> dict:
    """Checks a session. `ok_profile` = usable for a volume profile; `ok_signals` = usable for order flow too."""
    (o, c), max_gap_s = window(t.day, t.kind), 60 if t.kind == "rth" else 900
    errors, warnings = [], []
    if not cal.is_session(t.day):
        errors.append("not an exchange session")
    elif cal.is_early_close(t.day):
        errors.append("shortened session")
    if not len(t.t_ts):
        return {"errors": errors + ["no trades"], "warnings": [], "ok_profile": False, "ok_signals": False}
    if (np.diff(t.t_ts) < 0).any() or (np.diff(t.q_ts) < 0).any():
        errors.append("timestamps out of order")
    if t.t_ts[0] < o or t.t_ts[-1] >= c:
        errors.append("trades outside " + ("09:30-16:00" if t.kind == "rth" else "18:00-09:30") + " New York")
    if (t.t_sz <= 0).any():
        errors.append("non-positive trade size")
    if not np.isin(t.t_side, (BUY, SELL, UNKNOWN)).all():
        errors.append("bad aggressor code")
    edges = np.concatenate([[o], t.t_ts, [c]])
    gap = float(np.diff(edges).max() / 1e9)
    if gap > max_gap_s:
        errors.append(f"{gap:.0f}s without a trade (incomplete session?)")
    unknown = float(t.t_sz[t.t_side == UNKNOWN].sum() / t.t_sz.sum())
    qerr, silent, n = [], None, len(t.q_ts)
    if n and t.kind == "rth":
        g = np.diff(np.sort(np.concatenate([edges, t.q_ts]), kind="stable"))
        silent = float(g[g > 2e9].sum() / (c - o))
        if silent > SILENT:                                     # made-up tapes may be thin on purpose
            (warnings if t.synthetic else errors).append(f"no data for {silent:.1%} of the session, in {(g > 2e9).sum()} pauses of more than 2s")
    if len(t.q_ts) == 0:
        qerr.append("no quotes")
    else:
        crossed = float((t.q_bid >= t.q_ask).mean())
        if crossed > 0.001:
            qerr.append(f"{crossed:.2%} locked or crossed quotes")
        elif crossed:
            warnings.append(f"{crossed:.4%} locked or crossed quotes")
        qgap = float(np.diff(np.concatenate([[o], t.q_ts, [c]])).max() / 1e9)
        if qgap > max_gap_s:
            qerr.append(f"{qgap:.0f}s without a quote")
        if (wide := np.median(t.q_ask - t.q_bid)) > WIDE:
            qerr.append(f"bid and ask are {wide:.0f} ticks apart half of the time")
        i = np.searchsorted(t.q_ts, t.t_ts, "right")
        off = np.minimum(*(np.maximum(t.q_bid[j] - t.t_px, t.t_px - t.q_ask[j]) for j in (np.maximum(i - 1, 0), np.minimum(i, n - 1))))
        if (off > FAR).any():
            errors.append(f"{(off > FAR).sum()} trades more than {FAR} ticks away from the quotes just before and after")
    if unknown == 1.0:
        qerr.append("no aggressor side")
    elif unknown:
        warnings.append(f"{unknown:.3%} of volume has no aggressor side")
    return {"errors": errors + qerr, "warnings": warnings, "trades": len(t.t_ts), "volume": int(t.t_sz.sum()),
            "quotes": n, "longest_trade_gap_s": round(gap, 3), "silent_share": silent, "unknown_side_share": unknown,
            "ok_profile": not errors, "ok_signals": not errors and not qerr}
