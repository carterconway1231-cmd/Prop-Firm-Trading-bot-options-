"""The market-by-order importer against a small book written by hand."""
from datetime import date

import numpy as np
import pytest

pa = pytest.importorskip("pyarrow")
pytest.importorskip("numba")
import pyarrow.parquet as pq

from amtflow import calendar as cal
from amtflow.adapters import mbo
from amtflow.tape import DataError, LockedDataError

D = date(2023, 1, 10)
O, MS = cal.ns(D, "09:30"), 10**6


def write(path, rows, symbol="NQH3"):
    """rows: (ms after the open, action, side, price, size, order id, last-in-event)"""
    cols = list(zip(*rows))
    ts = [O + int(m * MS) for m in cols[0]]
    pq.write_table(pa.table({
        "ts_recv": pa.array(ts, pa.int64()), "ts_event": pa.array([t - MS for t in ts], pa.int64()),
        "action": list(cols[1]), "side": list(cols[2]),
        "price": pa.array([int(p * 10**9) for p in cols[3]], pa.int64()), "size": pa.array(cols[4], pa.int64()),
        "order_id": pa.array(cols[5], pa.int64()), "flags": pa.array([128 * x for x in cols[6]], pa.int64()),
        "symbol": [symbol] * len(rows)}), path)
    return str(path)


BOOK = [(-9, "R", "N", 0, 0, 0, 1),
        (-8, "A", "B", 11000.00, 5, 1, 1), (-7, "A", "B", 10999.75, 5, 2, 1), (-6, "A", "A", 11000.25, 4, 3, 1), (-5, "A", "A", 11000.50, 9, 4, 1),
        (0, "M", "B", 11000.00, 6, 1, 1),                                     # size only: the quote is just confirmed
        (10, "T", "B", 11000.25, 4, 0, 0), (10, "F", "A", 11000.25, 4, 3, 0),
        (10, "C", "A", 11000.25, 4, 3, 1),                                    # the offer is lifted: ask moves up
        (20, "C", "B", 11000.00, 6, 1, 0), (20, "A", "B", 11000.25, 1, 5, 1),  # half-done event is never published
        (100, "M", "A", 11000.50, 8, 4, 1),                                   # deep, soon after: nothing to say
        (400, "M", "A", 11000.50, 7, 4, 1),                                   # 380 ms later: confirms the same quote
        (500, "T", "A", 11000.25, 1, 0, 0), (500, "F", "B", 11000.25, 1, 5, 0), (500, "C", "B", 11000.25, 1, 5, 1)]


def test_book_quotes_trades_and_confirmations(tmp_path):
    t = mbo.load(write(tmp_path / "a.parquet", BOOK), "NQ", [D], batch=4)[0]
    q = [((a - O) // MS, b / 4, c / 4) for a, b, c in zip(t.q_ts.tolist(), t.q_bid.tolist(), t.q_ask.tolist())]
    assert q == [(10, 11000.0, 11000.5), (20, 11000.25, 11000.5), (400, 11000.25, 11000.5), (500, 10999.75, 11000.5)]
    assert t.t_px.tolist() == [44001, 44001] and t.t_side.tolist() == [1, -1] and t.t_sz.tolist() == [4, 1]
    assert t.meta["recv_delay_ms_median"] == 1.0
    whole = mbo.load(write(tmp_path / "b.parquet", BOOK), "NQ", [D])[0]
    assert np.array_equal(whole.q_ts, t.q_ts)                                  # batching changes nothing


@pytest.mark.parametrize("after", [("C", 4), ("M", 2)])
def test_a_partial_fill_leaves_the_rest_in_the_book(tmp_path, after):
    """6 lots at the best bid, 4 are sold. The feed then removes 4 or states the 2 that stay. Either way the bid stays."""
    act, size = after
    hit = [(10, "T", "A", 11000.00, 4, 0, 0), (10, "F", "B", 11000.00, 4, 1, 0), (10, act, "B", 11000.00, size, 1, 1)]
    q = lambda extra: [(b / 4, a / 4) for b, a in zip(*(getattr(mbo.load(write(tmp_path / f"p{len(extra)}{act}.parquet", BOOK[:6] + hit + extra), "NQ", [D])[0],
                                                               k).tolist() for k in ("q_bid", "q_ask")))]
    assert set(q([(400, "M", "A", 11000.50, 7, 4, 1)])) == {(11000.00, 11000.25)}
    assert q([(20, "C", "B", 11000.00, 2, 1, 1), (400, "M", "A", 11000.50, 7, 4, 1)])[-1] == (10999.75, 11000.25)


def test_importer_refuses_bad_files(tmp_path):
    with pytest.raises(LockedDataError):
        mbo.load("x", "NQ", [date(2025, 3, 4)])
    with pytest.raises(DataError, match="tick grid"):
        mbo.load(write(tmp_path / "c.parquet", BOOK + [(600, "A", "B", 10999.90, 1, 9, 1)]), "NQ", [D])
    with pytest.raises(DataError, match="not sorted"):
        mbo.load(write(tmp_path / "d.parquet", BOOK[::-1]), "NQ", [D])
    with pytest.raises(DataError, match="most volume"):
        both = pa.concat_tables(pq.read_table(write(tmp_path / f"{s}.parquet", BOOK, s)) for s in ("NQH3", "NQM3", "NQM3"))
        pq.write_table(both.sort_by("ts_recv"), tmp_path / "e.parquet")
        mbo.load(str(tmp_path / "e.parquet"), "NQ", [D])
    with pytest.raises(DataError, match="roll"):
        mbo.load("x", "NQ", [date(2023, 3, 10), date(2023, 3, 13)])
