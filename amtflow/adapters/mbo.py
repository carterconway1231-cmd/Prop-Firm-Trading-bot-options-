"""Market-by-order parquet (ticksstart / Databento column layout) -> one regular-session Tape.

Rebuilds the best bid/offer from every order event. Needs pyarrow and numba (requirements-research.txt).
Times are the capture time (ts_recv), i.e. what a live system would have seen.
"""
from __future__ import annotations

from datetime import date

import numpy as np

from .. import calendar as cal
from ..config import instrument
from ..tape import Tape, check_lock

NO_PRICE = np.iinfo(np.int64).max


def _rebuild():
    import numba as nb
    row = nb.types.UniTuple(nb.int64, 3)

    @nb.njit(cache=True)
    def run(ts, act, side, tick, size, oid, last, lo, width, t0, t1):
        """act: 0 add/modify, 1 cancel/fill, 2 clear, 3 trade, 4 none. side: 1 bid, -1 ask, 0 none."""
        lev = np.zeros((2, width), np.int64)
        orders = nb.typed.Dict.empty(nb.int64, row)
        bb, ba = -1, width
        n = len(ts)
        q = np.empty((n, 5), np.int64)
        nq = 0
        pb = pa = -9
        at_touch = inside = total = 0
        for i in range(n):
            a = act[i]
            if a == 2:
                lev[:] = 0
                orders.clear()
                bb, ba = -1, width
            elif a == 3:
                if t0 <= ts[i] < t1 and side[i] != 0:
                    p = tick[i] - lo
                    total += 1
                    if (side[i] == 1 and p == pa) or (side[i] == -1 and p == pb):
                        at_touch += 1
                    elif pb < p < pa:
                        inside += 1
            elif a == 0 or a == 1:
                k = oid[i]
                if k in orders:
                    s0, p0, z0 = orders[k]
                elif a == 1:
                    s0 = -1
                else:
                    s0, p0, z0 = -2, 0, 0
                if s0 != -1:
                    if s0 >= 0:
                        lev[s0, p0] -= z0
                    if a == 0:
                        s1, p1, z1 = (0 if side[i] == 1 else 1), tick[i] - lo, size[i]
                    else:
                        s1, p1, z1 = s0, p0, z0 - size[i]
                    if z1 > 0 and 0 <= p1 < width:
                        lev[s1, p1] += z1
                        orders[k] = (s1, p1, z1)
                        if s1 == 0 and p1 > bb:
                            bb = p1
                        elif s1 == 1 and p1 < ba:
                            ba = p1
                    elif s0 >= 0:
                        del orders[k]
                    while bb >= 0 and lev[0, bb] <= 0:
                        bb -= 1
                    while ba < width and lev[1, ba] <= 0:
                        ba += 1
            if last[i] and (bb != pb or ba != pa):
                pb, pa = bb, ba
                if t0 <= ts[i] < t1 and bb >= 0 and ba < width:
                    q[nq, 0], q[nq, 1], q[nq, 2], q[nq, 3], q[nq, 4] = ts[i], bb + lo, ba + lo, lev[0, bb], lev[1, ba]
                    nq += 1
        return q[:nq].copy(), at_touch, inside, total
    return run


def load(path: str, root: str, day: date, exam: bool = False) -> Tape:
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    check_lock(day, exam, path)
    sym = cal.front_contract(root, day)
    t0, t1 = cal.ns(day, "09:30"), cal.ns(day, "16:00")
    tb = pq.read_table(path, columns=["ts_recv", "action", "side", "price", "size", "order_id", "flags", "ts_event"],
                       filters=(pc.field("symbol") == sym) & (pc.field("ts_recv") < t1))
    vol = pq.read_table(path, columns=["symbol", "size"], filters=pc.field("action") == "T")
    by = vol.group_by("symbol").aggregate([("size", "sum")]).to_pydict()
    top = by["symbol"][int(np.argmax(by["size_sum"]))]
    if top != sym:
        raise ValueError(f"calendar expects {sym} but {top} has the most volume")

    def codes(col, m, default):
        c = tb[col].combine_chunks()
        out = np.full(len(c), default, np.int64)
        for v, k in m.items():
            out[pc.equal(c, v).to_numpy(zero_copy_only=False)] = k
        return out
    act = codes("action", {"A": 0, "M": 0, "C": 1, "F": 1, "R": 2, "T": 3}, 4)
    side = codes("side", {"B": 1, "A": -1}, 0)
    ts = tb["ts_recv"].to_numpy().astype(np.int64)
    raw = tb["price"].to_numpy().astype(np.int64)
    size = tb["size"].to_numpy().astype(np.int64)
    grid = int(instrument(root).tick * 1e9)
    has = (raw != NO_PRICE) & (act != 2) & (act != 4)
    if (raw[has] % grid).any():
        raise ValueError("price off the tick grid")
    tick = np.where(has, raw // grid, 0)
    tr = (act == 3) & (ts >= t0) & (ts < t1)
    lo = int(tick[tr].min()) - 4000
    width = int(tick[tr].max()) + 4000 - lo
    q, touch, inside, total = _rebuild()(ts, act, side, tick, size, tb["order_id"].to_numpy().astype(np.int64),
                                         (tb["flags"].to_numpy() & 128) > 0, lo, width, t0, t1)
    return Tape(sym, day, ts[tr], tick[tr], size[tr], side[tr], q[:, 0], q[:, 1], q[:, 2], source=str(path),
                meta={"trades_at_touch": touch / max(total, 1), "inside": inside / max(total, 1),
                      "recv_delay_ms_median": float(np.median((ts - tb["ts_event"].to_numpy().astype(np.int64))[tr]) / 1e6)})
