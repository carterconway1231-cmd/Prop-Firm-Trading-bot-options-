"""Tests for the Topstep 50K simulator (spec section 7: docs/topstep-50k-spec.md)."""
import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from topstep_sim import rules as R
from topstep_sim.__main__ import main
from topstep_sim.engine import (CombineState, XfaState, effective_target, payout_amount,
                                payout_eligible, run_career, run_xfa, simulate,
                                simulate_combine_day, simulate_xfa_day, take_payout)
from topstep_sim.inputs import DayStream, ParametricInput, TradeLogInput, from_backtest
from topstep_sim.optimize import optimize, winrate_r_grid
from topstep_sim.rules import CombineRules, Controls, XfaRules

NO_DLL = CombineRules(dll=None)


class Script:
    """A day source that plays a fixed list of days in order, then empty days."""
    contracts = 1

    def __init__(self, days):
        self.days = list(days)

    def draw_days(self, rng, n):
        out = [tuple(self.days.pop(0)) if self.days else () for _ in range(n)]
        return out


def stream(days):
    return DayStream(Script(days), np.random.default_rng(0), chunk=1)


def win(x):           # a trade that closes at +x and never went red
    return ((x, 0.0),)


def play(days, rules=CombineRules(), controls=Controls(), state=None):
    state = state or CombineState.new(rules)
    return state, [simulate_combine_day(d, state, rules, controls) for d in days]


# --------------------------------------------------------------------------- consistency target
def test_consistency_target_examples():
    rules = CombineRules()
    assert effective_target(1600, rules) == 3000
    assert effective_target(1800, rules) == pytest.approx(3272.73, abs=0.01)   # Topstep shows $3,273
    assert round(effective_target(1800, rules)) == 3273
    assert effective_target(2200, rules) == pytest.approx(4000)


def test_losing_day_does_not_lower_best_day():
    state, _ = play([win(1800), ((-500, -500),)])
    assert state.best_day == 1800
    assert effective_target(state.best_day, CombineRules()) == pytest.approx(3272.73, abs=0.01)


# --------------------------------------------------------------------------- MLL
def test_mll_trails_end_of_day_balance():
    state, _ = play([win(500)])
    assert state.floor == 48_500


def test_mll_locks_at_starting_balance():
    state, _ = play([win(1500), win(1000)], rules=replace(CombineRules(), consistency=None, profit_target=10_000))
    assert state.balance == 52_500
    assert state.floor == 50_000                       # not 50,500


def test_mll_never_moves_down_after_losing_day():
    state, _ = play([win(800), ((-600, -600),)])
    assert state.floor == 48_800


def test_intraday_touch_fails_even_when_trade_closes_green():
    _, res = play([((500.0, -2000.0),)], rules=NO_DLL)
    assert res[0].failed


def test_equity_exactly_at_floor_fails_and_just_above_survives():
    _, res = play([((-1999.99, -1999.99),)], rules=NO_DLL)
    assert not res[0].failed
    _, res = play([((-2000.0, -2000.0),)], rules=NO_DLL)
    assert res[0].failed


# --------------------------------------------------------------------------- minimum days
def test_two_days_of_1500_pass_on_day_two():
    _, res = play([win(1500), win(1500)])
    assert not res[0].passed and res[1].passed


def test_single_3000_day_cannot_pass_and_raises_target():
    state, res = play([win(3000)])
    assert not res[0].passed
    assert effective_target(state.best_day, CombineRules()) == pytest.approx(5454.55, abs=0.01)


# --------------------------------------------------------------------------- DLL
def test_dll_hit_by_mae_flattens_and_stops_without_failure():
    day = ((300.0, -1200.0), (500.0, 0.0))
    state, res = play([day])
    assert res[0].pnl == -1000 and res[0].dll_hit and not res[0].failed
    assert state.balance == 49_000


def test_dll_off_same_trade_continues():
    day = ((300.0, -1200.0), (500.0, 0.0))
    _, res = play([day], rules=NO_DLL)
    assert res[0].pnl == 800 and not res[0].failed


def test_losers_stop_at_dll_through_their_mae():
    # several small losers (mae == pnl): the third trade's open loss reaches -1,000 and is flattened
    day = tuple((-400.0, -400.0) for _ in range(5))
    _, res = play([day])
    assert res[0].pnl == -1000 and res[0].dll_hit


