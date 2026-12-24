"""Order manager: one bracket at a time, no duplicates, reconcile before acting, flatten when in doubt."""
from __future__ import annotations

import hashlib

from ..risk import RiskEngine
from .adapters import Adapter, DisabledAdapter, SimAdapter
from .journal import Journal
from . import LIVE_EXECUTION_ENABLED

SEC = 1_000_000_000


class OrderManager:
    """States: FLAT -> SENT -> OPEN -> FLAT, or HALTED (needs a person)."""

    def __init__(self, risk: RiskEngine, journal: Journal, adapter: Adapter | None = None, *, symbol: str, root: str,
                 heartbeat_s: float = 2.0):
        adapter = adapter or DisabledAdapter()
        if not isinstance(adapter, (DisabledAdapter, SimAdapter)) and not LIVE_EXECUTION_ENABLED:
            raise PermissionError("only the disabled and simulated adapters are allowed during research")
        self.risk, self.j, self.a = risk, journal, adapter
        self.symbol, self.root, self.hb = symbol, root, int(heartbeat_s * SEC)
        self.state, self.active, self.seen, self.last_data = "FLAT", None, set(), 0
        self._recover()

    @staticmethod
    def client_id(symbol: str, decision_ts: int, setup: str, variation: str) -> str:
        """Same signal -> same id, so a retry or a restart can never send it twice."""
        return hashlib.sha256(f"{symbol}|{decision_ts}|{setup}|{variation}".encode()).hexdigest()[:20]

    def _recover(self) -> None:
        for e in self.j.read():
            k = e["kind"]
            if k == "intent":
                self.seen.add(e["cid"])
                self.active, self.state = e, "SENT"
            elif k == "filled":
                self.state = "OPEN"
            elif k in ("closed", "released"):
                self.state, self.active = "FLAT", None
            elif k == "halt":
                self.risk.kill(e["why"])
        if self.risk.st.killed:
            self.state = "HALTED"

    def on_data(self, now: int) -> None:
        self.last_data = now

    def submit(self, now: int, sig: dict) -> str:
        """sig: decision_ts, setup, variation, side, qty, stop, target. Returns "" when sent, else the refusal."""
        cid = self.client_id(self.symbol, sig["decision_ts"], sig["setup"], sig["variation"])
        if self.state != "FLAT":
            return f"state {self.state}"
        if cid in self.seen:
            return "duplicate signal"
        if now - self.last_data > self.hb:
            return "market data stale"
        why = self.risk.check(now, self.root, sig["side"], sig["qty"])
        if why:
            return why
        if self.a.position(self.symbol) or self.a.working(self.symbol):
            self.halt(now, "exchange shows a position or order we do not know")
            return "reconciliation failed"
        self.j.write("intent", now, cid=cid, **sig)          # on disk before it is sent
        self.seen.add(cid)
        self.active, self.state = {"cid": cid, **sig}, "SENT"
        self.risk.reserve(self.root, sig["side"])
        try:
            self.a.bracket(cid, self.symbol, sig["side"], sig["qty"], sig["stop"], sig["target"])
        except TimeoutError:
            self.j.write("unknown", now, cid=cid)            # never resend; reconcile() decides
        return ""

    def reconcile(self, now: int) -> None:
        """The exchange is the truth. Any mismatch that is not a normal step halts and flattens."""
        pos, work = self.a.position(self.symbol), self.a.working(self.symbol)
        want = self.active["side"] * self.active["qty"] if self.active else 0
        if self.state == "SENT":
            if pos == want:
                self.j.write("filled", now, cid=self.active["cid"])
                self.risk.filled()
                self.state = "OPEN"
            elif pos == 0 and not work:
                self.j.write("released", now, cid=self.active["cid"])
                self.risk.released()
                self.state, self.active = "FLAT", None
            elif pos != 0 or work != {self.active["cid"]}:
                self.halt(now, "unexpected position or order while an entry was pending")
        elif self.state == "FLAT" and (pos or work):
            self.halt(now, "position or order while flat")
        if self.state == "OPEN":
            if pos not in (0, want):
                self.halt(now, "position size mismatch")
            elif pos and not self.a.protected(self.symbol):
                self.halt(now, "open position without a protective stop")

    def closed(self, now: int, pnl: float) -> None:
        if self.state != "OPEN" or self.a.position(self.symbol):
            self.halt(now, "close reported but the position is not flat")
            return
        self.j.write("closed", now, cid=self.active["cid"], pnl=pnl)
        self.risk.closed(pnl)
        self.state, self.active = ("HALTED" if self.risk.st.killed else "FLAT"), None

    def on_timer(self, now: int, session_end: int) -> None:
        if self.state in ("SENT", "OPEN") and now - self.last_data > self.hb:
            self.halt(now, "market data lost with a position or order active")
        elif now >= session_end and self.state in ("SENT", "OPEN"):
            self.halt(now, "session end")

    def halt(self, now: int, why: str) -> None:
        """Kill switch: journal first, then cancel and flatten, then refuse everything."""
        self.j.write("halt", now, why=why)
        self.risk.kill(why)
        self.state = "HALTED"
        self.a.flatten(self.symbol)
