"""A second implementation of the baseline rules, written from the specification text with pandas and no mirroring.
It shares no code with amtflow.signals. Slow on purpose; used only to cross-check the engine."""
import pandas as pd

S = 1_000_000_000


def value_area(trades, pct=0.7):
    v = trades.groupby("px").sz.sum()
    v = v.reindex(range(v.index.min(), v.index.max() + 1), fill_value=0)
    poc = v[v == v.max()].index.min()
    hi = lo = poc
    while v.loc[lo:hi].sum() < pct * v.sum() - 1e-9:
        above, below = v.get(hi + 1), v.get(lo - 1)
        if above is None or (below is not None and below >= above):
            lo -= 1
        else:
            hi += 1
    return poc, hi, lo


def signals(trades, vah, val, open_ns, minutes=390):
    df = trades.assign(m=(trades.ts - open_ns) // (60 * S))
    bars = {m: g.reset_index(drop=True) for m, g in df.groupby("m")}
    out = []
    for name, L in (("VAH", vah), ("VAL", val)):
        last_attempt = None
        for m in range(2, minutes):
            g = bars.get(m)
            if g is None or not g.px.between(L - 1, L + 1).any():
                continue
            if last_attempt is not None:
                run = best = 0
                for k in range(last_attempt + 1, m):
                    b = bars.get(k)
                    run = run + 1 if b is None or not b.px.between(L - 1, L + 1).any() else 0
                    best = max(best, run)
                if best < 2:
                    continue
            if m - 1 not in bars or m - 2 not in bars:
                continue
            c1, c2 = bars[m - 1].px.iloc[-1], bars[m - 2].px.iloc[-1]
            if abs(c1 - L) < 2:
                continue
            inside = val < c1 < vah and val < c2 < vah
            outside = (c1 > L and c2 > L) if name == "VAH" else (c1 < L and c2 < L)
            if not inside and not outside:
                continue
            last_attempt = m
            short = (name == "VAH") == inside
            first = g.px.between(L - 1, L + 1).idxmax()
            before, w = g.px.iloc[:first], g.loc[first:].reset_index(drop=True)
            close, body = w.px.iloc[-1], (g.px.iloc[0], g.px.iloc[-1])
            beyond = (w.px > L).any() if name == "VAH" else (w.px < L).any()
            wrong_side = (before > L).any() if short else (before < L).any()    # it jumped over the zone first
            setup = "" if wrong_side else "C" if outside else "B" if beyond else "A"
            ext = w.px.max() if short else w.px.min()
            ok = (close <= L - 1 and ext - close >= 3) if short else (close >= L + 1 and close - ext >= 3)
            r = dict(level=name, minute=m, setup=setup, side=-1 if short else 1, extreme=ext)
            f = dict.fromkeys(("price", "reward", "absorption", "trapped", "exhaustion", "absorption_trapped", "large_trade"), False)
            if ok and setup:
                f["price"] = True
                if not (w.side == 0).any():
                    k0 = (w.px == ext).idxmax()
                    after = w.loc[k0 + 1:]
                    good = after[(after.side == -1) & (after.px <= ext - 3)] if short else after[(after.side == 1) & (after.px >= ext + 3)]
                    f["reward"] = len(good) > 0
                    near = (w.px >= ext - 2) if short else (w.px <= ext + 2)
                    inc = w.side == (1 if short else -1)
                    win = w[near & inc & (w.index >= k0) & (w.ts <= w.ts[k0] + 2 * S)]
                    cum = win.sz.cumsum()
                    if (cum >= 10).any():
                        f["absorption"] = bool((good.index > (cum >= 10).idxmax()).any())
                    big = w[near & inc & (w.index >= k0) & (w.sz >= 40)]
                    f["large_trade"] = len(big) > 0 and bool((good.index > big.index[0]).any())
                    if f["reward"]:
                        rows = [ext - i if short else ext + i for i in range(3)]
                        d = [(w[w.px == p].sz * w[w.px == p].side).sum() for p in rows]
                        out_body = [p > max(body) if short else p < min(body) for p in rows]
                        f["trapped"] = any(o and (x > 0 if short else x < 0) for o, x in zip(out_body, d))
                        v = [w[(w.px == p) & inc].sz.sum() for p in rows]        # v[0] at the extreme
                        f["exhaustion"] = bool(v[2] > v[1] > v[0] > 0)
                        f["absorption_trapped"] = f["absorption"] and f["trapped"]
            out.append({**r, **f})
    return sorted(out, key=lambda x: (x["minute"], x["level"]))


def frame(t):
    return pd.DataFrame(dict(ts=t.t_ts, px=t.t_px, sz=t.t_sz, side=t.t_side.astype(int)))


def fill(tape, lv, o, cfg, end_flat_ns):
    """A second fill simulator: walks every quote and trade in time order, one long/short case at a time.

    Returns a refusal, or (entry time, entry, first stop, target, exit time, exit, reason, gross ticks, planned risk)."""
    x, e = cfg["execution"], cfg["exits"]
    long, wait = o.side == 1, x["latency_ms"] * 1_000_000
    arrive = o.decision_ts + wait
    if arrive >= end_flat_ns:
        return "too late"
    quotes = list(zip(tape.q_ts.tolist(), tape.q_bid.tolist(), tape.q_ask.tolist()))
    trades = list(zip(tape.t_ts.tolist(), tape.t_px.tolist(), tape.t_sz.tolist(), tape.t_side.tolist()))

    # 1. What the trader knows when sending the order.
    known = [q for q in quotes if q[0] <= o.decision_ts]
    if not known or o.decision_ts - known[-1][0] > x["max_quote_age_ms"] * 1_000_000:
        return "stale quote"
    _, bid, ask = known[-1]
    if not 0 < ask - bid <= x["max_spread_ticks"]:
        return "spread"
    behind = o.extreme - 1 if long else o.extreme + 1
    resting = x["entry"] == "candle_poc"
    hoped = o.candle_poc if resting else ask + 1 if long else bid - 1
    if resting and ((long and ask <= hoped) or (not long and bid >= hoped)):
        return "candle POC is not a retrace"
    room = e["stop_fixed_ticks"]
    if e["stop_mode"] == "volatility":
        spans = [max(p) - min(p) for k in range(14) if (p := [t[1] for t in trades if 60 * S * k < o.decision_ts - t[0] <= 60 * S * (k + 1)])]
        room = max(1, round(e["stop_vol_mult"] * sum(spans) / len(spans))) if spans else 1
    stop = behind if e["stop_mode"] == "structural" else hoped - room if long else hoped + room
    if (long and hoped <= stop) or (not long and hoped >= stop):
        return "already through stop"
    if not resting and ((long and bid <= stop) or (not long and ask >= stop)):
        return "already through stop"
    risk = abs(hoped - stop)
    if e["target_mode"] == "node":
        nodes = [p for p in lv.hvn if (p - hoped if long else hoped - p) >= risk * e["node_min_r"]]
        if not nodes:
            return "no node ahead"
        target = min(nodes) if long else max(nodes)
    elif o.setup == "C":
        target = hoped + 2 * risk if long else hoped - 2 * risk
    elif e["target_mode"] == "opposite_edge":
        target = lv.vah if long else lv.val
    else:
        target = lv.poc
    if (long and target <= hoped) or (not long and target >= hoped):
        return "target already passed"
    goals = [target]
    if e["partial_at_r"]:
        half = hoped + risk if long else hoped - risk               # 1R
        goals = [min(half, target) if long else max(half, target), target]

    # 2. The order reaches the market one latency later.
    n = max(k for k, q in enumerate(quotes) if q[0] <= arrive)
    if resting:
        until = min(arrive + x["entry_wait_minutes"] * 60 * S, end_flat_ns)
        while n < len(quotes) and quotes[n][0] < until:
            _, b, a = quotes[n]
            if (long and a <= hoped - 1) or (not long and b >= hoped + 1):
                break
            if (long and b <= stop) or (not long and a >= stop):
                return "limit not filled"
            n += 1
        else:
            return "limit not filled"
        entry, arrive = hoped, max(arrive, quotes[n][0])
    else:
        entry = quotes[n][2] + 1 if long else quotes[n][1] - 1
    out_at = min(arrive + e["time_exit_minutes"] * 60 * S, end_flat_ns)

    # 3. Walk forward, starting with the quote that was in force at the fill.
    stream = {arrive: ([quotes[n][1:]], [])}
    for ts, b, a in quotes[n + 1:]:
        stream.setdefault(ts, ([], []))[0].append((b, a))
    for t in trades:
        if t[0] > arrive:
            stream.setdefault(t[0], ([], []))[1].append(t[1])
    first_stop, done, kind, orders = stop, {}, "stop", []           # orders: stop changes on their way to the market
    minute = arrive - arrive % (60 * S) + 60 * S                    # first whole minute after the entry
    for ts in sorted(stream):
        while e["trail"] == "delta" and minute + 60 * S <= min(ts, out_at):
            bar = [t for t in trades if minute <= t[0] < minute + 60 * S]
            minute += 60 * S
            d = sum(z * sd for _, _, z, sd in bar)
            if bar and (d > 0 if long else d < 0):
                orders.append((minute + wait, min(t[1] for t in bar) - 1 if long else max(t[1] for t in bar) + 1, "trail"))
        qs, prints = stream[ts]
        while orders and orders[0][0] <= ts:
            when, new, why = orders.pop(0)
            if why == "breakeven" or (long and new > stop) or (not long and new < stop):
                stop, kind = new, why
            hit = x["stop_trigger"] == "trade_or_quote" and (bid <= stop if long else ask >= stop)
            if hit and when < out_at and (when < ts or not qs):     # the quote already standing there sets it off on arrival
                for g in goals:
                    done.setdefault(g, (when, min(bid, stop) - 1 if long else max(ask, stop) + 1, kind))
        if len(done) == len(set(goals)) or ts >= out_at:        # what happens at the limit itself belongs to the time exit
            break
        stopped = any(p <= stop if long else p >= stop for p in prints)
        reached, even = set(), False
        for b, a in qs:
            stopped |= x["stop_trigger"] == "trade_or_quote" and (b <= stop if long else a >= stop)
            reached |= {g for g in goals if (b >= g + 1 if long else a <= g - 1)}
            even |= bool(e["breakeven_at_r"]) and (b - entry if long else entry - a) >= risk * e["breakeven_at_r"]
        for q in qs:
            bid, ask = q
        if stopped:
            for g in goals:
                done.setdefault(g, (ts, min(bid, stop, *prints) - 1 if long else max(ask, stop, *prints) + 1, kind))
        for g in reached:
            done.setdefault(g, (ts, g, "target"))
        if len(done) == len(set(goals)):
            break
        if even and not orders and kind == "stop":
            orders.append((ts + wait + 1, entry, "breakeven"))
    late = [q for q in quotes if q[0] <= out_at + wait][-1]
    for g in goals:
        done.setdefault(g, (out_at + wait, late[1] - 1 if long else late[2] + 1,
                            "time" if out_at < end_flat_ns else "session end"))
    gain = [(done[g][1] - entry if long else entry - done[g][1]) for g in goals]
    return (arrive, entry, first_stop, target, done[target][0], done[target][1], "+".join(done[g][2] for g in goals),
            sum(gain) / len(gain), risk)
