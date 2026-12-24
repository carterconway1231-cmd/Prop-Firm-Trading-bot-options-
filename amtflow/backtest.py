"""Event-driven execution simulator on real quotes. One contract, one position, pessimistic fills."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date
from itertools import chain
from multiprocessing import get_context

import numpy as np

from . import calendar as cal
from .config import DIR, Instrument, instruments
from .orderflow import MIN
from .profile import Levels, by_price, composite, shape
from .signals import NQ_SIZES, VARIATIONS, Opportunity, run_tape
from .tape import DataError, Tape, check_lock, validate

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
    risk_ticks: int             # planned when the order was sent; position size and R use this
    gross_ticks: float          # half ticks are possible only with a partial exit
    net: float                  # dollars per contract after fees
    r: float                    # net / (planned risk in dollars)
    mae_ticks: int
    mfe_ticks: int
    synthetic: bool

    def to_dict(self) -> dict:
        return asdict(self)


EVENT_YEARS = ("2021", "2024")      # what config/events.csv covers


def events() -> dict[str, str]:
    """{day: "CPI" | "FOMC" | "NFP"} from the BLS and Fed schedules in config/events.csv."""
    out = {}
    for line in (DIR / "events.csv").read_text().splitlines()[1:]:
        d, _, kind = line.split(",")
        out[d] = f"{out[d]}+{kind}" if d in out else kind
    return out


def _quote_at(t: Tape, ts: int) -> int:
    return int(np.searchsorted(t.q_ts, ts, side="right")) - 1


def _vol_ticks(t: Tape, ts: int, minutes: int = 14) -> float:
    """Mean 1-minute trade range over the last complete minutes before ts."""
    a, b = np.searchsorted(t.t_ts, [ts - minutes * 60_000 * MS, ts])
    if a == b:
        return 0.0
    m = t.t_ts[a:b] // (60_000 * MS)
    i = np.flatnonzero(np.r_[True, np.diff(m) != 0])
    return float((np.maximum.reduceat(t.t_px[a:b], i) - np.minimum.reduceat(t.t_px[a:b], i)).mean())


def _first(cond: np.ndarray, ts: np.ndarray) -> int | None:
    k = np.flatnonzero(cond)
    return int(ts[k[0]]) if len(k) else None


def _rest(t: Tape, s: int, p: int, stop: int, at: int, flat: int, x: dict) -> tuple[int, int] | None:
    """Experiment entry = "candle_poc": (fill time, quote index) of a limit order that starts working at `at`.

    Filled only when the executable quote trades one tick through it. Cancelled when the stop level trades first."""
    near, far = (t.q_ask, t.q_bid) if s > 0 else (t.q_bid, t.q_ask)
    i, j = _quote_at(t, at), int(np.searchsorted(t.q_ts, min(at + x["entry_wait_minutes"] * MIN, flat), side="left"))
    k = np.flatnonzero(s * near[i:j] <= s * p - x["target_through_ticks"])
    dead = np.flatnonzero(s * far[i:j] <= s * stop)
    if not len(k) or (len(dead) and dead[0] < k[0]):
        return None
    n = i + int(k[0])
    return max(at, int(t.q_ts[n])), n


def _trail(t: Tape, s: int, at: int, limit: int, stop: int, offset: int, lag: int) -> list[tuple[int, int]]:
    """Experiment trail = "delta": [(time, stop)] after each full minute whose delta favours the trade. Only tightens.
    The new stop reaches the market `lag` ns after that minute."""
    out, m = [], (at // MIN + 1) * MIN
    while m + MIN <= limit:
        a, b = np.searchsorted(t.t_ts, [m, m + MIN])
        m += MIN
        if b > a and s * int((t.t_sz[a:b] * t.t_side[a:b]).sum()) > 0:
            new = s * int((s * t.t_px[a:b]).min()) - s * offset
            if s * (new - stop) > 0:
                stop = new
                out.append((m + lag - 1, stop))
    return out


def _target(lv: Levels, setup: str, s: int, entry: int, risk: int, e: dict) -> int | None:
    mode = e["target_mode"]
    if mode == "node":
        ahead = [p for p in lv.hvn if s * (p - entry) >= e["node_min_r"] * risk]
        return min(ahead, key=lambda p: s * p) if ahead else None
    if setup == "C" or mode == "r":
        return entry + s * round(e["continuation_r"] * risk)
    if mode == "opposite_edge":
        return lv.val if s < 0 else lv.vah
    if mode == "baseline":
        return lv.poc
    raise ValueError(mode)


def plan(o: Opportunity, lv: Levels, bid: int, ask: int, age: int, cfg: dict, vol=lambda: 0.0) -> tuple | str:
    """Everything that is fixed when the order is sent: (planned entry, stop, target, planned risk), or why it is not sent.

    It sees only the quote in force at the decision and that quote's age in ns. The backtest and the autopilot share it."""
    x, e, s = cfg["execution"], cfg["exits"], o.side
    if age > x["max_quote_age_ms"] * MS:
        return "stale quote"
    if not 0 < ask - bid <= x["max_spread_ticks"]:
        return "spread"
    near, far = (ask, bid) if s > 0 else (bid, ask)
    entry = near + s * x["entry_slippage_ticks"]
    if x["entry"] == "candle_poc":
        entry = o.candle_poc
        if entry is None or s * (near - entry) < 1:
            return "candle POC is not a retrace"
    if e["stop_mode"] == "structural":
        stop = o.extreme - s * e["stop_offset_ticks"]
    elif e["stop_mode"] == "fixed":
        stop = entry - s * e["stop_fixed_ticks"]
    elif e["stop_mode"] == "volatility":
        stop = entry - s * max(1, round(e["stop_vol_mult"] * vol()))
    else:
        raise ValueError(e["stop_mode"])
    risk = s * (entry - stop)
    if risk <= 0 or (x["entry"] == "market" and s * (far - stop) <= 0):
        return "already through stop"
    target = _target(lv, o.setup, s, entry, risk, e)
    if target is None:
        return "no node ahead"
    return "target already passed" if s * (target - entry) < 1 else (entry, stop, target, risk)


