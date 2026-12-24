"""One strategy's trades through the Topstep 50K simulator (topstep_sim): violations and account-failure odds."""
from __future__ import annotations

from collections import defaultdict

from topstep_sim.engine import CombineState, simulate, simulate_combine_day
from topstep_sim.inputs import TradeLogInput
from topstep_sim.rules import make_config


def day_tuples(trades, days: list[str], ins) -> tuple:
    """Every session in order, including the ones without a trade. P&L is net; the worst open loss includes fees."""
    by = defaultdict(list)
    for t in trades:
        by[t.day].append((t.net, min(t.mae_ticks * ins.tick_value - ins.fee_rt, t.net, 0.0)))
    return tuple(tuple(by.get(d, ())) for d in days)


def account(trades, days: list[str], ins, paths: int = 5000, block: int = 5) -> dict:
    """Replays the real order once, then resamples 5-day blocks. One contract per trade."""
    cfg, seq = make_config(), day_tuples(trades, days, ins)
    st, busts, passes, dll = CombineState.new(cfg.combine), 0, 0, 0
    for d in seq:
        r = simulate_combine_day(d, st, cfg.combine)
        busts, passes, dll = busts + r.failed, passes + r.passed, dll + r.dll_hit
        if r.failed or r.passed:
            st = CombineState.new(cfg.combine)
    s = simulate(TradeLogInput(seq, block=block, micro=bool(ins.micro_of), source="amtflow"), cfg, paths)
    return {"drawdown_violations": busts, "daily_limit_hits": dll, "combine_passes": passes,
            "p_pass_first_attempt": s["p_first_attempt_pass"], "p_bust_first_attempt": s["p_first_attempt_bust"],
            "p_funded_breach_before_2nd_payout": s["p_breach_before_second_payout"], "net_ev": s["net_ev"],
            "gate": "PASS" if s["gate_pass"] else "FAIL", "paths": paths}
