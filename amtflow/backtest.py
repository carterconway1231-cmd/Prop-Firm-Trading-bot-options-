"""Event-driven execution simulator on real quotes. One contract, one position, pessimistic fills."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from . import calendar as cal
from .config import Instrument
from .profile import Levels
from .signals import Opportunity, run_tape
from .tape import Tape

MS = 1_000_000


@dataclass
class Trade:
    symbol: str
    day: str
    setup: str
    variation: str
    level: str
    side: int
    decision_ts: int
    entry_ts: int
    entry: int                  # ticks
    stop: int
    target: int
    exit_ts: int
    exit: int
    exit_reason: str
    risk_ticks: int
    gross_ticks: int
    net: float                  # dollars per contract after fees
    r: float                    # net / (initial price risk in dollars)
    mae_ticks: int
    mfe_ticks: int
    synthetic: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _quote_at(t: Tape, ts: int) -> int:
    return int(np.searchsorted(t.q_ts, ts, side="right")) - 1


def _valid(t: Tape, i: int, x: dict) -> bool:
    return 0 < t.q_ask[i] - t.q_bid[i] <= x["max_spread_ticks"]


def _vol_ticks(t: Tape, ts: int, minutes: int = 14) -> float:
    """Mean 1-minute trade range over the last complete minutes before ts."""
    a, b = np.searchsorted(t.t_ts, [ts - minutes * 60_000 * MS, ts])
    if a == b:
        return 0.0
    m = t.t_ts[a:b] // (60_000 * MS)
    i = np.flatnonzero(np.r_[True, np.diff(m) != 0])
    return float((np.maximum.reduceat(t.t_px[a:b], i) - np.minimum.reduceat(t.t_px[a:b], i)).mean())


def simulate(t: Tape, lv: Levels, o: Opportunity, variation: str, cfg: dict, ins: Instrument) -> Trade | str:
    """Trade one signal; returns the Trade, or the reason it was skipped."""
    x, e, s = cfg["execution"], cfg["exits"], o.side
    at = o.decision_ts + x["latency_ms"] * MS
    flat = cal.ns(t.day, cfg["session"]["flatten"])
    if at >= flat:
        return "too late"
    i = _quote_at(t, at)
    if i < 0 or at - t.q_ts[i] > x["max_quote_age_ms"] * MS:
        return "stale quote"
    if not _valid(t, i, x):
        return "spread"
    entry = int(t.q_ask[i] if s > 0 else t.q_bid[i]) + s * x["entry_slippage_ticks"]

    if e["stop_mode"] == "structural":
        stop = o.extreme - s * e["stop_offset_ticks"]
    elif e["stop_mode"] == "fixed":
        stop = entry - s * e["stop_fixed_ticks"]
    elif e["stop_mode"] == "volatility":
        stop = entry - s * max(1, round(e["stop_vol_mult"] * _vol_ticks(t, o.decision_ts)))
    else:
        raise ValueError(e["stop_mode"])
    risk = s * (entry - stop)
    exit_side = t.q_bid if s > 0 else t.q_ask
    if risk <= 0 or s * (int(exit_side[i]) - stop) <= 0:
        return "already through stop"
    if e["target_mode"] == "opposite_edge" and o.setup != "C":
        target = lv.val if s < 0 else lv.vah
    elif o.setup == "C" or e["target_mode"] == "r":
        target = entry + s * round(e["continuation_r"] * risk)
    else:
        target = lv.poc
    if s * (target - entry) < 1:
        return "target already passed"

    # Everything strictly after entry, up to the time exit.
    limit = min(at + e["time_exit_minutes"] * 60_000 * MS, flat)
    qa, qb = i + 1, int(np.searchsorted(t.q_ts, limit, side="left"))
    ta, tb = np.searchsorted(t.t_ts, [at, limit], side="right")
    ex = s * exit_side[qa:qb]                                   # exit-side quote, higher is better
    tp = s * t.t_px[ta:tb]
    be = e["breakeven_at_r"]
    stop0, moved = stop, None
    if be > 0:
        hit = np.flatnonzero(ex - s * entry >= be * risk)
        moved = int(t.q_ts[qa + hit[0]]) if len(hit) else None

    def first(cond, ts):
        k = np.flatnonzero(cond)
        return int(ts[k[0]]) if len(k) else None
    qts, tts = t.q_ts[qa:qb], t.t_ts[ta:tb]
    q_lvl = np.full(len(ex), s * stop0) if moved is None else np.where(qts > moved, s * entry, s * stop0)
    t_lvl = np.full(len(tp), s * stop0) if moved is None else np.where(tts > moved, s * entry, s * stop0)
    hits = [v for v in (first(ex <= q_lvl, qts), first(tp <= t_lvl, tts)) if v is not None]
    stop_ts = min(hits) if hits else None                       # trade print or executable quote, whichever is first
    tgt_ts = first(ex >= s * target + x["target_through_ticks"], qts)

    if stop_ts is not None and (tgt_ts is None or stop_ts <= tgt_ts):       # tie: the stop wins
        lvl = entry if moved is not None and stop_ts > moved else stop0
        j = _quote_at(t, stop_ts)
        px = min(s * int(exit_side[j]), s * lvl) - x["stop_slippage_ticks"]  # a gap fills at the worse quote
        out_ts, out_px, why = stop_ts, s * px, "breakeven" if lvl != stop0 else "stop"
    elif tgt_ts is not None:
        out_ts, out_px, why = tgt_ts, target, "target"
    else:
        j = _quote_at(t, limit + x["latency_ms"] * MS)
        out_ts = max(int(t.q_ts[j]), limit + x["latency_ms"] * MS)
        out_px = int(exit_side[j]) - s * x["exit_slippage_ticks"]
        why = "time" if limit < flat else "session end"
    path = ex[: int(np.searchsorted(qts, out_ts, side="right"))]
    gross = s * (out_px - entry)
    worst = min([gross, 0] + ([int(path.min()) - s * entry] if len(path) else []))
    best = max([gross, 0] + ([int(path.max()) - s * entry] if len(path) else []))
    net = gross * ins.tick_value - ins.fee_rt
    return Trade(t.symbol, str(t.day), o.setup, variation, o.level, s, o.decision_ts, at, entry, stop0, target,
                 int(out_ts), out_px, why, risk, gross, net, net / (risk * ins.tick_value), worst, best, t.synthetic)


def run_day(t: Tape, lv: Levels, cfg: dict, ins: Instrument, opps: list[Opportunity] | None = None) -> dict:
    """All 21 combinations on one day, each as its own account with the baseline day limits."""
    opps = run_tape(t, lv, cfg) if opps is None else opps
    lim, trades, skips = cfg["limits"], [], {}
    for setup in "ABC":
        mine = [o for o in opps if o.setup == setup]
        for v in (mine[0].signals if mine else ()):
            busy, n, losses = 0, 0, 0
            for o in mine:
                if not o.signals[v]:
                    continue
                why = ("ambiguous" if o.ambiguous else "position open" if o.decision_ts < busy else
                       "daily entries" if n >= lim["max_entries_per_day"] else
                       "daily losses" if losses >= lim["max_losses_per_day"] else "")
                r = why or simulate(t, lv, o, v, cfg, ins)
                if isinstance(r, str):
                    skips[(setup, v, r)] = skips.get((setup, v, r), 0) + 1
                    continue
                trades.append(r)
                busy, n, losses = r.exit_ts, n + 1, losses + (r.net < 0)
    return {"day": str(t.day), "opportunities": opps, "trades": trades, "skips": skips}


def run(pairs, cfg: dict, ins: Instrument) -> dict:
    """pairs: iterable of (previous session Tape, session Tape). Same dated contract is mandatory."""
    from .profile import levels
    from .tape import validate
    days, excluded = [], []
    for prev, cur in pairs:
        ok, why = cal.baseline_eligible(cur.day)
        if ok and prev.day != cal.step(cur.day, -1):
            ok, why = False, "previous tape is not the preceding session"
        if ok and prev.symbol != cur.symbol:
            ok, why = False, "different contracts"
        if ok:
            bad = validate(prev)["errors"] if not validate(prev)["ok_profile"] else []
            v = validate(cur)
            bad += [] if v["ok_signals"] else v["errors"]
            ok, why = not bad, "; ".join(bad)
        if not ok:
            excluded.append((str(cur.day), why))
            continue
        days.append(run_day(cur, levels(prev, cfg["profile"]["value_area_pct"]), cfg, ins))
    return {"days": days, "excluded": excluded, "config": cfg["meta"], "instrument": ins.symbol}
