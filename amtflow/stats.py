"""Metrics and pre-registered statistical checks. The day, not the trade, is the resampling unit."""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import NormalDist

import numpy as np


MIN_DAYS = 10       # days with a trade below which a range would be fiction


def part(day: str, ev: dict) -> str:
    """Which part of the calendar a day belongs to. "final" is sealed. It never depends on what other data there is."""
    s = ev["split"]
    return ("development" if day <= str(s["development_until"]) else "validation" if day <= str(s["validation_until"]) else "final")


def split_days(days: list[str], ev: dict) -> dict[str, list[str]]:
    """Days before the first development day belong to no part. Their tapes may only serve as "yesterday"."""
    out = {"development": [], "validation": [], "final": []}
    for d in sorted(set(days)):
        if d >= str(ev["split"]["development_from"]):
            out[part(d, ev)].append(d)
    return out


def by_share(days: list[str], ev: dict, development: float = 0.6, validation: float = 0.2) -> dict:
    """The same criteria with the split dates moved to 60/20/20 of `days`. For made-up data only."""
    d = sorted(set(days))
    a, b = int(len(d) * development), int(len(d) * development) + int(len(d) * validation)
    return {**ev, "split": {"development_from": d[0], "development_until": d[a - 1], "validation_until": d[b - 1]}}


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


