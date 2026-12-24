"""The autonomous loop, in simulation only: signal -> plan -> size -> risk check -> bracket -> exits -> journal.

Deterministic, no language model, one market, one frozen setup and variation. The OrderManager accepts only the disabled
and the simulated adapters, so nothing here can reach a market. `PaperExchange` fills orders from recorded quotes and
trades with the backtester's rules: a replay must give exactly the trades of the backtest, and tests check that it does.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .. import calendar as cal
from ..backtest import plan
from ..config import Instrument, instrument
from ..orderflow import MIN
from ..profile import Levels, levels
from ..report import is_sealed, look, mark
from ..risk import AccountLimits, RiskEngine
from ..signals import CANDIDATES, NQ_SIZES, SETUPS, VARIATIONS, Ear, SignalEngine
from ..tape import DataError, Tape, check_lock, validate
from .adapters import MS, PaperExchange, SimAdapter
from .journal import Journal
from .oms import OrderManager


class Autopilot:
    """Feed it quotes, trades and a clock. It decides, sizes, sends, protects, exits and books. `log` says why for each signal."""

    def __init__(self, day, levels: Levels, cfg: dict, ins: Instrument, oms: OrderManager, setup: str = "B",
                 variation: str = "reward", trade_silence_s: float = 15.0):
        e, p = cfg["exits"], cfg["profile"]
        if cfg["execution"]["entry"] != "market" or e["stop_mode"] == "volatility" or e["trail"] != "none" or e["partial_at_r"] \
                or e["breakeven_at_r"] or p["source"] != "rth" or p["sessions"] != 1:
            raise ValueError("the autopilot runs market entries with a fixed bracket from the last session's levels only")
        if setup not in SETUPS or variation not in (*VARIATIONS, *CANDIDATES):
            raise ValueError(f"unknown strategy {setup}/{variation}")
        if not ins.calibrated and variation in NQ_SIZES:
            raise ValueError(f"the 10- and 40-lot numbers are not made for {ins.symbol}")
        self.engine = SignalEngine(levels, cal.ns(day, cfg["session"]["open"]), cal.ns(day, cfg["session"]["close"]), cfg)
        self.lv, self.cfg, self.ins, self.m, self.want = levels, cfg, ins, oms, (setup, variation)
        self.flat, self.hold = cal.ns(day, cfg["session"]["flatten"]), e["time_exit_minutes"] * MIN
        oms.risk.hours = (self.engine.open, self.flat)
        self.q: tuple[int, int, int] | None = None
        self.ear = Ear(self.engine, oms.hb, int(trade_silence_s * 1000) * MS)
        self.log: list[tuple[int, str]] = []

    def catch_up(self, trades, quotes=()) -> None:
        """After a restart: rebuild the day's signal state from the recorded trades without acting on old signals.

        `quotes` are the times of the recorded quotes. Without them a longer pause between two trades counts as a silent feed,
        because nothing proves that the feed was alive."""
        for r in sorted([*((t,) for t in quotes), *trades], key=lambda r: r[0]):    # quotes before trades at one instant, as in `replay`
            trade = len(r) > 1
            self.ear.hear(r[0], trade)
            self.ear.tell(self.engine.on_trade(*r) if trade else self.engine.on_clock(r[0]))

    def due(self) -> int | None:
        """When the open trade reaches its time limit."""
        return self.m.entry_ts + self.hold if self.m.state == "OPEN" else None

    def on_quote(self, ts: int, bid: int, ask: int) -> None:
        self.ear.hear(ts)
        self.q = (ts, bid, ask)
        self.m.on_quote(ts, bid, ask)

    def on_trade(self, ts: int, px: int, sz: int, side: int) -> None:
        self.ear.hear(ts, trade=True)
        self.m.on_data(ts)
        self._act(self.engine.on_trade(ts, px, sz, side), ts)

    def on_timer(self, now: int) -> None:
        """Call this many times a second, also when no data arrives."""
        m = self.m
        m.reconcile(now)                                        # first learn what the exchange did, then protect, then decide
        m.settle(now)
        if (due := self.due()) is not None and now >= due:
            m.exit(now, "time")
        m.on_timer(now, self.flat)
        self._act(self.engine.on_clock(now), now)

    def _act(self, opportunities, now: int) -> None:
        self.ear.tell(opportunities)
        setup, variation = self.want
        for o in opportunities:
            if o.setup == setup and (o.signals.get(variation) or o.extra.get(variation)):
                self.log.append((o.decision_ts, self._send(o, now) or "sent"))

    def _send(self, o, now: int) -> str:
        x = self.cfg["execution"]
        if o.ambiguous:
            return "ambiguous"
        if now - o.decision_ts > x["max_quote_age_ms"] * MS:
            return "signal too old"
        if self.ear.doubts(o, now):
            return "the feed was silent, so this signal may be wrong"
        if self.q is None:
            return "stale quote"
        ts, bid, ask = self.q
        p = plan(o, o.lv or self.lv, bid, ask, now - ts, self.cfg)
        if isinstance(p, str):
            return p
        _, stop, target, risk = p
        qty = self.m.risk.size(risk, self.ins.tick_value, self.ins.fee_rt)
        if qty < 1:
            return "risk budget cannot support one contract"
        return self.m.submit(now, {"decision_ts": o.decision_ts, "setup": o.setup, "variation": self.want[1], "side": o.side,
                                   "qty": qty, "stop": int(stop), "target": int(target)})


def replay(tape: Tape, pilot: Autopilot, ex: PaperExchange, start: int = 0, stop: int = 1 << 62) -> None:
    """Run the part of a recorded session after `start` and up to `stop` through the loop.

    The exchange sees each instant first. The pilot's clock ticks at every minute and 100 ms after it, at the time limit of an
    open trade, and whenever the exchange has filled something (a live loop ticks many times a second)."""
    o, c = pilot.engine.open, pilot.engine.close
    timers = [t for m in range(o, c + MIN, MIN) for t in (m, m + ex.lag) if start < t <= stop]

    last, known = start, (ex.live, len(ex.done))

    def wake(now: int) -> None:
        nonlocal known
        pilot.on_timer(now)
        known = (ex.live, len(ex.done))

    def tick(to: int) -> None:
        nonlocal last
        while True:
            due = pilot.due()
            next_ = min([*timers[:1], *([due] if due is not None and due > last else [])], default=to + 1)
            if next_ > to:
                return
            if timers and timers[0] == next_:
                timers.pop(0)
            last = next_
            ex.advance(last)
            wake(last)
    ts = np.concatenate([tape.q_ts, tape.t_ts])
    order = np.lexsort((np.arange(len(ts)) >= len(tape.q_ts), ts))      # quotes before trades at one instant
    order = order[(ts[order] > start) & (ts[order] <= stop)]
    q = list(zip(tape.q_bid.tolist(), tape.q_ask.tolist()))
    t = list(zip(tape.t_px.tolist(), tape.t_sz.tolist(), tape.t_side.tolist()))
    idx, when, k = order.tolist(), ts[order].tolist(), 0
    while k < len(idx):
        now, quotes, trades = when[k], [], []
        tick(now)
        while k < len(idx) and when[k] == now:
            i = idx[k]
            quotes.append(q[i]) if i < len(q) else trades.append(t[i - len(q)])
            k += 1
        ex.events(now, quotes, [p for p, _, _ in trades])
        if known != (ex.live, len(ex.done)):
            wake(now)
        if quotes:
            pilot.on_quote(now, *quotes[-1])
        for r in trades:
            pilot.on_trade(now, *r)
    tick(stop)


ACCOUNT = ("starting_balance", "trailing_drawdown", "drawdown_locks_at")


def _manager(journal: str, limits: AccountLimits, ex: SimAdapter, symbol: str, ins: Instrument) -> OrderManager:
    """The order manager with the memory of this journal. A journal belongs to one account and counts its profit and loss itself."""
    m = OrderManager(RiskEngine(limits), Journal(journal), ex, symbol=symbol, ins=ins)
    was = next((e for e in m.j.read() if e["kind"] == "account"), {})
    for k in was.keys() & set(ACCOUNT):
        if was[k] != getattr(limits, k):
            raise DataError(f"this journal was started with {k} = {was[k]}, not {getattr(limits, k)}: keep the numbers of day one")
    if m.active:
        raise DataError("an earlier run stopped in the middle of a trade and its simulated exchange is gone: replay all days into a new journal")
    return m


def by_hand(journal: str, limits: AccountLimits, what: str, note: str) -> dict:
    """A person presses the kill switch ("halt") or clears it ("reset") between two runs.

    Stamped right after the journal's last line. With the present time, the journal would refuse every recorded day from then on."""
    if not Path(journal).exists():
        raise DataError(f"there is no journal {journal}")
    m = _manager(journal, limits, SimAdapter(), "", instrument("NQ"))           # nothing is open, so the market does not matter
    now = m.j.read()[-1]["ts"] + 1
    m.halt(now, f"by hand: {note}") if what == "halt" else m.manual_reset(now, note)
    return {"state": m.state, "kill_switch": m.risk.st.killed, "balance": round(m.risk.st.balance, 2)}


