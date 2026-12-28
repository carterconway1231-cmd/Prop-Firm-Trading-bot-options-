"""Where trading days come from.

Every input draws trading DAYS. A day is a tuple of trades in time order; a trade is (pnl, mae)
in dollars for the whole position (already times contracts), net of commission, where
mae <= min(pnl, 0) is the worst open P&L during the trade. An empty tuple is a session with no
trade: it counts as a calendar session but not as a trading day.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .rules import COMMISSION_ES, MICROS_PER_MINI, TRADING_DAY_START_HOUR

EXCHANGE_TZ = "America/Chicago"

# The vault's 2025-26 lock (same rule as propbot/data.py): 2025-2026 are locked exam years. A trade
# log with any trade dated on or after LOCK_START is refused unless the caller opts in with the named
# flag --exam (Python: exam=True), which needs Carter's OK.
LOCK_START = pd.Timestamp("2025-01-01")


class LockedDataError(ValueError):
    """A trade log has trades in the locked exam years and --exam / exam=True was not given."""


def check_lock(when: pd.Series, exam: bool = False, source: str = "trade log") -> None:
    """Refuse trade times on or after 2025-01-01 unless exam. Compares calendar dates."""
    if exam or when.empty:
        return
    locked = when.dt.normalize() >= LOCK_START
    if locked.any():
        last = when[locked].max().date()
        raise LockedDataError(
            f"{source}: {int(locked.sum())} trade(s) dated 2025-01-01 or later (latest {last}) are inside "
            "the locked exam years (2025-26); pass --exam (Python: exam=True) only with Carter's OK")


# a whole date at the start of the text: year first, or year last behind a day and a month. A year found anywhere else
# may be a clock time: in "26-11-12 2030" the 2030 is half past eight
FULL_DATE = (r"(?:(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|(?:19|20)\d{6}"
             r"|\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ](?:19|20)\d{2}|[A-Za-z]{3,9}\.? \d{1,2},? (?:19|20)\d{2})(?=[\sT]|$)")


def full_dates(col: pd.Series, source: str) -> pd.Series:
    """The column as text, but only when every row shows a date with a four-digit year (same as propbot/data.py).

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


Trade = tuple[float, float]
Day = tuple[Trade, ...]


def _positive_normal(rng: np.random.Generator, mean: float, sd: float | None, n: int) -> np.ndarray:
    """n draws of a normal(mean, sd) truncated to > 0 (redraws), or the constant mean."""
    if not sd:
        return np.full(n, float(mean))
    out = rng.normal(mean, sd, n)
    bad = out <= 0
    while bad.any():
        out[bad] = rng.normal(mean, sd, int(bad.sum()))
        bad = out <= 0
    return out


@dataclass(frozen=True)
class ParametricInput:
    """Typed numbers. avg_win / avg_loss are GROSS dollars per contract per trade."""
    win_rate: float
    avg_win: float
    avg_loss: float                # positive number
    trades_per_day: float          # Poisson mean, or a fixed count with fixed_trades=True
    fixed_trades: bool = False
    contracts: int = 1
    commission: float = COMMISSION_ES   # per contract, round turn
    winner_mae_frac: float = 1.0   # worst open loss of a winner, as a fraction of avg_loss
    win_sd: float | None = None
    loss_sd: float | None = None
    micro: bool = False            # contracts are micros (10 = 1 mini for Topstep's limits)

    def __post_init__(self):
        if not 0.0 <= self.win_rate <= 1.0:
            raise ValueError("win_rate must be between 0 and 1")
        if self.avg_win <= 0 or self.avg_loss <= 0:
            raise ValueError("avg_win and avg_loss must be positive dollar amounts")
        if self.trades_per_day < 0:
            raise ValueError("trades_per_day must be >= 0")
        if self.fixed_trades and self.trades_per_day != int(self.trades_per_day):
            raise ValueError("fixed_trades needs a whole number of trades per day")

    def with_contracts(self, contracts: int) -> "ParametricInput":
        return replace(self, contracts=contracts)

    def describe(self) -> str:
        n = f"{int(self.trades_per_day)} fixed" if self.fixed_trades else f"{self.trades_per_day} (Poisson)"
        return (f"typed numbers: win rate {self.win_rate:.0%}, avg win ${self.avg_win:,.0f}, "
                f"avg loss ${self.avg_loss:,.0f} per contract (gross), trades/day {n}, "
                f"{self.contracts} {'micro' if self.micro else 'mini'}(s), commission ${self.commission:.2f}/contract RT, "
                f"winner MAE {self.winner_mae_frac:.2f} x avg loss")

    def draw_days(self, rng: np.random.Generator, n: int) -> list[Day]:
        if self.fixed_trades:
            counts = np.full(n, int(self.trades_per_day))
        else:
            counts = rng.poisson(self.trades_per_day, n)
        total = int(counts.sum())
        c = self.contracts
        wins = rng.random(total) < self.win_rate
        win_size = _positive_normal(rng, self.avg_win, self.win_sd, total)
        loss_size = _positive_normal(rng, self.avg_loss, self.loss_sd, total)
        pnl = np.where(wins, win_size - self.commission, -loss_size - self.commission) * c
        winner_mae = -self.winner_mae_frac * self.avg_loss * c
        mae = np.where(wins, winner_mae, pnl)
        mae = np.minimum(np.minimum(mae, pnl), 0.0)
        trades = list(zip(pnl.tolist(), mae.tolist()))
        days, k = [], 0
        for m in counts.tolist():
            days.append(tuple(trades[k:k + m]))
            k += m
        return days