def test_closing_loss_beyond_dll_is_capped():
    # hand-built trades whose recorded mae (0) is above the close: only the closing-loss check
    # can stop the day (inputs never produce this, the branch is a guard)
    day = tuple((-400.0, 0.0) for _ in range(5))
    _, res = play([day])
    assert res[0].pnl == -1000 and res[0].dll_hit and not res[0].failed


# --------------------------------------------------------------------------- DLL vs MLL
def _state(balance, floor):
    return CombineState(balance=balance, floor=floor, max_eod=balance)


def test_mll_nearer_than_dll_fails():
    _, res = play([((-900.0, -900.0),)], state=_state(48_800, 48_000))   # MLL 800 away, DLL 1000
    assert res[0].failed


def test_dll_nearer_than_mll_is_not_a_failure():
    _, res = play([((-1200.0, -1200.0),)], state=_state(49_500, 48_000))  # MLL 1500 away
    assert res[0].dll_hit and not res[0].failed and res[0].pnl == -1000


def test_dll_and_mll_tie_counts_as_mll():
    _, res = play([((-1000.0, -1000.0),)], state=_state(49_000, 48_000))
    assert res[0].failed


# --------------------------------------------------------------------------- fees
BUST = ((-2000.0, -2000.0), )
NAF = R.fees_for("naf", dll=True)


def test_prices():
    assert R.fees_for("naf", True).monthly == 85 and R.fees_for("naf", True).reset == 85
    assert R.fees_for("naf", False).monthly == 95 and R.fees_for("naf", False).activation == 0
    std = R.fees_for("standard", True)
    assert (std.monthly, std.reset, std.activation) == (49, 49, 149)
    assert R.fees_for("naf", True).b2f == 549 and R.fees_for("naf", False).b2f == 599


def test_breach_with_banked_credit_uses_credit():
    days = [()] * 21 + [BUST] + [win(1500), win(1500)]
    c = run_career(stream(days), NO_DLL, NAF)
    assert c["passed"] and c["credits_used"] == 1 and c["resets_bought"] == 0
    assert c["months_billed"] == 2 and c["total_fees"] == 2 * 85


def test_breach_without_credit_buys_reset():
    c = run_career(stream([BUST, win(1500), win(1500)]), NO_DLL, NAF)
    assert c["passed"] and c["resets_bought"] == 1 and c["credits_used"] == 0
    assert c["attempts"] == 2 and c["total_fees"] == 85 + 85
    assert c["first_attempt_busted"] and not c["first_attempt_passed"]


def test_reset_pushes_rebill_21_sessions_out():
    # bust on session 10; pass on sessions 30-31 = 21 sessions after the reset: no rebill yet
    days = [()] * 9 + [BUST] + [()] * 19 + [win(1500), win(1500)]
    c = run_career(stream(days), NO_DLL, NAF)
    assert c["passed"] and c["days"] == 31 and c["months_billed"] == 1
    # one more empty session: the pushed rebill lands before the last winning day
    days = [()] * 9 + [BUST] + [()] * 20 + [win(1500), win(1500)]
    c = run_career(stream(days), NO_DLL, NAF)
    assert c["passed"] and c["months_billed"] == 2


def test_standard_path_charges_activation_on_pass():
    c = run_career(stream([win(1500), win(1500)]), CombineRules(), R.fees_for("standard", True))
    assert c["passed"] and c["total_fees"] == 49 + 149


def test_naf_with_dll_costs_85_a_month_and_no_activation():
    c = run_career(stream([win(1500), win(1500)]), CombineRules(), NAF)
    assert c["total_fees"] == 85


def test_give_up_after_max_months():
    c = run_career(stream([]), CombineRules(), NAF, max_months=2)
    assert c["gave_up"] and not c["passed"] and c["days"] == 42 and c["months_billed"] == 2


# --------------------------------------------------------------------------- XFA
def xfa_rules(**kw):
    base = dict(payout_cap=R.payout_cap("standard", True), payout_goal=1)
    base.update(kw)
    return XfaRules(**base)


def test_xfa_standard_needs_five_days_of_150():
    out = run_xfa(stream([win(150)] * 4 + [win(149)] * 3), xfa_rules(max_sessions=7))
    assert out["outcome"] == "timeout" and not out["payouts"]
    out = run_xfa(stream([win(150)] * 5), xfa_rules())
    assert out["outcome"] == "goal" and out["days"] == 5
    assert out["payouts"][0] == (375.0, pytest.approx(337.5))       # 50% of $750, 90% to trader


