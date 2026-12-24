"""Independent risk engine. It can only refuse or shrink a trade. No default balances: every limit is supplied."""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AccountLimits:
    """Filled in from the account's own written rules. Nothing here has a made-up default."""
    max_loss_per_trade: float
    max_daily_loss: float
    max_contracts: int
    starting_balance: float
    trailing_drawdown: float            # distance from the highest end-of-day balance
    drawdown_locks_at: float | None = None      # the floor never rises above this; None = it never locks
    max_entries_per_day: int = 2
    max_losses_per_day: int = 2
    max_consecutive_losses: int = 4     # across days; needs a manual reset


@dataclass
class RiskState:
    balance: float
    high_eod: float
    day_pnl: float = 0.0
    entries: int = 0
    losses: int = 0
    streak: int = 0
    killed: str = ""
    open_risk: dict = field(default_factory=dict)       # symbol root -> side


DAILY = "daily loss limit reached"                      # the only stop that ends by itself, with the day
GROUPS = {"NQ": "equity", "MNQ": "equity", "ES": "equity", "MES": "equity"}


def stressed_loss(stop_ticks: int, tick_value: float, fee_rt: float) -> float:
    """What one contract may lose at its stop: 1 tick of slippage and 4 ticks for a gap on top of the distance, plus fees."""
    return (stop_ticks + 1 + 4) * tick_value + fee_rt


class RiskEngine:
    def __init__(self, limits: AccountLimits, state: RiskState | None = None):
        for k in ("max_loss_per_trade", "max_daily_loss", "trailing_drawdown", "starting_balance"):
            if not 0 < getattr(limits, k) < math.inf:
                raise ValueError(f"{k} must be a positive amount")
        for k in ("max_contracts", "max_entries_per_day", "max_losses_per_day", "max_consecutive_losses"):
            if type(getattr(limits, k)) is not int or getattr(limits, k) < 1:
                raise ValueError(f"{k} must be a whole number of at least 1")
        if limits.trailing_drawdown > limits.starting_balance:
            raise ValueError("trailing_drawdown is larger than starting_balance, so the floor would lie below zero")
        lock = limits.drawdown_locks_at
        if lock is not None and not limits.starting_balance - limits.trailing_drawdown <= lock < math.inf:
            raise ValueError("drawdown_locks_at is below the floor of day one; leave the line out if the floor never locks")
        self.lim = limits
        self.st = state or RiskState(limits.starting_balance, limits.starting_balance)
        self.blackouts: list[tuple[int, int, str]] = []
        self.hours: tuple[int, int] | None = None       # (first entry ns, last entry ns); unset = no trading

    @property
    def floor(self) -> float:
        f = self.st.high_eod - self.lim.trailing_drawdown
        return f if self.lim.drawdown_locks_at is None else min(f, self.lim.drawdown_locks_at)

    def budget(self) -> float:
        """What the next trade may lose: the smallest remaining allowance."""
        return min(self.lim.max_loss_per_trade, self.lim.max_daily_loss + min(self.st.day_pnl, 0.0),
                   self.st.balance - self.floor)

    def size(self, stop_ticks: int, tick_value: float, fee_rt: float) -> int:
        """Whole contracts, rounded down, against the stressed loss per contract."""
        if stop_ticks <= 0:
            return 0
        return max(0, min(math.floor(self.budget() / stressed_loss(stop_ticks, tick_value, fee_rt)), self.lim.max_contracts))

    def check(self, now: int, symbol: str, contracts: int, loss: float) -> str:
        """An empty string means allowed; otherwise the reason it is refused. `loss`: what the whole order may lose at its stop, slippage and a gap included.

        One position or order at a time across all listed markets, so opposing or stacked correlated exposure
        (NQ against ES, or NQ with MNQ) cannot arise."""
        s, grp = self.st, GROUPS.get(symbol)
        if s.killed:
            return f"kill switch: {s.killed}"
        if grp is None:
            return "unknown market"
        if self.hours is None or not self.hours[0] <= now < self.hours[1]:
            return "outside trading hours"
        for a, b, why in self.blackouts:
            if a <= now < b:
                return f"news: {why}"
        if s.open_risk:
            return "position or order already active in a correlated market"
        if s.entries >= self.lim.max_entries_per_day:
            return "daily entries"
        if s.losses >= self.lim.max_losses_per_day:
            return "daily losses"
        if s.streak >= self.lim.max_consecutive_losses:
            return "consecutive losses"
        if self.budget() <= 0:
            return "no risk budget left"
        if type(contracts) is not int or not 0 < contracts <= self.lim.max_contracts:
            return "contract count"
        if not 0 < loss <= self.budget():
            return "planned loss above the risk budget"
        return ""

    def reserve(self, symbol: str, side: int) -> None:
        self.st.open_risk = {symbol: side}

    def filled(self) -> None:
        self.st.entries += 1

    def closed(self, pnl: float) -> None:
        s = self.st
        s.open_risk = {}
        s.balance += pnl
        s.day_pnl += pnl
        s.losses += pnl < 0
        s.streak = s.streak + 1 if pnl < 0 else 0
        if s.balance <= self.floor:
            self.kill("drawdown floor reached")
        elif s.day_pnl <= -self.lim.max_daily_loss:
            self.kill(DAILY)

    def released(self) -> None:
        self.st.open_risk = {}

    def new_day(self) -> None:
        s = self.st
        if s.open_risk:
            raise RuntimeError("new day with a position open")
        s.high_eod = max(s.high_eod, s.balance)
        s.day_pnl, s.entries, s.losses = 0.0, 0, 0
        if s.killed == DAILY:
            s.killed = ""

    def kill(self, why: str) -> None:
        """The first reason stays, except that any other reason replaces the daily limit, which would expire overnight."""
        if self.st.killed in ("", DAILY):
            self.st.killed = why
