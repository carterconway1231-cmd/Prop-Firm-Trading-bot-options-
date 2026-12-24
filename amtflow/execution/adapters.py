"""Where orders would go. Only two adapters exist: one refuses everything, one is an in-memory simulator.

There is deliberately no connected adapter, no network import and no credential handling in this package.
"""
from __future__ import annotations

from typing import Protocol


class ExecutionDisabled(RuntimeError):
    pass


class Adapter(Protocol):
    def bracket(self, cid: str, symbol: str, side: int, qty: int, stop: int, target: int) -> None: ...
    def flatten(self, symbol: str) -> None: ...
    def position(self, symbol: str) -> int: ...
    def working(self, symbol: str) -> set[str]: ...
    def protected(self, symbol: str) -> bool: ...


class DisabledAdapter:
    """The only adapter research code gets by default."""

    def _refuse(self, *a, **k):
        raise ExecutionDisabled("execution is disabled during research")

    bracket = flatten = position = working = protected = _refuse


class SimAdapter:
    """In-memory exchange with fault injection, for testing the order manager."""

    def __init__(self):
        self.pos: dict[str, int] = {}
        self.orders: dict[str, dict] = {}
        self.brackets: dict[str, tuple[int, int]] = {}
        self.sent: list[str] = []
        self.drop_ack = False
        self.drop_protection = False

    def bracket(self, cid, symbol, side, qty, stop, target):
        if cid in self.orders:
            raise ValueError("duplicate client id")
        self.sent.append(cid)
        self.orders[cid] = dict(symbol=symbol, side=side, qty=qty, stop=stop, target=target)
        if self.drop_ack:
            raise TimeoutError("no acknowledgement")

    def fill(self, cid):
        o = self.orders.pop(cid)
        self.pos[o["symbol"]] = self.pos.get(o["symbol"], 0) + o["side"] * o["qty"]
        if not self.drop_protection:
            self.brackets[o["symbol"]] = (o["stop"], o["target"])

    def close(self, symbol):
        self.pos[symbol] = 0
        self.brackets.pop(symbol, None)

    def flatten(self, symbol):
        self.orders = {k: v for k, v in self.orders.items() if v["symbol"] != symbol}
        self.close(symbol)

    def position(self, symbol):
        return self.pos.get(symbol, 0)

    def working(self, symbol):
        return {k for k, v in self.orders.items() if v["symbol"] == symbol}

    def protected(self, symbol):
        return symbol in self.brackets
