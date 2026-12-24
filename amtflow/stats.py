"""Metrics and pre-registered statistical checks. The day, not the trade, is the resampling unit."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np


def split_days(days: list[str], ev: dict) -> dict[str, list[str]]:
    d, s = sorted(set(days)), ev["split"]
    a = int(len(d) * s["development"])
    b = a + int(len(d) * s["validation"])
    return {"development": d[:a], "validation": d[a:b], "final": d[b:]}


def walk_forward(days: list[str], train: int, test: int) -> list[tuple[list[str], list[str]]]:
    d = sorted(set(days))
    return [(d[i:i + train], d[i + train:i + train + test]) for i in range(0, len(d) - train - test + 1, test)]


def walk_forward_select(trades, days: list[str], wf: dict) -> dict:
    """Choose the best setup/variation on each training window and trade it on the next, unseen window."""
    folds, taken = [], []
    for train, test in walk_forward(days, wf["train_days"], wf["test_days"]):
        a, b, seen = set(train), set(test), defaultdict(list)
        for t in trades:
            if t.day in a:
                seen[(t.setup, t.variation)].append(t.r)
        ok = {k: float(np.mean(v)) for k, v in seen.items() if len(v) >= wf["min_train_trades"]}
        pick = max(sorted(ok), key=ok.get) if ok else None
        out = [t for t in trades if t.day in b and (t.setup, t.variation) == pick]
        taken += out
        folds.append({"test": f"{test[0]} to {test[-1]}", "pick": "/".join(pick) if pick else None,
                      "train_r": ok.get(pick), "test_trades": len(out),
                      "test_r": float(np.mean([t.r for t in out])) if out else None})
    return {"folds": folds, "trades": len(taken), "test_r": cluster_mean(taken, 20_000) if taken else None}


def daily(trades, days: list[str], key="r") -> np.ndarray:
    by = defaultdict(float)
    for t in trades:
        by[t.day] += getattr(t, key)
    return np.array([by.get(d, 0.0) for d in days])


def drawdown(x: np.ndarray) -> float:
    eq = np.concatenate([[0.0], np.cumsum(x)])
    return float((np.maximum.accumulate(eq) - eq).max())


def longest_losing(x) -> int:
    best = cur = 0
    for v in x:
        cur = cur + 1 if v < 0 else 0
        best = max(best, cur)
    return best


def cluster_mean(trades, paths: int, seed: int = 7) -> dict:
    """Mean R per trade with a day-clustered bootstrap: 95% interval and one-sided p for mean <= 0."""
    by = defaultdict(list)
    for t in trades:
        by[t.day].append(t.r)
    s = np.array([sum(v) for v in by.values()])
    n = np.array([len(v) for v in by.values()])
    if len(s) < 2:
        return {"mean": float(s.sum() / n.sum()) if len(s) else None, "lo": None, "hi": None, "p": None}
    mu = s.sum() / n.sum()
    idx = np.random.default_rng(seed).integers(0, len(s), (paths, len(s)))
    m = s[idx].sum(1) / n[idx].sum(1)
    return {"mean": float(mu), "lo": float(np.quantile(m, .025)), "hi": float(np.quantile(m, .975)),
            "p": float((1 + (m - mu >= mu).sum()) / (paths + 1))}


def holm(ps: dict, alpha: float) -> dict:
    out, ok = {}, True
    for i, (k, p) in enumerate(sorted(ps.items(), key=lambda kv: kv[1])):
        ok = ok and p <= alpha / (len(ps) - i)
        out[k] = ok
    return out


def summary(trades, days: list[str], opportunities: int, ins, ev: dict, extra_ticks: int = 0) -> dict:
    """The section-12 report for one variation."""
    n = len(trades)
    base = {"opportunities": opportunities, "trades": n, "days": len(days), "trade_days": len({t.day for t in trades})}
    if not n:
        return base
    cost = extra_ticks * ins.tick_value
    net = np.array([t.net - cost for t in trades])
    win, loss = net[net > 0], net[net < 0]
    d = daily(trades, days, "net")
    sd, neg = d.std(ddof=1) if len(d) > 1 else 0.0, d[d < 0]
    dsd = math.sqrt((neg ** 2).sum() / len(d)) if len(neg) else 0.0
    months = defaultdict(float)
    for t in trades:
        months[t.day[:7]] += t.net
    best3 = float(np.sort(d)[::-1][:3].sum())
    return {**base, "win_rate": len(win) / n, "net": float(net.sum()),
            "profit_factor": float(win.sum() / -loss.sum()) if len(loss) else None,
            "per_trade": float(net.mean()), "per_opportunity": float(net.sum() / max(opportunities, 1)),
            "avg_win": float(win.mean()) if len(win) else None, "avg_loss": float(loss.mean()) if len(loss) else None,
            "payoff": float(win.mean() / -loss.mean()) if len(win) and len(loss) else None,
            "avg_risk_ticks": float(np.mean([t.risk_ticks for t in trades])), "max_drawdown": drawdown(d),
            "max_consecutive_losses": longest_losing(net), "mae_ticks": float(np.mean([t.mae_ticks for t in trades])),
            "mfe_ticks": float(np.mean([t.mfe_ticks for t in trades])),
            "sharpe": float(d.mean() / sd * math.sqrt(252)) if sd and len(d) >= 60 else None,
            "sortino": float(d.mean() / dsd * math.sqrt(252)) if dsd and len(d) >= 60 else None,
            "months_positive": f"{sum(v > 0 for v in months.values())}/{len(months)}",
            "best3_share": best3 / net.sum() if net.sum() > 0 else None,
            "expectancy_r": cluster_mean(trades, ev["criteria"]["bootstrap_paths"]),
            "net_cost_stress": float(net.sum() - n * ev["criteria"]["cost_stress_ticks"] * ins.tick_value)}


def group(trades, fn) -> dict:
    g = defaultdict(list)
    for t in trades:
        g[fn(t)].append(t.r)
    return {k: {"trades": len(v), "mean_r": round(float(np.mean(v)), 3)} for k, v in sorted(g.items())}


def verdict(final: dict, development_trades: int, holm_ok: bool, ev: dict) -> str:
    """PASS / FAIL / INCONCLUSIVE for the final split only, using criteria fixed before any run."""
    m, c = ev["minimum"], ev["criteria"]
    if (final["trades"] < m["trades_final"] or final["trade_days"] < m["days_final"]
            or development_trades < m["trades_development"]):
        return "INCONCLUSIVE (sample too small)"
    e = final["expectancy_r"]
    if (holm_ok and e["lo"] > 0 and e["mean"] >= c["min_expectancy_r"] and final["net_cost_stress"] > 0
            and final["best3_share"] is not None and final["best3_share"] <= c["max_best3_share"]):
        return "PASS"
    return "FAIL" if e["hi"] < c["min_expectancy_r"] or e["mean"] <= 0 else "INCONCLUSIVE"


def incremental(price_trades, keep: set, ev: dict, seed: int = 7) -> dict:
    """Does a filter help? Mean R of Price trades it keeps minus those it rejects, resampled by day."""
    by = defaultdict(lambda: [0.0, 0, 0.0, 0])
    for t in price_trades:
        b = by[t.day]
        j = 0 if t.decision_ts in keep else 2
        b[j] += t.r
        b[j + 1] += 1
    a = np.array(list(by.values()), float).reshape(-1, 4)
    nk, nr = int(a[:, 1].sum()), int(a[:, 3].sum())
    lost = [t.r for t in price_trades if t.decision_ts not in keep]
    out = {"kept": nk, "rejected": nr, "rejected_winners": sum(r > 0 for r in lost), "rejected_losers": sum(r < 0 for r in lost)}
    if not nk or not nr:
        return {**out, "difference": None, "note": "identical or empty selection: no evidence"}
    z = a[np.random.default_rng(seed).integers(0, len(a), (ev["criteria"]["bootstrap_paths"], len(a)))].sum(1)
    z = z[(z[:, 1] > 0) & (z[:, 3] > 0)]
    diff = z[:, 0] / z[:, 1] - z[:, 2] / z[:, 3]
    lo, hi = float(np.quantile(diff, .025)), float(np.quantile(diff, .975))
    need = ev["incremental"]["min_rejected"]
    return {**out, "kept_mean_r": float(a[:, 0].sum() / nk), "rejected_mean_r": float(a[:, 2].sum() / nr),
            "difference": float(a[:, 0].sum() / nk - a[:, 2].sum() / nr), "lo": lo, "hi": hi,
            "note": (f"inconclusive: only {nr} rejected, {need} needed" if nr < need else "the filter removes losing trades"
                     if lo > 0 else "the filter removes winning trades" if hi < 0 else "no meaningful difference shown")}


def trades_needed(edge_r: float, sd_r: float, t: float = 2.0) -> int:
    return math.ceil((t * sd_r / edge_r) ** 2)