@dataclass(frozen=True)
class TradeLogInput:
    """Whole days resampled from a trade log (iid, or circular blocks of `block` days)."""
    days: tuple[Day, ...]
    block: int = 1
    contracts: int = 1             # lot size the log was traded at (for the XFA scaling plan)
    source: str = "trade log"
    micro: bool = False            # contracts are micros (10 = 1 mini for Topstep's limits)
    log_contracts: int | None = None    # lot size in the file, before with_contracts
    treatment: str = ""            # how from_frame read the file (MAE, commission, risk scale), for reports

    def __post_init__(self):
        if not self.days:
            raise ValueError("trade log has no days")
        if self.block < 1:
            raise ValueError("block must be >= 1")

    @classmethod
    def from_csv(cls, path, block: int = 1, mae_unknown: str = "conservative", gross: bool = False,
                 commission: float = COMMISSION_ES, contracts: int = 1,
                 risk_scale: float = 1.0, micro: bool = False, exam: bool = False) -> "TradeLogInput":
        df = pd.read_csv(path)
        return cls.from_frame(df, block=block, mae_unknown=mae_unknown, gross=gross,
                              commission=commission, contracts=contracts, risk_scale=risk_scale,
                              source=str(path), micro=micro, exam=exam)

    @classmethod
    def from_frame(cls, df: pd.DataFrame, block: int = 1, mae_unknown: str = "conservative",
                   gross: bool = False, commission: float = COMMISSION_ES, contracts: int = 1,
                   risk_scale: float = 1.0, source: str = "trade log",
                   micro: bool = False, exam: bool = False) -> "TradeLogInput":
        """exam=True opens trade logs dated in the locked 2025-26 exam years (Carter's OK only)."""
        if "pnl" not in df.columns:
            raise ValueError("trade log needs a 'pnl' column")
        if "date" in df.columns:
            when = _parse_times(df["date"], source)
        elif "exit_time" in df.columns:          # propbot trades CSV
            when = _parse_times(df["exit_time"], source)
        else:
            raise ValueError("trade log needs a 'date' column (or propbot's 'exit_time')")
        check_lock(when, exam=exam, source=source)
        if mae_unknown not in ("conservative", "close"):
            raise ValueError("mae_unknown must be 'conservative' or 'close'")

        pnl = df["pnl"].astype(float) * risk_scale
        if pnl.isna().any():
            raise ValueError(f"{source}: {int(pnl.isna().sum())} row(s) without a pnl; fill them in or take them out")
        if gross:
            pnl = pnl - commission * contracts
        if "mae" in df.columns:
            mae = df["mae"].astype(float) * risk_scale
            if (mae > 0).any():
                raise ValueError(
                    "mae must be the worst open P&L as a number <= 0 (e.g. -250); this log has "
                    f"{int((mae > 0).sum())} positive mae value(s). If the log records MAE as a "
                    "positive size, negate the column first.")
        else:
            mae = pd.Series(np.nan, index=df.index)
        losses = pnl[pnl < 0]
        mean_loss = abs(float(losses.mean())) if len(losses) else 0.0
        if mae_unknown == "conservative":
            fill = np.minimum(pnl, -mean_loss)
        else:
            fill = np.minimum(pnl, 0.0)
        treatment = (f"{int(mae.isna().sum())} of {len(mae)} trades without MAE, filled by the {mae_unknown} rule; "
                     + (f"P&L as gross, ${commission:.2f}/contract RT commission subtracted" if gross else "P&L as net")
                     + f"; risk scale {risk_scale:g}")
        mae = mae.where(mae.notna(), fill)
        mae = np.minimum(np.minimum(mae, pnl), 0.0)

        date = when.dt.normalize()      # the trading day: an evening trade belongs to the next weekday
        date = date.mask(when.dt.hour >= TRADING_DAY_START_HOUR, date + pd.offsets.BDay(1))
        frame = pd.DataFrame({"when": when, "date": date, "pnl": pnl, "mae": mae})
        frame = frame.sort_values("when", kind="stable")
        by_date = {d: tuple(zip(g["pnl"].tolist(), g["mae"].tolist()))
                   for d, g in frame.groupby("date", sort=True)}
        calendar = pd.bdate_range(min(by_date), max(by_date))     # weekdays; holidays ignored
        all_dates = sorted(set(calendar) | set(by_date))
        days = tuple(by_date.get(d, ()) for d in all_dates)
        return cls(days=days, block=block, contracts=contracts, source=source, micro=micro,
                   log_contracts=contracts, treatment=treatment)

    def with_contracts(self, contracts: int) -> "TradeLogInput":
        k = contracts / self.contracts
        days = tuple(tuple((p * k, m * k) for p, m in day) for day in self.days)
        return replace(self, days=days, contracts=contracts)

    def describe(self) -> str:
        n_trades = sum(len(d) for d in self.days)
        traded = sum(1 for d in self.days if d)
        how = "iid days" if self.block == 1 else f"blocks of {self.block} days"
        return (f"trade log {self.source}: {len(self.days)} sessions, {traded} with trades, "
                f"{n_trades} trades, resampled as {how}, {self.contracts} "
                f"{'micro' if self.micro else 'mini'}(s)"
                + (f" (P&L resized from {self.log_contracts} in the log)"
                   if self.log_contracts not in (None, self.contracts) else "")
                + (f"; {self.treatment}" if self.treatment else ""))

    def draw_days(self, rng: np.random.Generator, n: int) -> list[Day]:
        size = len(self.days)
        if self.block == 1:
            return [self.days[i] for i in rng.integers(size, size=n).tolist()]
        out: list[Day] = []
        while len(out) < n:
            start = int(rng.integers(size))
            out.extend(self.days[(start + k) % size] for k in range(self.block))
        return out[:n]