def test_payout_caps_and_amount():
    assert R.payout_cap("standard", False) == 2000 and R.payout_cap("consistency", False) == 3000
    assert R.payout_cap("standard", True) == 4000 and R.payout_cap("consistency", True) == 6000
    # Topstep's payout table starts at a $6,000 balance: on a 50K Standard XFA the cap binds
    assert payout_amount(6000, xfa_rules(payout_cap=2000)) == 2000
    assert payout_amount(6000, xfa_rules(payout_cap=4000)) == 3000          # 50% binds
    assert payout_amount(240, xfa_rules()) == 0                             # below the $125 minimum


def test_take_payout_pays_90_percent_and_sets_floor_to_zero():
    rules = xfa_rules(payout_cap=2000)
    state = XfaState.new(rules)
    state.balance = 6000.0
    gross, net = take_payout(state, rules)
    assert (gross, net) == (2000, pytest.approx(1800)) and state.balance == 4000
    assert state.floor == 0 and state.paid
    simulate_xfa_day(win(3000), state, rules)                    # a big day must not move it
    assert state.floor == 0


def test_xfa_mll_trails_and_locks_at_zero_before_first_payout():
    rules = xfa_rules()
    state = XfaState.new(rules)
    assert state.floor == -2000
    simulate_xfa_day(win(1500), state, rules)
    assert state.floor == -500
    simulate_xfa_day(win(1500), state, rules)
    assert state.floor == 0


def test_standard_needs_profit_since_last_payout():
    rules = xfa_rules()
    state = XfaState.new(rules)
    state.payouts, state.balance_after_payout, state.window_wins = [(2000, 1800)], 2500.0, 5
    state.balance = 1800.0                                       # Topstep's "Payout 4" row
    assert not payout_eligible(state, rules)
    state.balance = 2500.01
    assert payout_eligible(state, rules)


def test_request_day_is_the_eligible_day_and_new_window_starts_next_session():
    # 8284233: a day locks at 4:00 PM CT, the next trading day starts at 5:00 PM CT. Eligible at
    # EOD 5 -> request on day 5 after the lock (day 5 is the request day); sessions 6-10 make the
    # next window and the second payout is requested on day 10.
    out = run_xfa(stream([win(200)] * 20), xfa_rules(payout_goal=2))
    assert out["outcome"] == "goal" and len(out["payouts"]) == 2
    assert out["days"] == 10


def test_request_next_session_option_excludes_that_session():
    # conservative option: request at the start of session 6, which then does not count
    out = run_xfa(stream([win(200)] * 20), xfa_rules(payout_goal=2, request_next_session=True))
    assert out["outcome"] == "goal" and len(out["payouts"]) == 2
    assert out["days"] == 11


def test_consistency_path_40_percent_rule():
    rules = xfa_rules(payout_path="consistency", payout_cap=R.payout_cap("consistency", True))
    state = XfaState.new(rules)
    state.window_days, state.window_profit, state.window_best = 3, 1000.0, 400.0
    assert payout_eligible(state, rules)                         # exactly 40% is allowed
    state.window_best = 450.0
    assert not payout_eligible(state, rules)
    state.window_best, state.window_days = 300.0, 2
    assert not payout_eligible(state, rules)                     # needs 3 trading days


def test_xfa_breach_before_first_payout_and_back2funded():
    days = [((-2000.0, -2000.0),)] * 3
    out = run_xfa(stream(days), xfa_rules(dll=None))
    assert out["outcome"] == "breach" and out["breached_before_first"] and out["breached_before_second"]
    out = run_xfa(stream(days), xfa_rules(dll=None, b2f=True, b2f_fee=549.0))
    assert out["reactivations"] == 2 and out["b2f_fees"] == 2 * 549 and out["outcome"] == "breach"


def test_scaling_plan_cuts_oversize_days():
    assert R.max_contracts_for(-500, R.XFA_SCALING_50K) == 2
    assert R.max_contracts_for(1500, R.XFA_SCALING_50K) == 3
    assert R.max_contracts_for(2000.01, R.XFA_SCALING_50K) == 5
    rules = xfa_rules()
    state = XfaState.new(rules)
    pnl, *_ = simulate_xfa_day(win(1000), state, rules, contracts=5)   # 2 of 5 contracts allowed
    assert pnl == pytest.approx(400)