def simulate(t: Tape, lv: Levels, o: Opportunity, variation: str, cfg: dict, ins: Instrument) -> Trade | str:
    """Trade one signal; returns the Trade, or the reason no trade happened.

    An order is sent at the decision and fills `latency` later at the quote in force then, however bad that has become:
    nothing that happens in between can call it back."""
    x, e, s = cfg["execution"], cfg["exits"], o.side
    if x["stop_trigger"] not in ("trade_or_quote", "trade") or x["entry"] not in ("market", "candle_poc"):
        raise ValueError((x["stop_trigger"], x["entry"]))
    if e["trail"] not in ("none", "delta"):
        raise ValueError(e["trail"])
    lag = x["latency_ms"] * MS
    at, flat = o.decision_ts + lag, cal.ns(t.day, cfg["session"]["flatten"])
    if at >= flat:
        return "too late"
    i = _quote_at(t, o.decision_ts)
    if i < 0:
        return "stale quote"
    p = plan(o, lv, int(t.q_bid[i]), int(t.q_ask[i]), o.decision_ts - int(t.q_ts[i]), cfg, lambda: _vol_ticks(t, o.decision_ts))
    if isinstance(p, str):
        return p
    entry, stop, target, risk = p
    if e["partial_at_r"] > 0:
        early = min(entry + s * round(e["partial_at_r"] * risk), target, key=lambda v: s * v)
    if x["entry"] == "market":
        qa = _quote_at(t, at)
        entry = int(t.q_ask[qa] if s > 0 else t.q_bid[qa]) + s * x["entry_slippage_ticks"]
    elif got := _rest(t, s, entry, stop, at, flat, x):
        at, qa = got
    else:
        return "limit not filled"

    # Everything between the fill and the time limit. The quote in force at the fill comes first: it can already be the stop.
    exit_side = t.q_bid if s > 0 else t.q_ask
    limit = min(at + e["time_exit_minutes"] * 60_000 * MS, flat)
    qb = int(np.searchsorted(t.q_ts, limit, side="left"))
    ta, tb = np.searchsorted(t.t_ts, [at + 1, limit], side="left")
    qts, tts = np.r_[at, t.q_ts[qa + 1:qb]], t.t_ts[ta:tb]
    ex = s * exit_side[qa:qb]                                   # exit-side quote, higher is better
    tp = s * t.t_px[ta:tb]

    # The stop as a schedule: levels[k] holds after steps[k - 1] and up to steps[k].
    moves = _trail(t, s, at, limit, stop, e["stop_offset_ticks"], lag) if e["trail"] == "delta" else []
    if e["breakeven_at_r"] > 0 and (moved := _first(ex - s * entry >= e["breakeven_at_r"] * risk, qts)) is not None:
        moves = [(moved + lag, entry)]
    steps, lvls = np.array([m[0] for m in moves], np.int64), np.array([stop, *(m[1] for m in moves)], np.int64)
    arrive = steps[steps + 1 < limit] + 1                       # a moved stop meets the quote in force the moment it arrives
    k = np.searchsorted(qts, arrive, side="right")
    qts, ex = np.insert(qts, k, arrive), np.insert(ex, k, ex[k - 1])

    def level(ts):
        return lvls[np.searchsorted(steps, ts, side="left")]
    hits = [_first(tp <= s * level(tts), tts)]                  # a trade print, or
    if x["stop_trigger"] == "trade_or_quote":
        hits.append(_first(ex <= s * level(qts), qts))          # the executable quote, whichever is first
    stop_ts = min((h for h in hits if h is not None), default=None)

    def leave(target) -> tuple[int, int, str]:
        tgt_ts = _first(ex >= s * target + x["target_through_ticks"], qts)
        if stop_ts is not None and (tgt_ts is None or stop_ts <= tgt_ts):   # tie: the stop wins
            lvl = int(level(stop_ts))
            a, b = np.searchsorted(tts, [stop_ts, stop_ts + 1])
            # A gap fills at the quote, or at the print that set the stop off when its quote has not arrived yet.
            px = min(s * int(exit_side[_quote_at(t, stop_ts)]), s * lvl, *tp[a:b].tolist()) - x["stop_slippage_ticks"]
            return stop_ts, s * px, "stop" if lvl == stop else "breakeven" if e["breakeven_at_r"] > 0 else "trail"
        if tgt_ts is not None:
            return tgt_ts, target, "target"
        return (limit + lag, int(exit_side[_quote_at(t, limit + lag)]) - s * x["exit_slippage_ticks"],
                "time" if limit < flat else "session end")

    out_ts, out_px, why = leave(target)
    gross = s * (out_px - entry)
    if e["partial_at_r"] > 0:
        _, px1, why1 = leave(early)
        gross, why = (gross + s * (px1 - entry)) / 2, f"{why1}+{why}"
    path = ex[: int(np.searchsorted(qts, out_ts, side="right"))]
    worst, best = min(gross, 0, int(path.min()) - s * entry), max(gross, 0, int(path.max()) - s * entry)
    net = gross * ins.tick_value - ins.fee_rt
    return Trade(t.symbol, str(t.day), o.setup, variation, o.level, s, o.decision_ts, at, entry, stop, target,
                 int(out_ts), out_px, why, risk, gross, net, net / (risk * ins.tick_value), worst, best, t.synthetic)


