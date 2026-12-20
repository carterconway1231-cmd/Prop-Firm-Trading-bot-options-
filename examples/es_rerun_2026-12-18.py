"""Re-run of the 12 Dec ES orb_cloud Topstep estimate on topstep_sim (2026-12-18).

Input: the 19 forward Lab-paper trades (R multiples, vault `Research/Prop firm/2026-12-12 Topstep buy decision.md`,
pairs split win+partial as in that study's sim.py), x $350 risk, treated as net P&L. Edge scenarios shift every trade
by the same R so the spread of outcomes is kept. Empty weekdays between trades are no-trade days (~0.86 trades/day).
Run: python examples/es_rerun_2026-12-18.py  (writes examples/es_rerun_2026-12-18.json)
"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd
from topstep_sim.inputs import TradeLogInput
from topstep_sim.engine import simulate
from topstep_sim.rules import make_config

HERE = os.path.dirname(os.path.abspath(__file__))
log = pd.read_csv(os.path.join(HERE, "es_orb_cloud_forward_19_R.csv"))
RISK = 350.0
KEYS = ["p_first_attempt_pass", "p_first_attempt_bust", "p_pass", "median_trading_days_to_pass",
        "expected_combine_fees", "expected_cost_per_pass", "p_first_payout", "p_breach_before_first_payout",
        "p_breach_before_second_payout", "expected_net_payout", "net_ev", "gate_pass"]
out = {}
for name, edge in [("forward 19 trades (+0.42R)", None), ("history 2026 (+0.28R)", 0.28),
                   ("half history (+0.14R)", 0.14), ("zero edge", 0.0)]:
    d = log.copy()
    if edge is not None:
        d["pnl"] = d["pnl"] - d["pnl"].mean() + edge
    d["pnl"] = d["pnl"] * RISK
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
        d.to_csv(f.name, index=False)
    for path in ("naf", "standard"):
        for mae in ("conservative", "close"):
            # exam=True on purpose: these are the 2026-11-12..2026-12-11 forward paper trades, i.e. this
            # run IS the forward exam (2025-26 lock). Without it the loader refuses the 2026 dates.
            src = TradeLogInput.from_csv(f.name, mae_unknown=mae, exam=True)
            s = simulate(src, make_config(path=path, dll=True), n_paths=20000, seed=20261218)
            out[f"{name} | {path} | mae {mae}"] = {k: s.get(k) for k in KEYS}
    os.unlink(f.name)
json.dump(out, open(os.path.join(HERE, "es_rerun_2026-12-18.json"), "w"), indent=1)
for k, v in out.items():
    print(f"{k:55s} first-pass {v['p_first_attempt_pass']:.1%} bust {v['p_first_attempt_bust']:.1%} "
          f"pass12m {v['p_pass']:.1%} cost/pass ${v['expected_cost_per_pass'] or 0:,.0f} "
          f"1st payout {v['p_first_payout'] or 0:.1%} breach<2nd {v['p_breach_before_second_payout'] or 0:.1%} "
          f"netEV ${v['net_ev']:,.0f} gate {'PASS' if v['gate_pass'] else 'FAIL'}")