# --------------------------------------------------------------------------- gambler's ruin
def ruin_config():
    combine = CombineRules(consistency=None, trailing=False, min_trading_days=0, dll=None)
    return replace(R.make_config(run_xfa=False, max_months=None), combine=combine)


def ruin_input(p):
    return ParametricInput(win_rate=p, avg_win=100, avg_loss=100, trades_per_day=1,
                           fixed_trades=True, commission=0.0, winner_mae_frac=0.0)


def test_gamblers_ruin_fair_coin():
    s = simulate(ruin_input(0.5), ruin_config(), n_paths=20_000, seed=11, max_attempts=1)
    assert s["p_first_attempt_pass"] == pytest.approx(0.40, abs=0.015)


def test_gamblers_ruin_biased_coin():
    p, q = 0.55, 0.45
    expected = (1 - (q / p) ** 20) / (1 - (q / p) ** 50)
    s = simulate(ruin_input(p), ruin_config(), n_paths=20_000, seed=12, max_attempts=1)
    assert s["p_first_attempt_pass"] == pytest.approx(expected, abs=0.015)


# --------------------------------------------------------------------------- reproducibility
def test_same_seed_same_summary():
    src = ParametricInput(0.47, 1050, 350, 0.85)
    a = simulate(src, R.make_config(), n_paths=500, seed=3)
    b = simulate(src, R.make_config(), n_paths=500, seed=3)
    c = simulate(src, R.make_config(), n_paths=500, seed=4)
    assert a == b
    assert a != c


def test_contracts_above_combine_limit_rejected():
    with pytest.raises(ValueError):
        simulate(ParametricInput(0.5, 100, 100, 1, contracts=6), R.make_config(), 10)


def test_typed_numbers_are_gross():
    src = ParametricInput(1.0, 1050, 350, 1, fixed_trades=True, contracts=2)
    (day,) = src.draw_days(np.random.default_rng(0), 1)
    assert day[0][0] == pytest.approx(2 * (1050 - 3.78))
    assert day[0][1] == pytest.approx(-700)                      # winner went to the full stop


# --------------------------------------------------------------------------- trade log CSV
# Dates are 2015: same weekdays and DST dates as 2026, and outside the 2025-26 lock.
def test_tradelog_date_pnl_mae(tmp_path):
    f = tmp_path / "log.csv"
    f.write_text("date,pnl,mae\n2015-01-05,100,-50\n2015-01-05,-80,-120\n2015-01-08,200,-10\n")
    log = TradeLogInput.from_csv(f)
    assert len(log.days) == 4                                    # Mon..Thu, Tue and Wed empty
    assert log.days[0] == ((100.0, -50.0), (-80.0, -120.0))
    assert log.days[1] == () and log.days[2] == ()
    assert log.days[3] == ((200.0, -10.0),)


def test_tradelog_unknown_mae_rules(tmp_path):
    f = tmp_path / "log.csv"
    f.write_text("date,pnl\n2015-01-02,300\n2015-01-05,-100\n2015-01-05,-300\n")
    log = TradeLogInput.from_csv(f)
    assert len(log.days) == 2                                    # Fri, then Mon (weekend skipped)
    assert log.days[0] == ((300.0, -200.0),)                     # mean loss 200
    assert log.days[1] == ((-100.0, -200.0), (-300.0, -300.0))
    close = TradeLogInput.from_csv(f, mae_unknown="close")
    assert close.days[0] == ((300.0, 0.0),)


def test_tradelog_propbot_format_and_gross(tmp_path):
    f = tmp_path / "trades.csv"
    pd.DataFrame({
        "day": ["2015-01-06", "2015-01-06"],
        "entry_time": ["2015-01-06 09:00", "2015-01-06 08:40"],
        "exit_time": ["2015-01-06 10:00", "2015-01-06 09:10"],
        "pnl": [50.0, -20.0], "mae": [-10.0, -30.0],
    }).to_csv(f, index=False)
    log = TradeLogInput.from_csv(f)
    assert log.days == (((-20.0, -30.0), (50.0, -10.0)),)        # sorted by exit time
    gross = TradeLogInput.from_csv(f, gross=True, commission=3.78)
    assert gross.days[0][1][0] == pytest.approx(50 - 3.78)


