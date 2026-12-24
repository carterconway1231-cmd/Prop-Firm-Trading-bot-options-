"""Two follow-up questions on the bar stand-in, asked after its one look. Descriptive only: nothing is tuned or re-judged.

1. What share of the planned risk do costs eat, and what is left before costs?
2. How much history does each confirmation need before it can be judged at all? The stand-in's failed-extension signals
   (NQ, prior-day high/low) are thinned at random to each filter's pass rate on the one real NQ day. The minimum sample
   comes from config/evaluation.toml.

Run:  python examples/amtflow_proxy_followup_2026-12-24.py <folder with 2015.parquet ... 2024.parquet>
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amtflow import bar_proxy as bp  # noqa: E402
from amtflow import calendar as cal  # noqa: E402
from amtflow import config  # noqa: E402

NQ, EV, LIMIT = config.instrument("NQ"), config.evaluation(), config.load()["limits"]
SHARE = {"development": .6, "final": .2}                # of the sessions 2021 to 2024, see [split] in config/evaluation.toml
RATES = json.loads((ROOT / "docs/amtflow/selectivity-2026-12-24.json").read_text())["NQU6_2026-08-24.npz"]["pass_rate_given_price"]

days = bp.load_days(sys.argv[1])
signals, risk, gross = [], [], []                       # per eligible day: (signal bar, exit bar, lost)
for d in sorted(days):
    p = cal.step(d, -1)
    if p not in days or cal.near_roll(d) or not cal.baseline_eligible(d)[0]:
        continue
    b, prev, today, busy, n, lost = days[d], days[p], [], 0, 0, 0
    levels = np.array([int(prev[:, 1].max())]), np.array([int(prev[:, 2].min())])
    for _, i, setup, side, ext in sorted(bp.scan(b, *levels), key=lambda s: s[1]):
        t = bp.trade(b, i, side, ext) if setup == "B" and i < 389 else None
        if t is None:
            continue
        today.append((i, t[2], t[0] < 0))
        if i >= busy and n < LIMIT["max_entries_per_day"] and lost < LIMIT["max_losses_per_day"]:
            busy, n, lost = t[2], n + 1, lost + (t[0] < 0)
            r = side * (b[i + 1, 0] + 2 * side - (ext - side))
            cost = (2 + (0 if t[0] > 0 else 2) + NQ.fee_rt / NQ.tick_value) / r         # entry, stop or time exit, fees
            risk.append((r, cost))
            gross.append(t[1] + cost)
    signals.append(today)

risk, gross = np.array(risk), np.array(gross)
se = gross.std(ddof=1) / len(gross) ** .5
per_year = len(signals) / len({d.year for d in days})
need = max(EV["minimum"]["trades_final"] / SHARE["final"], EV["minimum"]["trades_development"] / SHARE["development"])
out = {"trades": len(gross), "planned_risk_ticks": np.quantile(risk[:, 0], [.25, .5, .75]).tolist(),
       "cost_in_r": {"median": round(float(np.median(risk[:, 1])), 3), "mean": round(float(risk[:, 1].mean()), 3)},
       "mean_r_before_costs": [round(float(x), 3) for x in (gross.mean(), gross.mean() - 1.96 * se, gross.mean() + 1.96 * se)],
       "eligible_days_per_year": round(per_year), "trades_needed_in_total": need, "history": {}}
rng = np.random.default_rng(1)
for name, rate in RATES.items():
    runs, taken = 1 if rate >= 1 else 40 if rate > .01 else 400, 0
    for _ in range(runs):
        for today in signals:
            busy = n = lost = 0
            for i, end, loss in today:
                if i >= busy and n < LIMIT["max_entries_per_day"] and lost < LIMIT["max_losses_per_day"] and rng.random() < rate:
                    busy, n, lost = end, n + 1, lost + loss
            taken += n
    a_day = taken / runs / len(signals)
    out["history"][name] = {"kept": round(rate, 4), "trades_per_day": round(a_day, 4), "years_needed": round(need / a_day / per_year, 1),
                            "final_trades_from_2021_2024": round(a_day * 4 * per_year * SHARE["final"])}
print(json.dumps(out, indent=1))
