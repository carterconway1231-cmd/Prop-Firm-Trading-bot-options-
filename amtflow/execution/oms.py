"""Order manager: one bracket at a time, no duplicates, reconcile before acting, flatten when in doubt.

The journal is the memory. After a crash, a new OrderManager given a FRESH RiskEngine replays the journal and gets back
the open trade, the day's losses and entries, the balance, the drawdown floor and any kill switch.
"""
from __future__ import annotations

import hashlib

from ..risk import RiskEngine
from . import LIVE_EXECUTION_ENABLED
from .adapters import Adapter, DisabledAdapter, SimAdapter
from .journal import Journal

SEC = 1_000_000_000


class OrderManager:
    """FLAT -> SENT -> OPEN -> (CLOSING) -> FLAT. HALTED needs a person (`manual_reset`)."""

    def __init__(self, risk: RiskEngine, journal: Journal, adapter: Adapter | None = None, *, symbol: str, root: str,
                 heartbeat_s: float = 2.0):
        adapter = adapter or DisabledAdapter()
        if not isinstance(adapter, (DisabledAdapter, SimAdapter)) and not LIVE_EXECUTION_ENABLED:
            raise PermissionError("only the disabled and simulated adapters are allowed during research")
        self.risk, self.j, self.a = risk, journal, adapter
        self.symbol, self.root, self.hb = symbol, root, int(heartbeat_s * SEC)
        self.state, self.active, self.seen, self.last_data, self.day_over = "FLAT", None, set(), 0, False
        for e in self.j.read():
            self._apply(e)

    @staticmethod
    def client_id(symbol: str, decision_ts: int, setup: str, variation: str) -> str:
        """Same signal -> same id, so a retry or a restart can never send it twice."""
        return hashlib.sha256(f"{symbol}|{decision_ts}|{setup}|{variation}".encode()).hexdigest()[:20]

    # Every change of state goes through the journal first, and replay uses the same code as live running.
    def _record(self, kind: str, now: int, **data) -> None:
        self.j.write(kind, now, **data)
        self._apply({"kind": kind, "ts": now, **data})

    def _apply(self, e: dict) -> None:
        k = e["kind"]
        if k == "intent":
            self.seen.add(e["cid"])
            self.active, self.state = e, "SENT"
            self.risk.reserve(self.root, e["side"])
        elif k == "filled":
            self.risk.filled()
            self.state = "OPEN"
        elif k == "closing":
            self.state, self.day_over = "CLOSING", True
        elif k == "day_over":
            self.day_over = True
        elif k == "released":
            self.risk.released()
            self.state, self.active = "FLAT", None
        elif k == "closed":
            self.risk.closed(e["pnl"])
            self.state, self.active = "FLAT", None
        elif k == "halt":
            self.risk.kill(e["why"])
        elif k == "new_day":
            self.risk.new_day()
            self.state, self.day_over = "FLAT", False
        elif k == "reset":
            self.risk.st.killed, self.risk.st.streak = "", 0
            self.state = "FLAT"
        if self.risk.st.killed:
            self.state = "HALTED"

    def on_data(self, now: int) -> None:
        self.last_data = now

    def submit(self, now: int, sig: dict) -> str:
        """sig: decision_ts, setup, variation, side, qty, stop, target. Empty string when sent, else the refusal."""
        cid = self.client_id(self.symbol, sig["decision_ts"], sig["setup"], sig["variation"])
        if self.state != "FLAT":
            return f"state {self.state}"
        if self.day_over:
            return "session over"
        if cid in self.seen:
            return "duplicate signal"
        if now - self.last_data > self.hb:
            return "market data stale"
        why = self.risk.check(now, self.root, sig["qty"])
        if why:
            return why
        if self.a.position(self.symbol) or self.a.working(self.symbol):
            self.halt(now, "exchange shows a position or order we do not know")
            return "reconciliation failed"
        self._record("intent", now, cid=cid, **sig)          # on disk before it is sent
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
                self._record("filled", now, cid=self.active["cid"])
            elif pos == 0 and not work:
                self._record("released", now, cid=self.active["cid"])
            elif pos != 0 or work != {self.active["cid"]}:
                self.halt(now, "unexpected position or order while an entry was pending")
        elif self.state == "FLAT" and (pos or work):
            self.halt(now, "position or order while flat")
        if self.state == "OPEN":
            if pos not in (0, want):
                self.halt(now, "position size mismatch")
            elif pos and not self.a.protected(self.symbol):
                self.halt(now, "open position without a protective stop")

    @property
    def awaiting_pnl(self) -> bool:
        """The position is gone at the exchange but its result is not booked yet: call closed() from the fills."""
        return self.active is not None and self.state != "SENT" and self.a.position(self.symbol) == 0

    def closed(self, now: int, pnl: float) -> None:
        """Book the result of the active trade, also after a halt or a session-end flatten."""
        if self.active is None or self.state == "SENT" or self.a.position(self.symbol):
            self.halt(now, "close reported but it does not match the exchange")
            return
        self._record("closed", now, cid=self.active["cid"], pnl=pnl)

    def on_timer(self, now: int, session_end: int) -> None:
        if now >= session_end and not self.day_over:
            # Normal shutdown: cancel and flatten, and take nothing new until new_day(). Not a fault.
            self._record("closing" if self.state == "OPEN" else "day_over", now)
            if self.state in ("SENT", "CLOSING"):
                self.a.flatten(self.symbol)
        elif self.state in ("SENT", "OPEN") and now - self.last_data > self.hb:
            self.halt(now, "market data lost with a position or order active")

    def new_day(self, now: int) -> None:
        if self.active or self.a.position(self.symbol) or self.a.working(self.symbol):
            self.halt(now, "new day with a trade still open")
            return
        self._record("new_day", now)

    def halt(self, now: int, why: str) -> None:
        """Kill switch: journal first, then cancel and flatten, then refuse everything."""
        self._record("halt", now, why=why)
        self.a.flatten(self.symbol)

    def manual_reset(self, now: int, note: str) -> None:
        """A person clears the kill switch. Refused while anything is open. Daily limits still stand."""
        if self.a.position(self.symbol) or self.a.working(self.symbol):
            raise RuntimeError("flatten first")
        if self.active:
            raise RuntimeError("book the last trade with closed() first")
        self._record("reset", now, note=note)
