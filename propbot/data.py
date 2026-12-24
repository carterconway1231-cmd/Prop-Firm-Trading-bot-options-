"""Bar loading, resampling, year splits, and a synthetic generator for code testing.

Expected CSV columns: timestamp,open,high,low,close,volume
Timestamps must already be in exchange time (CT for CME), one row per bar.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .instruments import get as get_instrument

# The vault's 2025-26 lock (applied to this harness 2026-12-19): 2025-2026 are locked exam years.
# Research runs stop at RESEARCH_END by default; the only way past it is the named opt-in --exam
# (allow_locked=True), which needs Carter's OK.
RESEARCH_END = pd.Timestamp("2024-12-31")
LOCK_START = pd.Timestamp("2025-01-01")

# a whole date at the start of the text: year first, or year last behind a day and a month. A year found anywhere else
# may be a clock time: in "26-11-12 2030" the 2030 is half past eight
FULL_DATE = (r"(?:(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|(?:19|20)\d{6}"
             r"|\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ](?:19|20)\d{2}|[A-Za-z]{3,9}\.? \d{1,2},? (?:19|20)\d{2})(?=[\sT]|$)")


class LockedDataError(ValueError):
    """A research run asked for bars in the locked exam years without --exam."""


def apply_lock(df: pd.DataFrame, end: str | pd.Timestamp | None = None,
               allow_locked: bool = False) -> pd.DataFrame:
    """Keep bars whose calendar date is <= end.

    end defaults to RESEARCH_END (2024-12-31). Without allow_locked, an end on or after 2025-01-01
    raises LockedDataError. With allow_locked and no end, all bars are kept. Compares dates, not
    timestamps, so every bar of the end day is kept and none of the next day.
    """
    if end is None:
        if allow_locked:
            return df
        end = RESEARCH_END
    if isinstance(end, str) and not pd.Series([end.strip()]).str.match(FULL_DATE).all():
        raise ValueError(f"{end!r} has no four-digit year; write it as YYYY-MM-DD")
    end = pd.Timestamp(end)
    if end.tzinfo is not None:   # compare calendar dates; a zone on --end must not crash the check
        end = end.tz_localize(None)
    end = end.normalize()
    if not allow_locked and end >= LOCK_START:
        raise LockedDataError(f"end {end.date()} is inside the locked exam years (2025-26); "
                              "pass --exam only with Carter's OK")
    return df[df.index.date <= end.date()]


def full_dates(col: pd.Series, source: str) -> pd.Series:
    """The column as text, but only when every row shows a date with a four-digit year.

    pandas reads '26-11-12' as 2012-11-26 and the number 20261112 as a moment in 1970, so bars or trades from the
    locked years looked old and passed the lock. A row without a date is refused too: it used to drop out unseen."""
    text = col.astype("string").str.strip()
    empty = text.isna() | text.str.lower().isin(["", "nan", "nat", "none"])
    if empty.any():
        raise ValueError(f"{source}: {int(empty.sum())} row(s) have no date")
    short = ~text.str.match(FULL_DATE)
    if short.any():
        raise ValueError(f"{source}: {int(short.sum())} date(s) without a four-digit year, first {text[short].iloc[0]!r}; "
                         "write dates as YYYY-MM-DD")
    return text


def load_bars(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"timestamp": str})
    df["timestamp"] = pd.to_datetime(full_dates(df["timestamp"], str(path)))
    df = df.sort_values("timestamp").drop_duplicates("timestamp").set_index("timestamp")
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    bad = (df["high"] < df[["open", "close"]].max(axis=1)) | (df["low"] > df[["open", "close"]].min(axis=1))
    if bad.any():
        raise ValueError(f"{path}: {int(bad.sum())} bars have high/low inconsistent with open/close")
    return df


def session_filter(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    """Keep bars whose open time is in [start, end)."""
    t = df.index.time
    s, e = pd.Timestamp(start).time(), pd.Timestamp(end).time()
    return df[(t >= s) & (t < e)]


def resample(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    if minutes == 1:
        return df
    out = df.resample(f"{minutes}min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    return out.dropna(subset=["open"])


def split_years(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """dev = years 1..N-2, validation = N-1, holdout = N."""
    years = sorted(df.index.year.unique())
    if len(years) < 3:
        raise ValueError(f"Need at least 3 calendar years of data, have {years}")
    y = df.index.year
    return {
        "dev": df[y <= years[-3]],
        "validation": df[y == years[-2]],
        "holdout": df[y == years[-1]],
        "_years": years,
    }


def synthetic_bars(symbol: str, start_year: int = 2021, years: int = 4, seed: int = 0,
                   start_price: float | None = None) -> pd.DataFrame:
    """Random-walk 1-minute RTH bars with intraday volatility/volume smile.

    There is no edge in this data by construction. Use it to test code, never to
    draw conclusions. A strategy that 'passes' on it is a bug or an overfit.
    """
    inst = get_instrument(symbol)
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(f"{start_year}-01-01", f"{start_year + years - 1}-12-31")
    minutes = pd.timedelta_range("08:30:00", "14:59:00", freq="1min")
    n = len(minutes)
    smile = 1.0 + 1.5 * np.exp(-np.arange(n) / 30.0) + 0.5 * np.exp(-(n - np.arange(n)) / 20.0)
    price = start_price or {"MES": 4000.0, "ES": 4000.0, "MNQ": 13000.0, "NQ": 13000.0}.get(symbol.upper(), 2000.0)
    per_min_vol = price * 0.00045
    frames = []
    for d in days:
        price *= np.exp(rng.normal(0, 0.004))   # overnight gap
        rets = rng.standard_t(4, n) * per_min_vol * smile / np.sqrt(2)
        close = price + np.cumsum(rets)
        open_ = np.r_[price, close[:-1]]
        wick = np.abs(rng.normal(0, per_min_vol * 0.6, (2, n))) * smile
        high = np.maximum(open_, close) + wick[0]
        low = np.minimum(open_, close) - wick[1]
        tick = inst.tick_size
        o, h, l, c = (np.round(x / tick) * tick for x in (open_, high, low, close))
        h = np.maximum.reduce([h, o, c])
        l = np.minimum.reduce([l, o, c])
        vol = rng.poisson(200 * smile).astype(float)
        vol[rng.random(n) < 0.01] = 0.0          # occasional empty bars exercise the TWAP fallback
        frames.append(pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": vol},
                                   index=d + minutes))
        price = c[-1]
    df = pd.concat(frames)
    df.index.name = "timestamp"
    return df