def _by_day(x: np.ndarray, paths: int, seed: int) -> dict:
    """Studentized bootstrap over days. x has one row per day: sum and count of a group, then perhaps of a second group.

    The value is the first group's mean, minus the second's if there is one. Studentized because the plain percentile
    version passes strategies with many small wins and rare big losses far too often (journal, section 3). A range never
    reaches beyond the best and worst day seen, and fewer than MIN_DAYS days give no range at all."""
    def value(t):
        return sum((-1) ** g * t[..., 2 * g] / t[..., 2 * g + 1] for g in range(x.shape[1] // 2))

    def error(t, xx):                                           # linearized: how much each day pulls the value
        c = np.stack([(-1) ** g * w for g in range(x.shape[1] // 2)
                      for w in (1 / t[..., 2 * g + 1], -t[..., 2 * g] / t[..., 2 * g + 1] ** 2)], -1)
        return np.sqrt(np.maximum(np.einsum("...p,...q,...pq->...", c, c, xx), 0) * k / (k - 1))
    k, w = len(x), x.shape[1]
    both = np.concatenate([x, np.einsum("ip,iq->ipq", x, x).reshape(k, -1)], 1)
    total = both.sum(0)
    v = float(value(total[:w]))
    if k < MIN_DAYS:
        return {"mean": v, "lo": None, "hi": None, "p": None, "se": None}
    se = float(error(total[:w], total[w:].reshape(w, w)))
    if se < 1e-12:                                              # every day says the same
        return {"mean": v, "lo": v, "hi": v, "p": 1 / (paths + 1) if v > 0 else 1.0, "se": 0.0}
    draw = np.random.default_rng(seed).integers(0, k, (paths, k)) + k * np.arange(paths)[:, None]
    z = np.bincount(draw.ravel(), minlength=paths * k).reshape(paths, k) @ both
    z = z[(z[:, 1:w:2] > 0).all(1)]                             # a draw without one of the groups says nothing
    t = (value(z[:, :w]) - v) / np.maximum(error(z[:, :w], z[:, w:].reshape(-1, w, w)), 1e-12)
    seen = [(y := x[x[:, 2 * g + 1] > 0])[:, 2 * g] / y[:, 2 * g + 1] for g in range(w // 2)]          # each day's own mean
    least, most = (sum(f(m) if g == 0 else -h(m) for g, m in enumerate(seen)) for f, h in ((np.min, np.max), (np.max, np.min)))
    return {"mean": v, "lo": max(v - float(np.quantile(t, .975)) * se, float(least)),
            "hi": min(v - float(np.quantile(t, .025)) * se, float(most)), "p": float((1 + (t >= v / se).sum()) / (len(t) + 1)), "se": se}


def cluster_mean(trades, paths: int, seed: int = 7) -> dict:
    """Mean R per trade: 95% interval and one-sided p for mean <= 0, with whole days resampled."""
    by = defaultdict(lambda: [0.0, 0.0])
    for t in trades:
        by[t.day][0] += t.r
        by[t.day][1] += 1
    return _by_day(np.array(list(by.values())), paths, seed)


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
            "avg_risk_ticks": float(np.mean([t.risk_ticks for t in trades])),
            "max_drawdown": drawdown(net), "max_drawdown_daily": drawdown(d),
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


def judge(s: dict, enough: bool, ev: dict, corrected: bool = True) -> str:
    """PASS / FAIL / INCONCLUSIVE, using criteria fixed before any run. `corrected`: it also survives the correction for many tries."""
    if not enough:
        return "INCONCLUSIVE (sample too small)"
    e, c = s["expectancy_r"], ev["criteria"]
    if (corrected and e["lo"] > 0 and e["mean"] >= c["min_expectancy_r"] and s["net_cost_stress"] > 0
            and s["best3_share"] is not None and s["best3_share"] <= c["max_best3_share"]):
        return "PASS"
    return "FAIL" if e["hi"] < c["min_expectancy_r"] or e["mean"] <= 0 else "INCONCLUSIVE"


def verdict(final: dict, development_trades: int, holm_ok: bool, ev: dict) -> str:
    """The verdict on the sealed final part."""
    m = ev["minimum"]
    return judge(final, final["trades"] >= m["trades_final"] and final["trade_days"] >= m["days_final"]
                 and development_trades >= m["trades_development"], ev, holm_ok)


def first_question(trades, days: list[str], opportunities: int, ins, ev: dict) -> dict:
    """One strategy, one try, on days nobody tuned it on. See [first_question] in evaluation.toml."""
    s, q = summary(trades, days, opportunities, ins, ev), ev["first_question"]
    s["detectable_r"] = detectable(s["expectancy_r"], 0.025) if trades else None        # 0.025: the low end of a two-sided 95% range
    return {"strategy": q["strategy"], **s, "verdict": judge(s, s["trades"] >= q["min_trades"] and s["trade_days"] >= q["min_days"], ev)}


def incremental(price_trades, keep: set, ev: dict, seed: int = 7) -> dict:
    """Section 7: what does a filter remove? `keep` holds (decision time, level) of the Price trades it lets through.

    The rejected trades are judged by their own result, then compared with the kept ones. Days are resampled whole."""
    paths, need = ev["criteria"]["bootstrap_paths"], ev["incremental"]["min_each"]
    by, cut = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0]), []
    for t in price_trades:
        j = 0 if (t.decision_ts, t.level) in keep else 2
        by[t.day][j] += t.r
        by[t.day][j + 1] += 1
        if j:
            cut.append(t)
    x = np.array(list(by.values())).reshape(-1, 4)
    nk, nr = int(x[:, 1].sum()), int(x[:, 3].sum())
    out = {"kept": nk, "rejected": nr, "rejected_winners": sum(t.r > 0 for t in cut), "rejected_losers": sum(t.r < 0 for t in cut)}
    if not nk or not nr:
        return {**out, "difference": None, "note": "identical or empty selection: no evidence"}
    out |= {"kept_mean_r": float(x[:, 0].sum() / nk), "rejected_mean_r": float(x[:, 2].sum() / nr)}
    out["difference"] = out["kept_mean_r"] - out["rejected_mean_r"]
    if min(nk, nr) < need:
        return {**out, "note": f"inconclusive: {nk} kept and {nr} rejected trades, {need} of each needed"}
    d, r = _by_day(x, paths, seed), cluster_mean(cut, paths, seed)
    what = ("the filter removes losing trades" if r["hi"] < 0 else "the filter removes profitable trades" if r["lo"] > 0 else
            "the removed trades are neither clearly losing nor clearly profitable")
    than = ("the kept trades did better" if d["lo"] > 0 else "the kept trades did worse" if d["hi"] < 0 else
            "no meaningful difference from the kept trades")
    return {**out, "lo": d["lo"], "hi": d["hi"], "rejected_lo": r["lo"], "rejected_hi": r["hi"], "note": f"{what}; {than}"}


def detectable(e: dict, alpha: float, power: float = 0.8) -> float | None:
    """The smallest true edge that a sample as noisy as this one would prove at `alpha` in 8 of 10 cases.

    An inconclusive result says nothing about edges below it."""
    z = NormalDist().inv_cdf
    return None if e["se"] is None else e["se"] * (z(1 - alpha) + z(power))
