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
            w = g.loc[g.px.between(L - 1, L + 1).idxmax():].reset_index(drop=True)
            close, body = w.px.iloc[-1], (g.px.iloc[0], g.px.iloc[-1])
            beyond_all = (g.px > L).any() if name == "VAH" else (g.px < L).any()
            beyond = (w.px > L).any() if name == "VAH" else (w.px < L).any()
            setup = "C" if outside else "B" if beyond else "" if beyond_all else "A"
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