def test_tradelog_block_bootstrap_keeps_runs():
    log = TradeLogInput(days=tuple(win(i) for i in range(1, 11)), block=5)
    days = log.draw_days(np.random.default_rng(1), 10)
    values = [d[0][0] for d in days]
    for k in (0, 5):
        run = values[k:k + 5]
        assert all((b - a) % 10 == 1 for a, b in zip(run, run[1:]))


def test_backtest_input_not_built_yet():
    with pytest.raises(NotImplementedError):
        from_backtest()


# --------------------------------------------------------------------------- optimizer and CLI
def test_optimizer_rows_and_grid():
    src = ParametricInput(0.47, 1050, 350, 0.85)
    rows = optimize(src, R.make_config(), n_paths=50, seed=1, contracts=[1, 2],
                    profit_stops=(None, 1500), loss_stops=(None, 500))
    assert len(rows) == 8
    assert {"p_pass", "expected_cost", "pass_per_100", "net_ev"} <= set(rows[0])
    grid = winrate_r_grid([0.4, 0.6], [1, 3], 350, 1, R.make_config(), n_paths=50, seed=1)
    assert len(grid) == 2 and len(grid[0]) == 2 and grid[1][1] >= grid[0][0]


NUMBERS = ["--win-rate", "0.47", "--avg-win", "1050", "--avg-loss", "350", "--trades-per-day", "0.85"]


def test_cli_numbers_prints_assumptions_and_gate(capsys, tmp_path):
    out_json = tmp_path / "s.json"
    main(["numbers", *NUMBERS, "--paths", "200", "--seed", "7", "--json", str(out_json)])
    text = capsys.readouterr().out
    assert "Scaling Plan" in text and "$85" in text and "lock at $0" in text
    assert "Carter's gate:" in text
    assert json.loads(out_json.read_text())["n_paths"] == 200


def test_cli_tradelog_and_page(capsys, tmp_path):
    f = tmp_path / "log.csv"
    f.write_text("date,pnl\n" + "".join(f"2015-01-{d:02d},{p}\n"
                                        for d, p in [(5, 400), (6, -200), (7, 300), (8, 250)]))
    main(["tradelog", str(f), "--paths", "100"])
    assert "Scaling Plan" in capsys.readouterr().out
    page = tmp_path / "p.html"
    main(["page", str(page), *NUMBERS, "--paths", "100", "--opt-paths", "20", "--grid-paths", "20"])
    html = page.read_text()
    assert "cdn.plot.ly" in html and "Scaling Plan" in html and "Optimizer" in html


# --------------------------------------------------------------------------- review fixes 2026-12-18
def test_combine_consistency_exactly_55_percent_passes():
    # best day / total == 0.55 exactly ("at or below"); float division used to fail this case
    rules = CombineRules()
    state = CombineState(balance=50_000 + 3728.20, floor=50_000, max_eod=53_728.20,
                         best_day=2050.51, trading_days=3)
    assert simulate_combine_day((), state, rules).passed
    state.best_day = 2050.52                                     # a cent over 55%
    assert not simulate_combine_day((), state, rules).passed


def test_xfa_consistency_exactly_40_percent_with_float_error():
    rules = xfa_rules(payout_path="consistency", payout_cap=R.payout_cap("consistency", True))
    state = XfaState.new(rules)
    # $2.74 / $6.85 is exactly 40%, but 2.74 / 6.85 > 0.4 in binary floating point
    assert 2.74 / 6.85 > 0.4
    state.window_days, state.window_profit, state.window_best = 3, 6.85, 2.74
    assert payout_eligible(state, rules)


def test_standard_activation_with_dll_is_a_flagged_parameter():
    assert R.fees_for("standard", True).activation == R.STANDARD_DLL_ACTIVATION
    assert R.fees_for("standard", False).activation == R.STANDARD_ACTIVATION
    assert any("Responsible Trading Advantage" in a for a in R.ASSUMPTIONS)


