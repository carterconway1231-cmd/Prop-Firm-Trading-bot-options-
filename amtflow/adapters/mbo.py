"""Market-by-order parquet (ticksstart / Databento column layout) -> regular-session Tapes, one per day.

Streams the file in batches, so a full weekly file (about 125 million rows) fits in memory. The book is rebuilt from the
first row of the file, which must therefore start with a clear-book row or a snapshot. Needs pyarrow and numba
(requirements-research.txt). Times are the capture time (ts_recv), i.e. what a live system would have seen.
"""
from __future__ import annotations

from datetime import date

import numpy as np

from .. import calendar as cal
from ..config import instrument
from ..orderflow import aggregate_aggressor
from ..tape import DataError, Tape, check_lock, window

NO_PRICE = np.iinfo(np.int64).max
COLS = ["ts_recv", "ts_event", "action", "side", "price", "size", "order_id", "flags", "symbol"]
SPAN = 0.25                     # price rows kept: 25% either side of the first resting orders
CONFIRM = 250_000_000           # an unchanged quote is written again this often while book messages keep arriving


def _book():
    import numba as nb
    row = nb.types.UniTuple(nb.int64, 3)

    @nb.njit(cache=True)
    def replay(ts, act, side, tick, size, oid, last, lo, lev, orders, best, wins, out):
        """act: 0 add/modify, 1 cancel, 2 clear. side: 1 bid, -1 ask. best: bid, ask, last bid, last ask, last time.

        Trade and fill messages change nothing: the cancel or modify that follows them does."""
        width, nq = lev.shape[1], 0
        bb, ba, pb, pa, pt = best
        for i in range(len(ts)):
            a = act[i]
            if a == 2:
                lev[:] = 0
                orders.clear()
                bb, ba = -1, width
            elif a == 0 or a == 1:
                k = oid[i]
                if k in orders:
                    s0, p0, z0 = orders[k]
                    lev[s0, p0] -= z0
                    known = True
                else:
                    s0, p0, z0 = 0, 0, 0
                    known = False
                if a == 0:
                    s1, p1, z1 = (0 if side[i] == 1 else 1), tick[i] - lo, size[i]
                else:
                    s1, p1, z1 = s0, p0, z0 - size[i]
                if (known or a == 0) and z1 > 0 and 0 <= p1 < width:
                    lev[s1, p1] += z1
                    orders[k] = (s1, p1, z1)
                    if s1 == 0 and p1 > bb:
                        bb = p1
                    elif s1 == 1 and p1 < ba:
                        ba = p1
                elif known:
                    del orders[k]
                while bb >= 0 and lev[0, bb] <= 0:
                    bb -= 1
                while ba < width and lev[1, ba] <= 0:
                    ba += 1
            # Publish only at the end of an exchange event: on a change, or to confirm that a quiet quote is still live.
            if last[i] and (bb != pb or ba != pa or ts[i] - pt >= CONFIRM):
                pb, pa, pt = bb, ba, ts[i]
                if bb >= 0 and ba < width:
                    for w in range(len(wins)):
                        if wins[w, 0] <= ts[i] < wins[w, 1]:
                            out[nq, 0], out[nq, 1], out[nq, 2] = ts[i], bb + lo, ba + lo
                            nq += 1
        best[0], best[1], best[2], best[3], best[4] = bb, ba, pb, pa, pt
        return nq
    return replay, lambda: nb.typed.Dict.empty(nb.int64, row)


def _codes(col, mapping: dict, default: int) -> np.ndarray:
    import pyarrow as pa
    d = col if isinstance(col, pa.DictionaryArray) else col.dictionary_encode()
    lut = np.array([mapping.get(v, default) for v in d.dictionary.to_pylist()] or [default], np.int64)
    return lut[d.indices.to_numpy(zero_copy_only=False)]


