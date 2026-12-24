"""Order manager: one bracket at a time, no duplicates, reconcile before acting, flatten when in doubt.

The exchange's own report decides what became of an order. A trade that opened and closed in a blink is still counted and booked, and
an order nobody can find is a fault, never "not filled". Closing is repeated until the exchange is flat, also after a crash and after
the session end. While HALTED the market is kept flat until a person resets it: nobody should trade the same account and market
by hand meanwhile.

The journal is the memory. After a crash, a new OrderManager given a FRESH RiskEngine replays the journal and gets back
the open trade, the day's losses and entries, the balance, the drawdown floor and any kill switch.
"""
from __future__ import annotations

import hashlib
import math
from datetime import date

from .. import calendar as cal
from ..config import Instrument
from ..risk import RiskEngine, stressed_loss
from . import LIVE_EXECUTION_ENABLED
from .adapters import SIMULATED, Adapter, DisabledAdapter
from .journal import Journal

SEC = 1_000_000_000
DAY_BLOCKED = "new day with a trade still open"


class OrderManager:
    """FLAT -> SENT -> OPEN -> (CLOSING) -> FLAT. HALTED needs a person (`manual_reset`)."""

    def __init__(self, risk: RiskEngine, journal: Journal, adapter: Adapter | None = None, *, symbol: str, ins: Instrument,
                 heartbeat_s: float = 2.0):
        adapter = adapter or DisabledAdapter()
        if type(adapter) not in SIMULATED and not LIVE_EXECUTION_ENABLED:
            raise PermissionError("only the disabled and simulated adapters are allowed during research")
        self.risk, self.j, self._a = risk, journal, adapter
        self.symbol, self.ins, self.hb = symbol, ins, int(heartbeat_s * SEC)
        self.state, self.active, self.seen, self.day_over, self.day_due = "FLAT", None, set(), False, False
        self.day: date | None = None                            # the last New York date that was started or traded
        self.filled_ts: int | None = None                       # when we learned that the active entry filled
        self.last_data: int | None = None                       # None until the feed speaks, also after a restart
        self.q: tuple[int, int, int] | None = None              # last quote: time, bid, ask
        self.flat_ts: int | None = None                         # last time we asked to be flat; forgotten on a restart
        for e in self.j.read():
            self._apply(e)

    @property
    def a(self) -> Adapter:
        return self._a

    @staticmethod
    def client_id(symbol: str, decision_ts: int, setup: str, variation: str) -> str:
        """Same signal -> same id, so a retry or a restart can never send it twice."""
        return hashlib.sha256(f"{symbol}|{decision_ts}|{setup}|{variation}".encode()).hexdigest()[:20]

    # Every change of state goes through the journal first, and replay uses the same code as live running.
    def _record(self, kind: str, now: int, **data) -> None:
        try:
            self.j.write(kind, now, **data)
        except Exception:                                       # a full disk must not stop the emergency exit
            self.risk.kill("the journal cannot be written")
            self.state = "HALTED"
            self._flatten(now)
            raise
        self._apply({"kind": kind, "ts": now, **data})

    def _apply(self, e: dict) -> None:
        k = e["kind"]
        if k in ("intent", "new_day"):
            self.day = cal.day_of(e["ts"])
        if k == "intent":
            self.seen.add(e["cid"])
            self.active, self.filled_ts, self.state = e, None, "SENT"
            self.risk.reserve(self.ins.symbol, e["side"])
        elif k == "filled":
            self.risk.filled()
            self.filled_ts, self.state = e["ts"], "OPEN"
        elif k == "exit":
            self.state = "CLOSING"
        elif k == "closing":
            self.state, self.day_over = "CLOSING", True
        elif k == "day_over":
            self.day_over = True
        elif k in ("released", "closed"):
            self.risk.released() if k == "released" else self.risk.closed(e["pnl"])
            self.state, self.active, self.filled_ts, self.flat_ts = "FLAT", None, None, None
        elif k == "halt":
            self.risk.kill(e["why"])
            self.day_due |= e["why"] == DAY_BLOCKED
        elif k == "new_day":
            self.risk.new_day()
            self.state, self.day_over, self.day_due = "FLAT", False, False
        elif k == "reset":
            self.risk.st.killed, self.risk.st.streak = "", 0
            self.state = "FLAT"
        if self.risk.st.killed:
            self.state = "HALTED"

    def _flatten(self, now: int) -> None:
        """Cancel and close. Asked again until flat, but never twice within a heartbeat."""
        if self.flat_ts is None or now - self.flat_ts > self.hb:
            self.flat_ts = now
            self.a.flatten(self.symbol)

    def _report(self) -> dict:
        return self.a.report(self.active["cid"]) or {}

    @property
    def entry_ts(self) -> int | None:
        """When the open trade was filled: the exchange's time, else the moment we learned of it."""
        return self._report().get("entry_ts") or self.filled_ts

    def on_data(self, now: int) -> None:
        self.last_data = now

    def on_quote(self, now: int, bid: int, ask: int) -> None:
        self.last_data, self.q = now, (now, bid, ask)

    def submit(self, now: int, sig: dict) -> str:
        """sig: decision_ts, setup, variation, side, qty, stop, target. Empty string when sent, else the refusal.

        The possible loss is worked out here again from the last quote, whatever the caller says about size."""
        cid = self.client_id(self.symbol, sig["decision_ts"], sig["setup"], sig["variation"])
        if self.state != "FLAT":
            return f"state {self.state}"
        if self.day_over:
            return "session over"
        if cid in self.seen:
            return "duplicate signal"
        if self.q is None or now - self.q[0] > self.hb:
            return "market data stale"
        s, entry = sig["side"], self.q[2] if sig["side"] > 0 else self.q[1]
        to_stop, to_target = s * (entry - sig["stop"]), s * (sig["target"] - entry)
        if s not in (1, -1) or to_stop <= 0 or to_target <= 0:
            return "stop or target on the wrong side"
        why = self.risk.check(now, self.ins.symbol, sig["qty"], stressed_loss(to_stop, self.ins.tick_value, self.ins.fee_rt) * sig["qty"])
        if why:
            return why
        if self.a.position(self.symbol) or self.a.working(self.symbol):
            self.halt(now, "exchange shows a position or order we do not know")
            return "reconciliation failed"
        self._record("intent", now, cid=cid, **sig)             # on disk before it is sent
        try:
            self.a.bracket(cid, self.symbol, s, sig["qty"], sig["stop"], sig["target"])
        except Exception as e:                                  # lost answer or refusal: never resend, reconcile() finds out
            self._record("unknown", now, cid=cid, error=type(e).__name__)
        return ""

    def reconcile(self, now: int) -> None:
        """The exchange is the truth. Any mismatch that is not a normal step halts and flattens."""
        pos, work = self.a.position(self.symbol), self.a.working(self.symbol)
        want = self.active["side"] * self.active["qty"] if self.active else 0
        if self.state == "SENT":
            status = self._report().get("status")
            if pos == want or status == "filled":               # perhaps already out again: settle() books it
                self._record("filled", now, cid=self.active["cid"])
            elif status == "cancelled" and not pos and not work:
                self._record("released", now, cid=self.active["cid"])
            elif pos * want < 0 or abs(pos) > abs(want) or work - {self.active["cid"]}:
                self.halt(now, "unexpected position or order while an entry was pending")
            elif now - self.active["ts"] > self.hb and not self.day_over:   # stuck, or the exchange never heard of it
                self.halt(now, "the entry did not fill in time")
        elif self.state == "FLAT" and (pos or work):
            self.halt(now, "position or order while flat")
        elif self.state in ("CLOSING", "HALTED") and (pos or work):
            self._flatten(now)                                  # a crash or a lost message must not leave it open
        if self.state == "OPEN":
            if pos not in (0, want):
                self.halt(now, "position size mismatch")
            elif pos and not self.a.protected(self.symbol):
                self.halt(now, "open position without a protective stop")

    def settle(self, now: int) -> None:
        """Book the active trade from the exchange's own report once nothing is open or working any more."""
        if not self.active or self.state == "SENT" or self.a.position(self.symbol) or self.a.working(self.symbol):
            return
        r = self._report()
        if r.get("status") == "cancelled":                      # halted before the entry ever filled
            self._record("released", now, cid=self.active["cid"])
        elif r.get("status") == "filled" and r["pnl"] is not None:
            self.closed(now, r["pnl"], **{k: r[k] for k in ("entry_ts", "entry", "exit_ts", "exit", "reason") if k in r})

    def exit(self, now: int, why: str) -> None:
        """Leave the open position now, for example at the time limit. The day goes on."""
        if self.state == "OPEN":
            self._record("exit", now, why=why)
            self._flatten(now)

    def closed(self, now: int, pnl: float, **fills) -> None:
        """Book the result of the active trade, also after a halt or a session-end flatten. `fills`: prices and times for the journal."""
        if self.active is None or self.state == "SENT" or self.a.position(self.symbol):
            self.halt(now, "close reported but it does not match the exchange")
            return
        if not math.isfinite(pnl):
            raise ValueError("the result is not a number yet")
        if self.filled_ts is None:                              # a halt came before we saw the fill: it still counts as an entry
            self._record("filled", now, cid=self.active["cid"])
        before = self.risk.st.killed
        self._record("closed", now, cid=self.active["cid"], pnl=pnl, **fills)
        if self.risk.st.killed != before:                       # a line of its own, so that looser limits after a restart cannot undo it
            self._record("halt", now, why=self.risk.st.killed)

    def on_timer(self, now: int, session_end: int) -> None:
        if self.last_data is None:
            self.last_data = now                                # after a restart the feed gets one heartbeat to speak
        if now >= session_end:
            # Normal shutdown, not a fault: cancel, close, keep asking until flat, and take nothing new until new_day().
            if self.state == "OPEN":
                self._record("closing", now)
            elif not self.day_over:
                self._record("day_over", now)
            if self.state in ("SENT", "CLOSING"):
                self._flatten(now)
        elif self.state in ("SENT", "OPEN") and now - self.last_data > self.hb:
            self.halt(now, "market data lost with a position or order active")

    def new_day(self, now: int) -> None:
        """Safe to call at every start: a date that has already begun keeps its losses, its entries and its stops."""
        if self.day and cal.day_of(now) <= self.day:
            return
        self.reconcile(now)                                     # yesterday may have ended while we were down
        self.settle(now)
        if self.active or self.a.position(self.symbol) or self.a.working(self.symbol):
            self.halt(now, DAY_BLOCKED)
            return
        self._record("new_day", now)

    def halt(self, now: int, why: str) -> None:
        """Kill switch: journal first, then cancel and flatten, then refuse everything."""
        self._record("halt", now, why=why)
        self._flatten(now)

    def manual_reset(self, now: int, note: str) -> None:
        """A person clears the kill switch after looking at the exchange. Refused while anything is open. Daily limits still stand."""
        if self.a.position(self.symbol) or self.a.working(self.symbol):
            raise RuntimeError("flatten first")
        if self.active and self.filled_ts is None and self.a.report(self.active["cid"]) is None:
            self._record("released", now, cid=self.active["cid"])   # the person has checked that this order never arrived
        if self.active:
            raise RuntimeError("book the last trade with closed() first")
        self._record("reset", now, note=note)
        if self.day_due:
            self._record("new_day", now)