def test_micros_count_as_tenth_of_a_mini():
    cfg = R.make_config()
    micro = ParametricInput(0.5, 100, 100, 1, contracts=50, micro=True, commission=1.22)
    simulate(micro, cfg, n_paths=5)                              # 50 micros = 5 minis: allowed
    with pytest.raises(ValueError):
        simulate(replace(micro, contracts=51), cfg, n_paths=5)
    # XFA scaling at $0 balance allows 2 minis = 20 micros: 25 micros are cut to 20 (x 0.8)
    rules = xfa_rules()
    state = XfaState.new(rules)
    pnl, *_ = simulate_xfa_day(win(1000), state, rules, contracts=2.5)
    assert pnl == pytest.approx(800)
    state = XfaState.new(rules)
    pnl, *_ = simulate_xfa_day(win(1000), state, rules, contracts=2.0)   # 20 micros: not cut
    assert pnl == pytest.approx(1000)


def test_cli_micro_uses_mes_commission(capsys):
    main(["numbers", *NUMBERS, "--contracts", "20", "--micro", "--paths", "20"])
    text = capsys.readouterr().out
    assert "20 micro(s)" in text and "$1.22" in text and "--micro" in text


def test_split_assumption_and_first_10k_option():
    assert any("12 Jan 2026" in a for a in R.ASSUMPTIONS)
    rules = xfa_rules(payout_cap=4000, split_free_first=10_000)
    state = XfaState.new(rules)
    state.balance = 8000.0
    assert take_payout(state, rules) == (4000, pytest.approx(4000))      # inside the first $10K
    state.balance = 20_000.0
    rules = replace(rules, payout_cap=8000)
    gross, net = take_payout(state, rules)                               # 6,000 free + 2,000 at 90%
    assert gross == 8000 and net == pytest.approx(6000 + 1800)


def test_tradelog_rejects_positive_mae():
    df = pd.DataFrame({"date": ["2015-01-05", "2015-01-06"], "pnl": [100, -50], "mae": [1500, 80]})
    with pytest.raises(ValueError, match="mae"):
        TradeLogInput.from_frame(df)


def test_tradelog_dst_offsets_parse_in_exchange_time():
    df = pd.DataFrame({"exit_time": ["2015-01-05 10:00:00-06:00", "2015-03-10 23:30:00-05:00"],
                       "pnl": [10.0, -5.0], "mae": [-1.0, -5.0]})
    log = TradeLogInput.from_frame(df)
    assert log.days[0] == ((10.0, -1.0),)
    assert log.days[-1] == ((-5.0, -5.0),)                       # 23:30 CDT stays on 10 Mar


def test_payout_goal_one_makes_gate_not_measurable():
    src = ParametricInput(0.47, 1050, 350, 0.85)
    s = simulate(src, R.make_config(payout_goal=1), n_paths=100)
    assert s["p_breach_before_second_payout"] is None and s["gate_pass"] is None
    from topstep_sim.report import gate_line
    assert "n/a" in gate_line(s)
    with pytest.raises(ValueError):
        R.make_config(payout_goal=0)


def test_cli_optimize_honours_given_contracts_and_stops(capsys):
    main(["optimize", "numbers", *NUMBERS, "--contracts", "2", "--profit-stop", "900",
          "--loss-stop", "500", "--paths", "20"])
    text = capsys.readouterr().out
    assert "1 settings" in text and "contracts (minis) 2;" in text
    main(["optimize", "numbers", *NUMBERS, "--loss-stop", "500", "--paths", "10", "--top", "100"])
    text = capsys.readouterr().out
    assert "30 settings" in text and "contracts (minis) 1, 2, 3, 4, 5;" in text


def test_block_bootstrap_not_cut_at_chunk_boundary():
    log = TradeLogInput(days=tuple(win(i) for i in range(1, 1001)), block=100)
    ds = DayStream(log, np.random.default_rng(3))
    values = [ds.next()[0][0] for _ in range(300)]
    breaks = [k for k in range(1, 300) if (values[k] - values[k - 1]) % 1000 != 1]
    assert all(k % 100 == 0 for k in breaks)


def test_max_spend_below_first_month_never_buys():
    out = run_career(stream([]), CombineRules(), R.fees_for("naf", True), max_months=None,
                     max_spend=50)
    assert out["gave_up"] and out["total_fees"] == 0 and out["days"] == 0


def test_config_defaults_agree_with_make_config():
    c = R.Config()
    assert c.xfa.b2f_fee == c.fees.b2f == 549.0
    assert c.xfa == R.make_config().xfa


def test_zero_paths_rejected():
    with pytest.raises(ValueError):
        simulate(ParametricInput(0.5, 100, 100, 1), R.make_config(), n_paths=0)
    with pytest.raises(SystemExit):
        main(["numbers", *NUMBERS, "--paths", "0"])


