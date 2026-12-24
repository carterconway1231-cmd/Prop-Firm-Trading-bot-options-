"""Price-only proxy study on 1-minute bars. Protocol: docs/amtflow/prereg-2026-12-24-bar-proxy.md."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from . import calendar as cal
from .config import instrument
from .stats import holm

NQ = instrument("NQ")


def load_days(folder: str, years=range(2015, 2025)) -> dict:
    """{date: int array (390, 4) of open, high, low, close in ticks}, complete regular sessions only."""
    import pandas as pd
    if max(years) >= 2025:
        raise ValueError("2025-26 is locked")
    d = pd.concat(pd.read_parquet(Path(folder) / f"{y}.parquet") for y in years).drop_duplicates("timestamp")
    if d.timestamp.max().year >= 2025:                          # whatever the file is called
        raise ValueError("2025-26 is locked")
    ny = d.timestamp.dt.tz_localize("UTC").dt.tz_convert("America/New_York")
    m = (ny.dt.hour * 60 + ny.dt.minute - 570).to_numpy()
    keep = (m >= 0) & (m < 390)
    px = np.rint(d[["open", "high", "low", "close"]].to_numpy()[keep] / NQ.tick).astype(np.int64)
    out = {}
    day, m = ny.dt.date.to_numpy()[keep], m[keep]
    cut = np.flatnonzero(day[1:] != day[:-1]) + 1
    for a, b in zip(np.r_[0, cut], np.r_[cut, len(day)]):
        if b - a == 390 and (m[a:b] == np.arange(390)).all() and cal.is_session(day[a]) and not cal.is_early_close(day[a]):
            out[day[a]] = px[a:b]
    return out


def scan(b: np.ndarray, hi: np.ndarray, lo: np.ndarray) -> list[tuple[int, int, str, int, int]]:
    """Signals for many (hi, lo) level pairs at once: (pair index, bar, setup, side, extreme)."""
    o, h, l, c = (b[:, i][None] for i in range(4))
    out = []
    for lev, short_side in ((hi, True), (lo, False)):
        L = lev[:, None]
        touch = (h >= L - 1) & (l <= L + 1)
        c1, c2 = np.roll(c, 1, 1), np.roll(c, 2, 1)
        inside = (c1 < hi[:, None]) & (c1 > lo[:, None]) & (c2 < hi[:, None]) & (c2 > lo[:, None])
        s = 1 if short_side else -1                             # +1: the inside side is below the level
        outside = (s * (c1 - L) > 0) & (s * (c2 - L) > 0)
        cand = touch & (inside | outside) & (np.abs(c1 - L) >= 2)
        cand[:, :2] = False
        for k in np.flatnonzero(cand.any(1)):
            quiet, blocked = 0, False
            tk, ck = touch[k], cand[k]
            for i in np.flatnonzero(ck):
                if blocked:
                    seg = tk[last + 1:i]
                    if len(seg) < 2 or not (~seg[1:] & ~seg[:-1]).any():
                        continue
                last, blocked = i, True
                lv, rot = int(lev[k]), bool(inside[k, i])
                bo, bh, bl, bc = b[i]
                if rot and s * (bo - lv) > 0:
                    continue                                    # opened beyond: contact order unknown
                if not rot and s * (bo - lv) < 0:
                    continue
                short = short_side == rot
                ext = bh if short else bl
                d = -1 if short else 1
                if d * (bc - lv) >= 1 and d * (bc - ext) >= 3:
                    setup = "C" if not rot else "B" if s * (ext - lv) >= 1 else "A"
                    out.append((int(k), int(i), setup, d, int(ext)))
    return out


def trade(b: np.ndarray, i: int, d: int, ext: int) -> tuple[float, float, int] | None:
    """(net dollars, R, exit bar) for one signal decided at the close of bar i."""
    j = i + 1
    if j >= 385:
        return None
    entry = b[j, 0] + 2 * d
    stop = ext - d
    risk = d * (entry - stop)
    if risk <= 0 or d * (b[j, 0] - stop) <= 0:
        return None
    tgt, end = entry + 2 * risk * d, min(j + 30, 385)
    for k in range(j, end):
        bad = b[k, 2] if d > 0 else b[k, 1]
        good = b[k, 1] if d > 0 else b[k, 2]
        if d * (bad - stop) <= 0:
            px = (min if d > 0 else max)(stop, b[k, 0]) - 2 * d
            break
        if d * (good - tgt) >= 1:
            px = tgt
            break
    else:
        k, px = end, b[end, 0] - 2 * d
    net = d * (px - entry) * NQ.tick_value - NQ.fee_rt
    return float(net), float(net / (risk * NQ.tick_value)), k


def study(days: dict, placebos: int = 40, seed: int = 20261224) -> list[dict]:
    rows = []
    for d in sorted(days):
        p = cal.step(d, -1)
        if p not in days or cal.near_roll(d) or not cal.baseline_eligible(d)[0]:
            continue
        b, prev = days[d], days[p]
        H, Lo = int(prev[:, 1].max()), int(prev[:, 2].min())
        rng = np.random.default_rng([seed, d.toordinal()])
        off = np.rint(rng.uniform(.1, .5, placebos) * rng.choice([-1, 1], placebos) * (H - Lo)).astype(np.int64)
        off = np.r_[0, off]
        r = {"day": str(d), "real": {s: [0.0, 0] for s in "ABC"}, "placebo": {s: [0.0, 0] for s in "ABC"}, "trades": []}
        busy = n = losses = 0
        for k, i, s, side, ext in sorted(scan(b, H + off, Lo + off), key=lambda z: (z[0], z[1])):
            if i >= 389:
                continue
            cell = r["placebo" if k else "real"][s]
            cell[0] += float(side * (b[i + 1, 3] - b[i + 1, 0]))
            cell[1] += 1
            if k == 0 and s == "B" and i >= busy and n < 2 and losses < 2:
                t = trade(b, i, side, ext)
                if t:
                    r["trades"].append(t[:2])
                    busy, n, losses = t[2], n + 1, losses + (t[0] < 0)
        rows.append(r)
    return rows


def _boot(a: np.ndarray, f, paths=20000, seed=7) -> tuple:
    idx = np.random.default_rng(seed).integers(0, len(a), (paths, len(a)))
    x = np.concatenate([f(a[i].sum(1)) for i in np.array_split(idx, 40)])
    v = float(f(a.sum(0)[None])[0])
    x = x[np.isfinite(x)]
    return v, float(np.quantile(x, .025)), float(np.quantile(x, .975)), float((1 + (np.abs(x - v) >= abs(v)).sum()) / (len(x) + 1))


def report(rows: list[dict]) -> dict:
    n = len(rows)
    a, b = int(n * .6), int(n * .8)
    out = {"days": n}
    for name, part in (("development", rows[:a]), ("validation", rows[a:b]), ("final", rows[b:])):
        s = {"days": f"{part[0]['day']} to {part[-1]['day']} ({len(part)})"}
        for k in "BAC":
            x = np.array([[*r["real"][k], *r["placebo"][k]] for r in part], float)
            v, lo, hi, p = _boot(x, lambda z: z[:, 0] / z[:, 1] - z[:, 2] / z[:, 3])
            t = x.sum(0)
            s[k] = {"signals": int(t[1]), "real_ticks": t[0] / t[1], "placebo_signals": int(t[3]),
                    "placebo_ticks": t[2] / t[3], "difference": v, "lo": lo, "hi": hi, "p": p}
        t = np.array([[sum(q[1] for q in r["trades"]), len(r["trades"]), sum(q[0] for q in r["trades"])] for r in part], float)
        v, lo, hi, p = _boot(t, lambda z: z[:, 0] / z[:, 1])
        w = [q[0] for r in part for q in r["trades"]]
        s["trades"] = {"n": len(w), "win_rate": float(np.mean(np.array(w) > 0)), "net": float(sum(w)), "mean_r": v,
                       "lo": lo, "hi": hi,
                       "profit_factor": float(sum(x for x in w if x > 0) / -sum(x for x in w if x < 0))}
        out[name] = s
    f = out["final"]
    out["holm_final"] = holm({k: f[k]["p"] for k in "ABC"}, .05)
    same = all(out[p]["B"]["difference"] > 0 for p in ("development", "validation", "final"))
    val = bool(out["holm_final"]["B"] and f["B"]["lo"] > 0 and same)
    out["directional_value"] = val
    out["tradable"] = bool(val and f["trades"]["lo"] > 0)
    return out


if __name__ == "__main__":
    folder, dest = sys.argv[1:3]
    rows = study(load_days(folder))
    res = report(rows)
    if len(sys.argv) > 3:                       # final-split trades for python -m topstep_sim tradelog
        final = rows[int(len(rows) * .8):]
        Path(sys.argv[3]).write_text("date,pnl\n" + "".join(f"{r['day']},{t[0]:.2f}\n" for r in final for t in r["trades"]))
    Path(dest).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