def load(path: str, root: str, days: list[date], exam: bool = False, batch: int = 2_000_000,
         kind: str = "rth") -> list[Tape]:
    """Tapes for `days` (all in one file, all the same front contract). kind = "overnight" for the night before."""
    import pyarrow.parquet as pq

    if "://" in str(path):                                  # pyarrow would open it over the network
        raise DataError("local files only")
    for d in days:
        check_lock(d, exam, str(path))
    days = sorted(days)
    names = {cal.front_contract(root, d) for d in days}
    if len(names) != 1:
        raise DataError(f"contract roll inside the requested days: {sorted(names)}")
    sym = names.pop()
    wins = np.array([window(d, kind) for d in days], np.int64)
    replay, empty = _book()
    grid = round(instrument(root).tick * 1e9)
    lev = lo = None
    orders, best = empty(), np.array([-1, 0, -9, -9, 0], np.int64)
    trades, quotes, vol = [], [], [{} for _ in days]
    prev_ts = 0
    f = pq.ParquetFile(path, read_dictionary=["action", "side", "symbol"])
    for b in f.iter_batches(batch_size=batch, columns=COLS):
        ts = b["ts_recv"].to_numpy(zero_copy_only=False).astype(np.int64)
        if ts[0] >= wins[-1, 1]:
            break
        if ts[0] < prev_ts or (np.diff(ts) < 0).any():
            raise DataError("file is not sorted by ts_recv")
        prev_ts = int(ts[-1])
        act = _codes(b["action"], {"A": 0, "M": 0, "C": 1, "R": 2, "T": 3}, 4)
        size = b["size"].to_numpy(zero_copy_only=False).astype(np.int64)
        symbols = b["symbol"].dictionary.to_pylist()
        si = b["symbol"].indices.to_numpy(zero_copy_only=False)
        for w, (t0, t1) in enumerate(wins):                 # which contract really is the most active?
            m = (act == 3) & (ts >= t0) & (ts < t1)
            for i, v in enumerate(np.bincount(si[m], weights=size[m], minlength=len(symbols))):
                vol[w][symbols[i]] = vol[w].get(symbols[i], 0) + int(v)
        if sym not in symbols:
            continue
        k = np.flatnonzero(si == symbols.index(sym))
        ts, act, size = ts[k], act[k], size[k]
        side = _codes(b["side"], {"B": 1, "A": -1}, 0)[k]
        raw = b["price"].to_numpy(zero_copy_only=False).astype(np.int64)[k]
        priced = (raw != NO_PRICE) & ((act < 2) | (act == 3))
        if (raw[priced] % grid).any():
            raise DataError("price off the tick grid")
        tick = np.where(priced, raw // grid, 0)
        if lev is None:
            adds = tick[(act == 0) & priced]
            if not len(adds):
                continue
            mid = int(np.median(adds))
            lo, width = int(mid * (1 - SPAN)), int(mid * 2 * SPAN)
            lev, best[1] = np.zeros((2, width), np.int64), width
        out = np.empty((len(ts), 3), np.int64)
        last = (b["flags"].to_numpy(zero_copy_only=False)[k] & 128) > 0
        n = replay(ts, act, side, tick, size, b["order_id"].to_numpy(zero_copy_only=False).astype(np.int64)[k],
                   last, lo, lev, orders, best, wins, out)
        quotes.append(out[:n].copy())
        m = act == 3
        ev = b["ts_event"].to_numpy(zero_copy_only=False).astype(np.int64)[k][m]
        trades.append(np.stack([ts[m], tick[m], size[m], side[m], ts[m] - ev], 1))
    if not trades:
        raise DataError(f"{sym} not found in {path}")
    T, Q, tapes = np.concatenate(trades), np.concatenate(quotes), []
    for d, (t0, t1), v in zip(days, wins, vol):
        top = max(v, key=v.get, default=None)
        if top != sym:
            raise DataError(f"{d}: calendar expects {sym} but {top} has the most volume")
        t = T[slice(*np.searchsorted(T[:, 0], [t0, t1]))]
        q = Q[slice(*np.searchsorted(Q[:, 0], [t0, t1]))]
        tape = Tape(sym, d, t[:, 0], t[:, 1], t[:, 2], t[:, 3], q[:, 0], q[:, 1], q[:, 2], source=str(path), kind=kind)
        tape.meta = {"recv_delay_ms_median": float(np.median(t[:, 4]) / 1e6), **touch_check(tape)}
        tapes.append(tape)
    return tapes


def touch_check(t: Tape) -> dict:
    """Book-rebuild check: the first print of an aggressive order should be at the best quote just before it."""
    new = np.r_[True, (np.diff(t.t_ts) != 0) | (np.diff(t.t_side) != 0)]
    i = np.searchsorted(t.q_ts, t.t_ts, side="left") - 1
    ok = new & (i >= 0) & (t.t_side != 0)
    touch = np.where(t.t_side > 0, t.q_ask[i], t.q_bid[i])
    return {"first_print_at_touch": float((t.t_px == touch)[ok].mean()) if ok.any() else None,
            "orders": int(len(aggregate_aggressor(t.t_ts, t.t_px, t.t_sz, t.t_side)[0]))}