def run_day(t: Tape, lv: Levels, cfg: dict, ins: Instrument, opps: list[Opportunity] | None = None) -> dict:
    """All 21 combinations (plus research candidates) on one day, each as its own account with the baseline day limits.

    A market without its own contract numbers does not run the three confirmations that need them."""
    opps = run_tape(t, lv, cfg) if opps is None else opps
    lim, trades, skips = cfg["limits"], [], {}
    for setup in "ABC":
        mine = [o for o in opps if o.setup == setup]
        names = [*VARIATIONS, *(x for x in {k: 0 for o in mine for k in o.extra})]
        for v in (v for v in names if mine and (ins.calibrated or v not in NQ_SIZES)):
            busy, n, losses = 0, 0, 0
            for o in mine:
                if not (o.signals.get(v) or o.extra.get(v)):
                    continue
                why = ("ambiguous" if o.ambiguous else "position open" if o.decision_ts < busy else
                       "daily entries" if n >= lim["max_entries_per_day"] else
                       "daily losses" if losses >= lim["max_losses_per_day"] else "")
                r = why or simulate(t, o.lv or lv, o, v, cfg, ins)
                if r == "limit not filled":                     # a resting order counts as an active entry
                    busy = o.decision_ts + cfg["execution"]["entry_wait_minutes"] * MIN
                if isinstance(r, str):
                    skips[(setup, v, r)] = skips.get((setup, v, r), 0) + 1
                    continue
                trades.append(r)
                busy, n, losses = r.exit_ts, n + 1, losses + (r.net < 0)
    return {"day": str(t.day), "opportunities": opps, "trades": trades, "skips": skips}


