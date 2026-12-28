"""Day-by-day simulation of a Topstep 50K career: Trading Combine (with resets and rebills), then
the Express Funded Account (XFA) up to a number of payouts.

Plain scalar Python, one path at a time, fully seeded. Rules come from rules.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .inputs import DayStream, TradeLogInput, mini_equivalents
from .rules import (ASSUMPTIONS, GATE_MAX_FUNDED_BREACH, GATE_MIN_LOG_DAYS, GATE_MIN_PASS, CombineRules, Config,
                    Controls, Fees, XfaRules, max_contracts_for)

INF = math.inf


# ---------------------------------------------------------------------------------------------
# One session's trades (shared by the Combine and the XFA)
# ---------------------------------------------------------------------------------------------
def play_trades(trades, room: float, dll: float | None, controls: Controls, scale: float = 1.0):
    """Play one session's trades in order.

    room  = balance - MLL floor at the start of the session (how far equity can fall).
    scale = size multiplier (the XFA scaling plan cuts oversize days), 1.0 = as drawn.
    Returns (day_pnl, traded, mll_touched, dll_hit).
    """
    profit_stop, loss_stop = controls.profit_stop, controls.loss_stop
    dll_level = INF if dll is None else dll
    day, traded = 0.0, False
    for pnl, mae in trades:
        # 1. the trader's own stops, checked before each new trade
        if profit_stop is not None and day >= profit_stop:
            break
        if loss_stop is not None and day <= -loss_stop:
            break
        if scale != 1.0:
            pnl, mae = pnl * scale, mae * scale
        traded = True
        # 2. worst open P&L against the nearer of the two limits (ties count as an MLL touch)
        head_mll = room + day
        head_dll = dll_level + day
        if mae <= -min(head_mll, head_dll):
            if head_mll <= head_dll:
                return -room, traded, True, False          # equity touched the floor
            return -dll_level, traded, False, True          # flattened at the DLL
        # 3. the trade closes
        day += pnl
        if day <= -dll_level:
            return -dll_level, traded, False, True
    return day, traded, False, False


# ---------------------------------------------------------------------------------------------
# Trading Combine
# ---------------------------------------------------------------------------------------------
@dataclass(slots=True)
class CombineState:
    balance: float
    floor: float
    max_eod: float
    best_day: float = 0.0           # largest end-of-day net P&L of a traded day (0 until > 0)
    trading_days: int = 0

    @classmethod
    def new(cls, rules: CombineRules) -> "CombineState":
        start = rules.start_balance
        return cls(balance=start, floor=start - rules.mll, max_eod=start)


@dataclass(slots=True)
class DayResult:
    pnl: float
    traded: bool
    failed: bool = False            # touched the MLL: the attempt is over
    dll_hit: bool = False           # flattened at the DLL (not a failure)
    passed: bool = False


# Topstep: "55% is a hard line. It is not rounded." Ratios are compared exactly; the tolerance only
# absorbs binary floating-point error (far below a cent) so an exact 55% / 40% day is allowed.
RATIO_EPS = 1e-9


def at_or_below_share(part: float, total: float, share: float) -> bool:
    """part <= share x total, robust to float rounding (no cent rounding)."""
    return part <= share * total + RATIO_EPS * max(1.0, abs(total))


def effective_target(best_day: float, rules: CombineRules) -> float:
    """Profit target after the consistency rule: max(target, best day / 55%). Not rounded."""
    if rules.consistency is None:
        return rules.profit_target
    return max(rules.profit_target, best_day / rules.consistency)


def new_floor(floor: float, max_eod: float, mll: float, lock_at: float | None) -> float:
    """Trailing end-of-day floor: max EOD - MLL, capped at the lock level, never moving down."""
    trail = max_eod - mll
    if lock_at is not None:
        trail = min(trail, lock_at)
    return max(floor, trail)


def simulate_combine_day(trades, state: CombineState, rules: CombineRules,
                         controls: Controls = Controls()) -> DayResult:
    """Play one Combine session and close the day (updates `state` in place)."""
    pnl, traded, failed, dll_hit = play_trades(trades, state.balance - state.floor, rules.dll, controls)
    state.balance += pnl
    if failed:
        return DayResult(pnl, traded, failed=True)
    if traded:
        state.trading_days += 1
        state.best_day = max(state.best_day, pnl)
    state.max_eod = max(state.max_eod, state.balance)
    if rules.trailing:
        state.floor = new_floor(state.floor, state.max_eod, rules.mll, rules.lock_at)
    profit = state.balance - rules.start_balance
    consistent = (rules.consistency is None
                  or at_or_below_share(state.best_day, profit, rules.consistency))
    passed = (profit >= rules.profit_target and consistent
              and state.trading_days >= rules.min_trading_days)
    return DayResult(pnl, traded, dll_hit=dll_hit, passed=passed)


def _as_stream(sampler, rng):
    return sampler if isinstance(sampler, DayStream) else DayStream(sampler, rng)


def run_career(sampler, rules: CombineRules, fees: Fees, controls: Controls = Controls(),
               rng: np.random.Generator | None = None, max_months: int | None = 12,
               max_spend: float | None = None, max_attempts: int | None = None) -> dict:
    """Buy a Combine, trade it, reset after each breach, until it passes or the trader gives up.

    Billing: the first month is paid at purchase; every `fees.rebill_every` sessions the
    subscription rebills (one more month paid, one Reset Credit banked). After a breach the
    account is reset before the next session with a banked credit if there is one, else a bought
    reset; either pushes the next rebill out a full period. Passing cancels the subscription and
    (Standard path) charges the activation fee. Give-up: after `max_months` x `rebill_every`
    sessions (elapsed time across resets, not months billed), when the next subscription or reset
    charge would exceed `max_spend` (the first month included), or after `max_attempts` attempts.
    The activation fee on a pass is not checked against `max_spend`: a trader who passed pays it.
    """
    days = _as_stream(sampler, rng)
    if max_spend is not None and fees.monthly > max_spend:
        # cannot afford the first month: never buys the Combine
        return {
            "passed": False, "days": 0, "trading_days": 0, "attempts": 0, "resets_bought": 0,
            "credits_used": 0, "months_billed": 0, "total_fees": 0.0,
            "first_attempt_passed": False, "first_attempt_busted": False, "gave_up": True,
        }
    state = CombineState.new(rules)
    total_fees, months, credits, since_bill = fees.monthly, 1, 0, 0
    attempts, resets_bought, credits_used = 1, 0, 0
    sessions, trading_days = 0, 0
    first = None                     # "pass" or "bust" for the first attempt
    passed = gave_up = False
    while True:
        # Give-up clock is elapsed time, not months billed: a trader who breaches and resets
        # more often than every rebill period is never rebilled, only charged for resets.
        if max_months is not None and sessions >= max_months * fees.rebill_every:
            gave_up = True
            break
        if since_bill >= fees.rebill_every:
            if max_spend is not None and total_fees + fees.monthly > max_spend:
                gave_up = True
                break
            total_fees += fees.monthly
            months += 1
            credits += 1
            since_bill = 0
        result = simulate_combine_day(days.next(), state, rules, controls)
        sessions += 1
        since_bill += 1
        trading_days += result.traded
        if result.passed:
            passed = True
            first = first or "pass"
            total_fees += fees.activation
            break
        if result.failed:
            first = first or "bust"
            if max_attempts is not None and attempts >= max_attempts:
                gave_up = True
                break
            if credits > 0:
                credits -= 1
                credits_used += 1
            else:
                if max_spend is not None and total_fees + fees.reset > max_spend:
                    gave_up = True
                    break
                total_fees += fees.reset
                resets_bought += 1
            attempts += 1
            state = CombineState.new(rules)
            since_bill = 0
    return {
        "passed": passed, "days": sessions, "trading_days": trading_days, "attempts": attempts,
        "resets_bought": resets_bought, "credits_used": credits_used, "months_billed": months,
        "total_fees": total_fees, "first_attempt_passed": first == "pass",
        "first_attempt_busted": first == "bust", "gave_up": gave_up,
    }


# ---------------------------------------------------------------------------------------------
# Express Funded Account
# ---------------------------------------------------------------------------------------------
@dataclass(slots=True)
class XfaState:
    balance: float
    floor: float
    max_eod: float
    paid: bool = False               # at least one payout taken: floor is $0 for good
    window_days: int = 0             # trading days in the current payout window
    window_wins: int = 0             # days with net P&L >= $150 in the window
    window_profit: float = 0.0
    window_best: float = 0.0         # largest single-day net profit in the window
    balance_after_payout: float = 0.0
    payouts: list = field(default_factory=list)

    @classmethod
    def new(cls, rules: XfaRules) -> "XfaState":
        start = rules.start_balance
        return cls(balance=start, floor=min(start - rules.mll, rules.lock_at), max_eod=start)

    def reset_window(self):
        self.window_days = self.window_wins = 0
        self.window_profit = self.window_best = 0.0


def payout_eligible(state: XfaState, rules: XfaRules) -> bool:
    """End-of-day eligibility for the chosen payout path."""
    if rules.payout_path == "standard":
        if state.window_wins < rules.standard_win_days:
            return False
        return not state.payouts or state.balance - state.balance_after_payout > 0
    if rules.payout_path == "consistency":
        if state.window_days < rules.consistency_days or state.window_profit <= 0:
            return False
        return at_or_below_share(state.window_best, state.window_profit, rules.consistency)
    raise ValueError(f"unknown payout path {rules.payout_path!r}")


def payout_amount(balance: float, rules: XfaRules) -> float:
    """50% of the balance up to the cap; 0 when that is below the $125 minimum."""
    amount = min(rules.payout_share * balance, rules.payout_cap)
    return amount if amount >= rules.min_payout else 0.0


def take_payout(state: XfaState, rules: XfaRules) -> tuple[float, float]:
    gross = payout_amount(state.balance, rules)
    paid_before = sum(g for g, _ in state.payouts)
    free = min(gross, max(0.0, rules.split_free_first - paid_before))
    net = free + rules.trader_split * (gross - free) - rules.payout_method_fee
    state.balance -= gross
    state.paid = True
    state.floor = 0.0                 # "MLL is set to $0 after your first Payout"
    state.balance_after_payout = state.balance
    state.reset_window()
    state.payouts.append((gross, net))
    return gross, net


def simulate_xfa_day(trades, state: XfaState, rules: XfaRules, controls: Controls = Controls(),
                     contracts: int = 1, count_in_window: bool = True):
    """Play one XFA session and close the day. Returns (pnl, traded, breached, dll_hit)."""
    allowed = max_contracts_for(state.balance, rules.scaling)   # set at the session start
    scale = min(1.0, allowed / contracts) if contracts > 0 else 1.0
    pnl, traded, breached, dll_hit = play_trades(trades, state.balance - state.floor, rules.dll,
                                                 controls, scale)
    state.balance += pnl
    if breached:
        return pnl, traded, True, dll_hit
    if count_in_window:
        if traded:
            state.window_days += 1
            state.window_best = max(state.window_best, pnl)
        state.window_profit += pnl
        if pnl >= rules.win_day:
            state.window_wins += 1
    if not state.paid:
        state.max_eod = max(state.max_eod, state.balance)
        state.floor = new_floor(state.floor, state.max_eod, rules.mll, rules.lock_at)
    return pnl, traded, False, dll_hit


def run_xfa(sampler, rules: XfaRules, rng: np.random.Generator | None = None,
            controls: Controls = Controls(), contracts: float = 1) -> dict:
    """Trade a fresh XFA until breach, `payout_goal` payouts, or `max_sessions` sessions.

    `contracts` is the size in mini equivalents (micros / 10). Payout timing (8284233): a day
    locks at 4:00 PM CT and the next trading day starts at 5:00 PM CT, so the trader requests on
    the eligible day d itself, after the lock. Day d is the request day (already counted in the
    old window) and the new window starts on day d+1. With `rules.request_next_session` the
    request is made at the start of d+1 instead and d+1 is left out of the new window.
    """
    days = _as_stream(sampler, rng)
    state = XfaState.new(rules)
    reactivations, b2f_fees = 0, 0.0
    before_first = before_second = False
    request_pending = request_day = False
    sessions, outcome = 0, "timeout"
    while True:
        if request_pending:
            take_payout(state, rules)
            request_pending, request_day = False, True
            if len(state.payouts) >= rules.payout_goal:
                outcome = "goal"
                break
        if sessions >= rules.max_sessions:
            break
        _, _, breached, _ = simulate_xfa_day(days.next(), state, rules, controls, contracts,
                                             count_in_window=not request_day)
        sessions += 1
        request_day = False
        if breached:
            if not state.payouts:
                before_first = True
            if len(state.payouts) < 2:
                before_second = True
            if rules.b2f and not state.payouts and reactivations < rules.b2f_max:
                reactivations += 1
                b2f_fees += rules.b2f_fee
                state = XfaState.new(rules)
                continue
            outcome = "breach"
            break
        if payout_eligible(state, rules) and payout_amount(state.balance, rules) > 0:
            if rules.request_next_session:
                request_pending = True
                continue
            take_payout(state, rules)          # same day, after the 4:00 PM CT lock
            if len(state.payouts) >= rules.payout_goal:
                outcome = "goal"
                break
    return {
        "outcome": outcome, "payouts": list(state.payouts), "days": sessions,
        "breached_before_first": before_first, "breached_before_second": before_second,
        "reactivations": reactivations, "b2f_fees": b2f_fees,
    }


# ---------------------------------------------------------------------------------------------
# Many paths
# ---------------------------------------------------------------------------------------------
def check_size(source, config: Config):
    size = mini_equivalents(source)
    if size > config.combine.max_contracts:
        unit = f"{source.contracts} micros = " if getattr(source, "micro", False) else ""
        raise ValueError(f"{unit}{size:g} minis is above the Combine limit of "
                         f"{config.combine.max_contracts} minis")


def run_paths(source, config: Config, n_paths: int, seed: int | None = 7,
              max_attempts: int | None = None) -> list[dict]:
    """One record per career: {'combine': run_career dict, 'xfa': run_xfa dict or None}.

    Each path has its own random stream (spawned from `seed`), so path i starts from the same days
    under every setting (common random numbers across optimizer rows). Within a path the streams
    can still drift apart once a setting changes how many days the path uses.
    """
    if not isinstance(n_paths, (int, np.integer)) or n_paths < 1:
        raise ValueError(f"n_paths must be a whole number >= 1, got {n_paths!r}")
    check_size(source, config)
    size = mini_equivalents(source)
    children = np.random.SeedSequence(seed).spawn(n_paths)
    records = []
    for child in children:
        days = DayStream(source, np.random.default_rng(child))
        career = run_career(days, config.combine, config.fees, config.controls,
                            max_months=config.max_months, max_spend=config.max_spend,
                            max_attempts=max_attempts)
        xfa = None
        if career["passed"] and config.run_xfa:
            xfa = run_xfa(days, config.xfa, controls=config.controls, contracts=size)
        records.append({"combine": career, "xfa": xfa})
    return records


def mc_error(p: float | None, n: int) -> float | None:
    """95% simulation error of a share p measured on n paths (+/-). It shows only the luck of the draw in the
    simulation, not how little a short trade log says about the strategy. Never zero: after n paths that all went the
    same way, up to 3 in n could still go the other way (the rule of three)."""
    return None if p is None or not n else max(1.96 * math.sqrt(max(0.0, p * (1 - p)) / n), min(1.0, 3 / n))


def _median(values):
    return float(np.median(values)) if len(values) else None


def summarize(records: list[dict], config: Config, source=None) -> dict:
    """source: the day input the records came from; a short trade log holds back a gate PASS."""
    n = len(records)
    careers = [r["combine"] for r in records]
    passed = [c for c in careers if c["passed"]]
    funded = [r["xfa"] for r in records if r["xfa"] is not None]
    p_pass = len(passed) / n
    combine_fees = [c["total_fees"] for c in careers]
    e_combine_fees = float(np.mean(combine_fees))
    s = {
        "n_paths": n,
        "p_pass": p_pass,
        "p_first_attempt_pass": sum(c["first_attempt_passed"] for c in careers) / n,
        "p_first_attempt_pass_err": mc_error(sum(c["first_attempt_passed"] for c in careers) / n, n),
        "p_first_attempt_bust": sum(c["first_attempt_busted"] for c in careers) / n,
        "p_gave_up": sum(c["gave_up"] for c in careers) / n,
        "mean_attempts": float(np.mean([c["attempts"] for c in careers])),
        "median_attempts": _median([c["attempts"] for c in careers]),
        "median_trading_days_to_pass": _median([c["trading_days"] for c in passed]),
        "median_sessions_to_pass": _median([c["days"] for c in passed]),
        "median_months_to_pass": _median([c["months_billed"] for c in passed]),
        "expected_combine_fees": e_combine_fees,
        "expected_cost_per_pass": e_combine_fees / p_pass if p_pass > 0 else None,
    }
    if config.run_xfa:
        nf = len(funded)
        payouts = [x["payouts"] for x in funded]
        net_per_funded = [sum(net for _, net in p) for p in payouts]
        b2f = [x["b2f_fees"] for x in funded]
        s.update({
            "n_funded": nf,
            "p_first_payout": (sum(1 for p in payouts if p) / nf) if nf else None,
            "p_breach_before_first_payout": (sum(x["breached_before_first"] for x in funded) / nf) if nf else None,
            "p_breach_before_second_payout": (sum(x["breached_before_second"] for x in funded) / nf) if nf else None,
            # neither breached nor paid twice when the horizon ended: nobody knows how these would have finished
            "p_open_before_second_payout": (sum(x["outcome"] == "timeout" and len(x["payouts"]) < 2
                                                and not x["breached_before_second"] for x in funded) / nf) if nf else None,
            "mean_payouts": float(np.mean([len(p) for p in payouts])) if nf else None,
            "expected_net_payout_per_funded": float(np.mean(net_per_funded)) if nf else None,
            "expected_net_payout": sum(net_per_funded) / n,
            "expected_b2f_fees": sum(b2f) / n,
        })
        s["expected_all_fees"] = e_combine_fees + s["expected_b2f_fees"]
        s["net_ev"] = s["expected_net_payout"] - s["expected_all_fees"]
        if config.xfa.payout_goal < 2:
            # the XFA stops at the first payout, so a breach between payouts 1 and 2 can never
            # be seen: the funded-breach number cannot be measured on this horizon. A pass rate that is
            # already too low fails the gate all the same
            s["p_breach_before_second_payout"] = s["p_open_before_second_payout"] = None
            s["gate_pass"] = False if s["p_first_attempt_pass"] <= GATE_MIN_PASS else None
        else:
            breach, still_open = s["p_breach_before_second_payout"], s["p_open_before_second_payout"]
            if s["p_first_attempt_pass"] <= GATE_MIN_PASS or breach is None or breach >= GATE_MAX_FUNDED_BREACH:
                s["gate_pass"] = False
            else:        # an open account counts neither way: PASS only if the limit holds even if all of them breach
                s["gate_pass"] = True if breach + still_open < GATE_MAX_FUNDED_BREACH else None
        s["p_breach_before_second_payout_err"] = mc_error(s["p_breach_before_second_payout"], nf)
        if isinstance(source, TradeLogInput):
            traded = sum(1 for d in source.days if d)
            if traded < GATE_MIN_LOG_DAYS:
                s["short_log_days"] = traded
                if s["gate_pass"]:
                    s["gate_pass"] = None
    s["assumptions"] = list(ASSUMPTIONS)
    if source is not None and hasattr(source, "describe"):
        s["input"] = source.describe()
    return s


def simulate(source, config: Config | None = None, n_paths: int = 20_000, seed: int | None = 7,
             max_attempts: int | None = None) -> dict:
    """Run `n_paths` careers and return the summary dict. Same seed -> identical summary."""
    config = config or Config()
    summary = summarize(run_paths(source, config, n_paths, seed, max_attempts), config, source)
    summary["seed"] = seed
    return summary