def test_paths_have_their_own_streams():
    # path 0's XFA stage uses days; before, that shifted every later path's Combine days
    from topstep_sim.engine import run_paths
    src = ParametricInput(0.47, 1050, 350, 0.85)
    a = run_paths(src, R.make_config(run_xfa=False), 20, seed=5)
    b = run_paths(src, R.make_config(run_xfa=True), 20, seed=5)
    assert [r["combine"] for r in a] == [r["combine"] for r in b]


def test_gate_uses_first_attempt_pass_not_pass_with_resets():
    # a weak edge passes eventually with resets but not on the first attempt: the gate must FAIL
    from topstep_sim.inputs import ParametricInput
    from topstep_sim.engine import simulate
    src = ParametricInput(win_rate=0.45, avg_win=600, avg_loss=400, trades_per_day=1.0)
    s = simulate(src, n_paths=2000, seed=3)
    assert s["p_pass"] > 0.70 and s["p_first_attempt_pass"] < 0.70
    assert s["gate_pass"] is False


def test_scaling_plan_matches_topstep_table_image():
    from topstep_sim.rules import max_contracts_for, XFA_SCALING_50K
    assert max_contracts_for(0.0, XFA_SCALING_50K) == 2
    assert max_contracts_for(1_499.99, XFA_SCALING_50K) == 2
    assert max_contracts_for(1_500.0, XFA_SCALING_50K) == 3
    assert max_contracts_for(2_000.0, XFA_SCALING_50K) == 3
    assert max_contracts_for(2_000.01, XFA_SCALING_50K) == 5


# --------------------------------------------------------------------------- 2025-26 lock (2026-12-20)
def test_tradelog_locked_years_refused_without_exam(tmp_path):
    from topstep_sim.inputs import LockedDataError
    df = pd.DataFrame({"date": ["2024-12-31", "2025-01-02"], "pnl": [100.0, -50.0]})
    with pytest.raises(LockedDataError, match=r"locked exam years \(2025-26\).*--exam .*exam=True"):
        TradeLogInput.from_frame(df)
    f = tmp_path / "log.csv"
    df.to_csv(f, index=False)
    with pytest.raises(LockedDataError, match="2025-01-02"):
        TradeLogInput.from_csv(f)
    # a timestamp late on 31 Dec 2024 (exchange time) is still 2024
    late = pd.DataFrame({"exit_time": ["2024-12-31 23:30:00-06:00"], "pnl": [10.0]})
    assert len(TradeLogInput.from_frame(late).days) == 1


def test_tradelog_locked_years_accepted_with_exam(tmp_path):
    df = pd.DataFrame({"date": ["2026-11-12", "2026-11-13"], "pnl": [100.0, -50.0]})
    log = TradeLogInput.from_frame(df, exam=True)
    assert log.days == (((100.0, -50.0),), ((-50.0, -50.0),))   # unknown MAE: mean loss 50
    f = tmp_path / "log.csv"
    df.to_csv(f, index=False)
    assert TradeLogInput.from_csv(f, exam=True).days == log.days


def test_tradelog_pre_2025_accepted_without_exam():
    df = pd.DataFrame({"date": ["2021-03-01", "2024-12-31"], "pnl": [100.0, -50.0]})
    assert len(TradeLogInput.from_frame(df).days) > 0


def test_cli_tradelog_refuses_locked_years_without_exam(capsys, tmp_path):
    f = tmp_path / "log.csv"
    f.write_text("date,pnl\n2024-12-30,400\n2025-01-02,-200\n")
    for argv in (["tradelog", str(f)], ["optimize", "tradelog", str(f)],
                 ["page", str(tmp_path / "p.html"), "--tradelog", str(f)]):
        with pytest.raises(SystemExit, match="locked exam years"):
            main([*argv, "--paths", "10"])
    main(["tradelog", str(f), "--paths", "10", "--exam"])
    captured = capsys.readouterr()
    assert "Scaling Plan" in captured.out and "WARNING: --exam" in captured.err


def test_rebill_days_must_be_positive():
    with pytest.raises(ValueError, match="rebill_every"):
        R.make_config(rebill_every=0)
    with pytest.raises(SystemExit):
        main(["numbers", *NUMBERS, "--paths", "10", "--rebill-days", "0"])