def run_day(prev: Tape, cur: Tape, cfg: dict, limits: AccountLimits, journal: str, setup: str = "B", variation: str = "reward",
            exam: bool = False, no_trade=(), final: bool = False) -> dict:
    """One recorded session, start to finish. The journal carries balance and limits over to the next day's run.

    `no_trade`: news windows without new entries, New York time, for example ["13:55-14:15"].
    `final`: a day from the sealed part of the calendar may be shown; the look is logged."""
    for t in (prev, cur):
        check_lock(t.day, exam, t.symbol)
    sealed = not cur.synthetic and is_sealed(str(cur.day), final)
    windows = [(*(cal.ns(cur.day, x) for x in w.split("-")), w) for w in no_trade]
    first, last = (cal.ns(cur.day, cfg["session"][k]) for k in ("open", "flatten"))
    if any(a >= b or b <= first or a >= last for a, b, _ in windows):
        raise ValueError(f"a news window must end after it starts and touch the trading hours, on a 24-hour clock: {list(no_trade)}")
    ok, why = cal.baseline_eligible(cur.day)
    if not ok or prev.day != cal.step(cur.day, -1) or prev.symbol != cur.symbol or {prev.kind, cur.kind} != {"rth"} \
            or prev.synthetic != cur.synthetic or not validate(cur)["ok_signals"]:
        raise DataError(why if not ok else "needs the complete session just before, same contract, and a clean tape")
    ins = instrument(cur.symbol[:-2])
    ex = PaperExchange(cfg, ins)
    m, midnight = _manager(journal, limits, ex, cur.symbol, ins), cal.ns(cur.day, "00:00")
    if not (old := m.j.read()):
        m.j.write("account", midnight - 1, **{k: getattr(limits, k) for k in ACCOUNT})
    elif old[-1]["ts"] >= midnight:
        raise DataError(f"this journal already reaches {cur.day}; replay a day into a fresh one")
    m.new_day(cal.ns(cur.day, "09:29"))
    m.risk.blackouts = windows
    pilot = Autopilot(cur.day, levels(prev, cfg["profile"]["value_area_pct"]), cfg, ins, m, setup, variation)
    raw = [getattr(t, f).tobytes() for t in (prev, cur) for f in ("t_ts", "t_px", "t_sz", "t_side", "q_ts", "q_bid", "q_ask")]
    earlier = look(cfg["meta"], ins, [str(cur.day)], mark(setup, variation, *raw)) if sealed else []      # another strategy is another look
    replay(cur, pilot, ex)
    s = m.risk.st
    return {"day": str(cur.day), "strategy": f"{setup}/{variation}", "config": cfg["meta"]["name"], "simulated": True,
            "synthetic": cur.synthetic, "earlier_looks": len(earlier),
            "signals": [{"decision_ts": ts, "result": r} for ts, r in pilot.log], "trades": list(ex.done.values()),
            "state": m.state, "kill_switch": s.killed, "day_pnl": round(s.day_pnl, 2), "balance": round(s.balance, 2)}