def run_pair(prev: Tape | list[Tape], cur: Tape, cfg: dict, ins: Instrument, exam: bool = False) -> dict:
    """One day traded from the preceding session's frozen levels, or {"day", "excluded": reason}.

    `prev` is one tape, or for the composite experiment the last N tapes in order."""
    check_lock(cur.day, exam or cur.synthetic, cur.symbol)
    prev = prev if isinstance(prev, list) else [prev]
    ok, why = cal.baseline_eligible(cur.day)
    kind = cfg["profile"]["source"]
    want = [cur.day if kind == "overnight" else cal.step(cur.day, -1)]
    while len(want) < len(prev):
        want.insert(0, cal.step(want[0], -1))
    if ok and (cur.kind != "rth" or [(p.day, p.kind) for p in prev] != [(d, kind) for d in want]):
        ok, why = False, "previous tape is not the preceding session"
    if ok and {p.symbol for p in prev} != {cur.symbol}:
        ok, why = False, "different contracts"
    if ok and {p.synthetic for p in prev} != {cur.synthetic}:
        ok, why = False, "made-up and real data mixed"
    if ok:
        bad = [f"previous: {e}" for p in prev if not (a := validate(p))["ok_profile"] for e in a["errors"]]
        bad += [] if (b := validate(cur))["ok_signals"] else b["errors"]
        ok, why = not bad, "; ".join(bad)
    if not ok:
        return {"day": str(cur.day), "excluded": why}
    lv = composite(prev, cfg["profile"]["value_area_pct"])
    first, last = int(cur.t_px[0]), prev[-1]
    return {**run_day(cur, lv, cfg, ins), "synthetic": cur.synthetic,
            "prior_range": int(last.t_px.max() - last.t_px.min()), "value": (lv.val, lv.vah),
            "prior": (last.symbol, int(last.t_px[0]), int(last.t_px[-1]), int(last.t_sz.sum())),
            "tags": {"open": "above value" if first > lv.vah else "below value" if first < lv.val else "inside value",
                     "prior_shape": shape(*by_price(last.t_px, last.t_sz))}}


