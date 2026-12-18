"""Report-only search over contracts and personal daily stops, plus a win-rate x R grid.

Every setting is run with the same seed, and each path has its own random stream, so path i starts
from the same days under every setting (common random numbers). This removes most, not all, of the
luck from row-to-row differences: once a setting changes how many days a path uses (an earlier
pass or bust, a stop), the rest of that path sees different days. Nothing here changes a rule.
"""
from __future__ import annotations

from dataclasses import replace

from .engine import simulate
from .inputs import ParametricInput
from .rules import MICROS_PER_MINI, Config, Controls

PROFIT_STOPS = (None, 600, 900, 1200, 1500, 1600)
LOSS_STOPS = (None, 300, 500, 750)


def optimize(source, config: Config, n_paths: int = 1000, seed: int | None = 7,
             contracts=None, profit_stops=PROFIT_STOPS, loss_stops=LOSS_STOPS) -> list[dict]:
    """One row per (contracts, profit stop, loss stop), best net EV first."""
    if contracts is None:
        if getattr(source, "micro", False):
            top = config.combine.max_contracts * MICROS_PER_MINI
            contracts = sorted({c for c in (1, 2, 3, 5, 10, 20, 30, 40, 50) if c <= top} | {top})
        else:
            contracts = range(1, config.combine.max_contracts + 1)
    rows = []
    for c in contracts:
        sized = source.with_contracts(c)
        for ps in profit_stops:
            for ls in loss_stops:
                cfg = replace(config, controls=Controls(ps, ls))
                s = simulate(sized, cfg, n_paths, seed)
                cost = s["expected_all_fees"] if cfg.run_xfa else s["expected_combine_fees"]
                rows.append({
                    "contracts": c, "profit_stop": ps, "loss_stop": ls,
                    "p_pass": s["p_pass"],
                    "p_breach_before_second_payout": s.get("p_breach_before_second_payout"),
                    "expected_cost": cost,
                    "pass_per_100": 100.0 * s["p_pass"] / cost if cost > 0 else None,
                    "net_ev": s.get("net_ev"),
                    "gate_pass": s.get("gate_pass"),
                })
    key = "net_ev" if config.run_xfa else "p_pass"
    rows.sort(key=lambda r: -(r[key] if r[key] is not None else float("-inf")))
    return rows


def winrate_r_grid(win_rates, r_multiples, avg_loss: float, trades_per_day: float,
                   config: Config, n_paths: int = 1000, seed: int | None = 7,
                   **input_kwargs) -> list[list[float]]:
    """P(pass the Combine) for each win rate (rows) x R multiple (columns); avg_win = R x avg_loss."""
    cfg = replace(config, run_xfa=False)
    grid = []
    for w in win_rates:
        row = []
        for r in r_multiples:
            src = ParametricInput(win_rate=w, avg_win=r * avg_loss, avg_loss=avg_loss,
                                  trades_per_day=trades_per_day, **input_kwargs)
            row.append(simulate(src, cfg, n_paths, seed)["p_pass"])
        grid.append(row)
    return grid