def _parse_times(col: pd.Series, source: str = "trade log") -> pd.Series:
    """Naive timestamps are taken as they are. Timestamps with UTC offsets (which change across
    DST, e.g. -06:00 / -05:00) are converted to exchange time (Chicago) and made naive."""
    col = full_dates(col, source)
    try:
        when = pd.to_datetime(col)
    except ValueError:
        when = pd.to_datetime(col, utc=True)
    if when.dt.tz is not None:
        when = when.dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    return when


def mini_equivalents(source) -> float:
    """Position size in minis for Topstep's limits: micros count 1/10 of a mini."""
    c = source.contracts
    return c / MICROS_PER_MINI if getattr(source, "micro", False) else float(c)


def from_backtest(*args, **kwargs):
    raise NotImplementedError(
        "Futures backtest input is not built yet: it needs a futures data source. In the meantime "
        "export the backtest's trades and use the trade-log input (python -m topstep_sim tradelog "
        "FILE.csv); propbot trade CSVs (exit_time,pnl,mae) are accepted as they are.")


class DayStream:
    """Hands out days one at a time, drawing them from the input in chunks (fast and seeded)."""

    def __init__(self, source, rng: np.random.Generator, chunk: int = 64):
        # A block bootstrap draws whole blocks per call: make the chunk a multiple of the block
        # so no block is cut at a chunk boundary.
        block = max(1, int(getattr(source, "block", 1)))
        chunk = max(chunk, block)
        chunk = -(-chunk // block) * block
        self.source, self.rng, self.chunk = source, rng, chunk
        self._buf: list[Day] = []
        self._i = 0

    def next(self) -> Day:
        if self._i >= len(self._buf):
            self._buf = self.source.draw_days(self.rng, self.chunk)
            self._i = 0
        day = self._buf[self._i]
        self._i += 1
        return day


def mean_trade(source) -> float:
    """Expected net P&L per trade (for reports)."""
    if isinstance(source, ParametricInput):
        p = source.win_rate
        return source.contracts * (p * source.avg_win - (1 - p) * source.avg_loss - source.commission)
    trades = [p for day in source.days for p, _ in day]
    return float(np.mean(trades)) if trades else math.nan