def _collect(results, cfg: dict, ins: Instrument) -> dict:
    """Adds the context that needs earlier days. Every tag is known before that day's open."""
    days, excluded, news, moves = [], [], events(), []
    for r in results:
        if "excluded" in r:
            excluded.append((r["day"], r["excluded"]))
            continue
        # Yesterday's range against the median of the 20 before it.
        past = [d["prior_range"] for d in days[-20:]]
        r["tags"]["volatility"] = "unknown" if len(past) < 10 else "high" if r["prior_range"] > np.median(past) else "low"
        # Did value move? Both edges of the last value area against the one before it.
        y = days[-1] if days and days[-1]["day"] == str(cal.step(date.fromisoformat(r["day"]), -1)) else None
        up = [np.sign(a - b) for a, b in zip(r["value"], y["value"])] if y else None
        r["tags"]["value_migration"] = "unknown" if not y else {2: "up", -2: "down"}.get(int(sum(up)), "balance")
        # Bull or bear: the sum of up to 50 session moves. Across a contract change only the move inside the session counts.
        sym, first, last, size = r["prior"]
        moves.append(last - (days[-1]["prior"][2] if days and days[-1]["prior"][0] == sym else first))
        r["tags"]["market"] = "unknown" if len(moves) < 20 else "bull" if sum(moves[-50:]) > 0 else "bear"
        # Yesterday's contracts against the median of the 20 sessions before it.
        past = [d["prior"][3] for d in days[-20:]]
        r["tags"]["liquidity"] = "unknown" if len(past) < 10 else "abnormal" if not .67 <= size / np.median(past) <= 1.5 else "normal"
        r["tags"]["news"] = news.get(r["day"], "none" if EVENT_YEARS[0] <= r["day"][:4] <= EVENT_YEARS[1] else "unknown")
        days.append(r)
    return {"days": days, "excluded": excluded, "config": cfg["meta"], "instrument": ins.symbol}


def run(pairs, cfg: dict, ins: Instrument) -> dict:
    """pairs: iterable of (previous session Tape, session Tape). Same dated contract is mandatory."""
    return _collect((run_pair(p, c, cfg, ins) for p, c in pairs), cfg, ins)


def _file_pair(job) -> dict:
    prev, cur, *rest = job
    return run_pair([Tape.read(p) for p in prev], Tape.read(cur), *rest)


def run_files(paths, cfg: dict, ins: Instrument, exam: bool = False, workers: int = 1, only: set | None = None) -> dict:
    """Backtest saved tapes, optionally only the days in `only`. Each worker holds just the sessions of one day."""
    seen = sorted((*Tape.peek(p), str(p)) for p in paths)
    if odd := sorted({f[1] for f in seen} - {f[1] for f in seen if f[1][:-2] in instruments()}):
        raise DataError(f"unknown contract names: {odd}")
    seen = [f for f in seen if f[1][:-2] == ins.symbol]
    if len([f for f in seen if f[2] == "rth"]) < 2:
        raise DataError(f"needs at least two {ins.symbol} sessions")
    if len({(f[0], f[2]) for f in seen}) != len(seen):
        raise DataError("two tapes for the same market and session")
    for d, sym, *_ in seen:
        check_lock(d, exam, sym)
    found, night = [f for f in seen if f[2] == "rth"], {f[0]: f[3] for f in seen if f[2] == "overnight"}
    n, over = cfg["profile"]["sessions"], cfg["profile"]["source"] == "overnight"
    early, jobs = [], []
    for k in range(1, len(found)):
        d, _, _, path = found[k]
        if only is not None and str(d) not in only:
            continue
        # Days without the needed history stay listed as excluded, so every configuration splits the same calendar.
        if over and d not in night:
            early.append({"day": str(d), "excluded": "no overnight tape"})
        elif k < n:
            early.append({"day": str(d), "excluded": f"fewer than {n} earlier sessions"})
        else:
            jobs.append(([night[d]] if over else [f[3] for f in found[k - n:k]], path, cfg, ins, exam))
    if workers == 1:
        return _collect(chain(early, map(_file_pair, jobs)), cfg, ins)
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
        return _collect(chain(early, pool.map(_file_pair, jobs)), cfg, ins)
