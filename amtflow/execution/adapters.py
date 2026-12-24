"""Where orders would go. Only three adapters exist: one refuses everything, two are make-believe exchanges in memory.

There is deliberately no connected adapter, no network import and no credential handling in this package.
"""
from __future__ import annotations

from typing import Protocol

from ..config import Instrument

MS = 1_000_000


class ExecutionDisabled(RuntimeError):
    pass


class Adapter(Protocol):
    """What the order manager asks. The answers must come from the exchange, never from what we remember sending."""
    def bracket(self, cid: str, symbol: str, side: int, qty: int, stop: int, target: int) -> None: ...
    def flatten(self, symbol: str) -> None: ...             # cancel every order and close the position
    def position(self, symbol: str) -> int: ...
    def working(self, symbol: str) -> set[str]: ...
    def protected(self, symbol: str) -> bool: ...

    def report(self, cid: str) -> dict | None:
        """None: the exchange has never seen this id. Otherwise {"status", ...}: "working" may still fill, "cancelled" is dead and
        nothing filled, "filled" is dead and something filled, with "entry_ts" and "pnl" (None until the money is known)."""


class DisabledAdapter:
    """The only adapter research code gets by default."""

    def _refuse(self, *a, **k):
        raise ExecutionDisabled("execution is disabled during research")

    bracket = flatten = position = working = protected = report = _refuse


class SimAdapter:
    """In-memory exchange for testing the order manager. `faults` makes it misbehave:

    "ack" orders arrive but the answer is lost; "listing" orders arrive but are not shown yet; "flatten" the request is lost;
    "protection" fills come without stop and target; "report" fills are not reported yet."""

    def __init__(self):
        self.pos: dict[str, int] = {}
        self.orders: dict[str, dict] = {}
        self.brackets: dict[str, tuple[int, int]] = {}
        self.sent: list[str] = []
        self.done: dict[str, dict] = {}
        self.faults: set[str] = set()

    def bracket(self, cid, symbol, side, qty, stop, target):
        if cid in self.sent:
            raise ValueError("duplicate client id")
        self.sent.append(cid)
        self.orders[cid] = dict(symbol=symbol, side=side, qty=qty, stop=stop, target=target)
        if "ack" in self.faults:
            raise TimeoutError("no acknowledgement")

    def fill(self, cid):
        o = self.orders.pop(cid)
        self.done[cid] = {**o, "entry_ts": 0, "pnl": None}
        self.pos[o["symbol"]] = self.pos.get(o["symbol"], 0) + o["side"] * o["qty"]
        if "protection" not in self.faults:
            self.brackets[o["symbol"]] = (o["stop"], o["target"])

    def close(self, symbol, pnl=None):
        self.pos[symbol] = 0
        self.brackets.pop(symbol, None)
        if pnl is not None:
            self.done[next(reversed(self.done))]["pnl"] = pnl

    def flatten(self, symbol):
        if "flatten" not in self.faults:
            if "listing" not in self.faults:                # what has not arrived cannot be cancelled
                self.orders = {k: v for k, v in self.orders.items() if v["symbol"] != symbol}
            self.close(symbol)

    def position(self, symbol):
        return self.pos.get(symbol, 0)

    def working(self, symbol):
        return set() if "listing" in self.faults else {k for k, v in self.orders.items() if v["symbol"] == symbol}

    def protected(self, symbol):
        return symbol in self.brackets

    def report(self, cid):
        if cid not in self.sent or "listing" in self.faults:
            return None
        if cid in self.orders:
            return {"status": "working"}
        if cid not in self.done:
            return {"status": "cancelled"}
        return None if "report" in self.faults else {"status": "filled", **self.done[cid]}


class PaperExchange(SimAdapter):
    """A make-believe exchange for one market, driven by the tape. It knows nothing about signals."""

    def __init__(self, cfg: dict, ins: Instrument):
        super().__init__()
        self.x, self.ins, self.lag = cfg["execution"], ins, cfg["execution"]["latency_ms"] * MS
        self.now, self.bid, self.ask = 0, 0, 0
        self.due: tuple[int, str] | None = None                 # an entry (its id) or "exit" on its way to the market
        self.live = ""                                          # id of the open trade

    def bracket(self, cid, symbol, side, qty, stop, target):
        super().bracket(cid, symbol, side, qty, stop, target)
        self.due = (self.now + self.lag, cid)

    def flatten(self, symbol):
        self.orders.clear()                                     # a pending entry is cancelled at once
        if self.live:
            self.brackets.pop(symbol, None)
            self.due = (self.now + self.lag, "exit")
        else:
            self.due = None

    def protected(self, symbol):
        return symbol in self.brackets

    def advance(self, to: int) -> None:
        """Time moves to `to`. Anything due before that fills at the quote in force when it arrived."""
        if self.due and self.due[0] < to:
            at, what = self.due
            self.due = None
            if what == "exit":
                o = self.done[self.live]
                self._leave(at, (self.bid if o["side"] > 0 else self.ask) - o["side"] * self.x["exit_slippage_ticks"], "exit")
            else:
                o = self.orders[what]
                self.fill(what)
                self.live, s = what, o["side"]
                px = (self.ask if s > 0 else self.bid) + s * self.x["entry_slippage_ticks"]
                self.done[what] = {**o, "entry_ts": at, "entry": px, "pnl": None}
                self._look(at, [(self.bid, self.ask)], ())
        self.now = to

    def events(self, ts: int, quotes, prints) -> None:
        """Everything that happened at one instant."""
        self.advance(ts)
        if quotes:
            self.bid, self.ask = quotes[-1]
        if self.brackets:
            self._look(ts, quotes, prints)

    def _look(self, ts, quotes, prints) -> None:
        o = self.done[self.live]
        s, stop, target = o["side"], o["stop"], o["target"]
        out = [s * (b if s > 0 else a) for b, a in quotes]
        if any(s * p <= s * stop for p in prints) or (self.x["stop_trigger"] == "trade_or_quote" and any(q <= s * stop for q in out)):
            here = s * (self.bid if s > 0 else self.ask)
            self._leave(ts, s * (min(here, s * stop, *(s * p for p in prints)) - self.x["stop_slippage_ticks"]), "stop")
        elif any(q >= s * target + self.x["target_through_ticks"] for q in out):
            self._leave(ts, target, "target")

    def _leave(self, ts, px, why) -> None:
        o = self.done[self.live]
        ticks = o["side"] * (px - o["entry"])
        o |= {"exit_ts": ts, "exit": px, "reason": why, "pnl": (ticks * self.ins.tick_value - self.ins.fee_rt) * o["qty"]}
        self.close(o["symbol"])
        self.live, self.due = "", None


SIMULATED = (DisabledAdapter, SimAdapter, PaperExchange)    # exactly these types; a subclass does not count
