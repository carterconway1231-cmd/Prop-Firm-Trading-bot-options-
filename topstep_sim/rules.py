"""Every Topstep number the simulator uses, with the rule file it comes from.

Rule copies live in docs/topstep-rules-2026-12-18/ (fetched 2026-12-18). The build spec is
docs/topstep-50k-spec.md. All values are defaults: each one is a dataclass field you can change.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

RULES_DIR = "docs/topstep-rules-2026-12-18"

# ---------------------------------------------------------------------------------------------
# Trading Combine 50K
# ---------------------------------------------------------------------------------------------
# 8284197-trading-combine-parameters.txt: starting balance, profit target, MLL, position size,
# DLL, minimum trading days, "no time limit".
COMBINE_START_BALANCE = 50_000.0
COMBINE_PROFIT_TARGET = 3_000.0
COMBINE_MLL = 2_000.0                 # trails EOD balance, locks at the starting balance
COMBINE_MAX_MINIS = 5                 # 5 mini / 50 micro (10:1)
COMBINE_MIN_TRADING_DAYS = 2
DAILY_LOSS_LIMIT = 1_000.0            # optional, chosen at purchase, carries into the XFA
# 8284208-consistency-at-topstep.txt: "best single day must stay at or below 55% of your Profit
# Target"; "55% is a hard line. It is not rounded"; "Best Day / 0.55 = Total Profit Needed".
COMBINE_CONSISTENCY = 0.55

# ---------------------------------------------------------------------------------------------
# Subscription, resets, activation, Back2Funded
# ---------------------------------------------------------------------------------------------
# 14289835-topstep-pricing-and-payment-questions.txt: 50K Standard $49/month, NAF $95/month;
# resets $49 / $95; activation Standard $149 once per XFA, NAF $0; reactivation $599.
STANDARD_MONTHLY = 49.0
STANDARD_RESET = 49.0
STANDARD_ACTIVATION = 149.0
# 14289835-...: the Responsible Trading Advantage also covers "Express Funded Account Activations"
# when a DLL is added at purchase, but the table lists no amount for it. ASSUMPTION (flagged):
# $0 off until the amount is confirmed; change this parameter when it is.
STANDARD_DLL_ACTIVATION = 149.0
NAF_MONTHLY = 95.0
NAF_RESET = 95.0
NAF_ACTIVATION = 0.0
# 14289835-...: "Responsible Trading Advantage ... $10 off -> 50K" for NAF Combines with a DLL;
# pricing.txt shows the 50K NAF at $85 / $95 (DLL on / off).
NAF_DLL_MONTHLY = 85.0
# ASSUMPTION (flagged): the NAF reset with a DLL is also $85. pricing.txt shows the 100K reset at
# its discounted monthly price ($129); the 50K reset with DLL is not shown.
NAF_DLL_RESET = 85.0
# 12060405-back2funded-rules-guidelines-and-how-it-works.txt: $599 for a 50K XFA, $50 off with a
# DLL, up to 2 reactivations, only if the XFA was lost before its first payout.
B2F_FEE = 599.0
B2F_DLL_DISCOUNT = 50.0
B2F_MAX_REACTIVATIONS = 2
# 8284121-trading-combine-subscriptions.txt / 8284128-what-is-a-reset.txt: rebill every 30
# calendar days, each rebill adds one Reset Credit, a reset pushes the rebill out 30 days.
# Model: 30 calendar days ~ 21 trading sessions.
REBILL_EVERY_SESSIONS = 21
# 8284128-what-is-a-reset.txt: "Limit: 2 Resets per account each day". The model resets at most
# once a day (after a breach, before the next session), so this is never binding.
MAX_RESETS_PER_DAY = 2

# 8284213-topstepx-commissions-and-fees.txt: round turn per contract on TopstepX.
COMMISSION_ES = 3.78
COMMISSION_MES = 1.22
# 8284223-what-is-the-scaling-plan.txt / 8284197: "1 Mini = 10 Micro contracts"; every contract
# limit (Combine 5 minis, XFA scaling) is in mini equivalents.
MICROS_PER_MINI = 10

# ---------------------------------------------------------------------------------------------
# Express Funded Account (XFA) 50K
# ---------------------------------------------------------------------------------------------
# 8284215-express-funded-account-parameters.txt: balance starts at $0; Standard path 5 winning
# days of $150+; Consistency path 3 trading days and 40%; 90/10 split.
XFA_START_BALANCE = 0.0
XFA_WIN_DAY = 150.0
XFA_STANDARD_WIN_DAYS = 5
XFA_CONSISTENCY_DAYS = 3
XFA_CONSISTENCY = 0.40               # 8284208-consistency-at-topstep.txt: "not rounded"
# 8284233-topstep-payout-policy.txt: minimum $125, 90/10 split, 50% of balance up to the cap;
# 50K caps Standard $2,000 / Consistency $3,000, doubled when the DLL was added at Combine
# purchase ($4,000 / $6,000, limited-time offer from 2 Jun 2026). Aeropay / prop-to-brokerage
# have no Topstep fee (ACH $30).
XFA_MLL = 2_000.0
PAYOUT_MIN = 125.0
PAYOUT_SHARE_OF_BALANCE = 0.50
TRADER_SPLIT = 0.90
# 8284233-...: "traders who joined the new Topstep dashboard before January 12, 2026: You receive
# 100% of your first $10,000 in lifetime profits." Default 0 = 90/10 from the first dollar
# (joined on or after 12 Jan 2026). Set to 10_000 for the older case (tracked per XFA path).
SPLIT_FREE_FIRST = 0.0
PAYOUT_CAP_STANDARD = 2_000.0
PAYOUT_CAP_CONSISTENCY = 3_000.0
PAYOUT_CAP_DLL_MULTIPLIER = 2.0
PAYOUT_METHOD_FEE = 0.0
# 8284223-what-is-the-scaling-plan.txt + its table image 8284223-scaling-plan-table.png (fetched 2026-12-18):
# 50K: "Below $1,500" 2 lots; "$1,500 - $2,000" 3 lots; "Above $2,000" 5 lots. Max contracts by balance at the
# start of the session. (balance from, max minis); exactly $2,000 stays at 3 ("Above $2,000" is strict).
XFA_SCALING_50K = ((-math.inf, 2), (1_500.0, 3), (math.nextafter(2_000.0, math.inf), 5))

# Spec defaults for the model horizon (not Topstep rules).
XFA_PAYOUT_GOAL = 3
XFA_MAX_SESSIONS = 252
CAREER_MAX_MONTHS = 12

# Carter's gate (Manager/Prop-firm gate 2026-12-07.md, rule 5): "more than 70% of paths pass the eval, and fewer
# than 30% breach before the second payout". "Pass the eval" is read as passing on ONE attempt (no resets), as the
# 12 Dec Topstep study measured it: with unlimited resets almost any positive edge passes eventually.
TRADING_DAY_START_HOUR = 17    # 5 PM CT starts the next trading day (8284197-trading-combine-parameters.txt)
GATE_MIN_PASS = 0.70
GATE_MAX_FUNDED_BREACH = 0.30
GATE_MIN_LOG_DAYS = 100    # a trade log with fewer traded days can FAIL the gate but never PASS it

ASSUMPTIONS = (
    "XFA Scaling Plan (Topstep table image, fetched 2026-12-18): balance below $1,500 -> 2 minis; "
    "$1,500-$2,000 -> 3; above $2,000 -> 5. Exactly $1,500 is read as 3 and exactly $2,000 as 3.",
    "NAF reset price with the DLL is assumed to be $85 (the discounted monthly price); only the "
    "$85/$95 monthly price is shown for 50K.",
    "XFA MLL is assumed to trail end-of-day balance like the Combine (floor = min(max EOD - $2,000, "
    "$0)) and lock at $0; after the first payout it is $0 permanently.",
    "Rebill every 30 calendar days is modelled as every 21 trading sessions; holidays are ignored.",
    "Doubled XFA payout caps with the DLL are a limited-time offer (since 2 Jun 2026).",
    "Standard-path XFA activation is charged in full ($149) with the DLL: Topstep lists a Responsible "
    "Trading Advantage for XFA activations but shows no amount for it, so it is modelled as $0 off.",
    "Payout split is 90/10 from the first dollar: assumes the trader joined the Topstep dashboard on or "
    "after 12 Jan 2026 (earlier joiners keep 100% of their first $10,000).",
    "Contract counts are minis unless --micro is given (10 micros = 1 mini for the Combine limit and "
    "the XFA scaling plan).",
    "XFA payout request is made on the eligible day itself, after the 4:00 PM CT lock and before the "
    "5:00 PM CT rollover, so that day is the request day and the new window starts the next session.",
    "Intraday order: a trade's worst open P&L (MAE) happens before its close; if both the DLL and the "
    "MLL are reached, the nearer one is hit first and ties count as an MLL touch.",
    "Trade-log times without a zone are read as Chicago time. A trade at or after 5:00 PM CT counts for the next "
    "weekday's trading day; holidays are ignored.",
)


@dataclass(frozen=True)
class CombineRules:
    start_balance: float = COMBINE_START_BALANCE
    profit_target: float = COMBINE_PROFIT_TARGET
    mll: float = COMBINE_MLL
    trailing: bool = True                 # False = static floor at start - mll (test use)
    lock_at: float | None = COMBINE_START_BALANCE
    consistency: float | None = COMBINE_CONSISTENCY   # None switches the consistency target off
    min_trading_days: int = COMBINE_MIN_TRADING_DAYS
    dll: float | None = DAILY_LOSS_LIMIT  # None = no DLL
    max_contracts: int = COMBINE_MAX_MINIS


@dataclass(frozen=True)
class Fees:
    path: str                             # "naf" or "standard"
    monthly: float
    reset: float
    activation: float
    b2f: float
    rebill_every: int = REBILL_EVERY_SESSIONS
    payout_method_fee: float = PAYOUT_METHOD_FEE


def fees_for(path: str = "naf", dll: bool = True) -> Fees:
    if path == "standard":
        return Fees("standard", STANDARD_MONTHLY, STANDARD_RESET,
                    STANDARD_DLL_ACTIVATION if dll else STANDARD_ACTIVATION,
                    B2F_FEE - (B2F_DLL_DISCOUNT if dll else 0.0))
    if path == "naf":
        return Fees("naf", NAF_DLL_MONTHLY if dll else NAF_MONTHLY,
                    NAF_DLL_RESET if dll else NAF_RESET, NAF_ACTIVATION,
                    B2F_FEE - (B2F_DLL_DISCOUNT if dll else 0.0))
    raise ValueError(f"unknown path {path!r}: use 'naf' or 'standard'")


@dataclass(frozen=True)
class XfaRules:
    payout_path: str = "standard"         # "standard" or "consistency"
    start_balance: float = XFA_START_BALANCE
    mll: float = XFA_MLL
    lock_at: float = 0.0
    dll: float | None = DAILY_LOSS_LIMIT
    scaling: tuple = XFA_SCALING_50K
    win_day: float = XFA_WIN_DAY
    standard_win_days: int = XFA_STANDARD_WIN_DAYS
    consistency_days: int = XFA_CONSISTENCY_DAYS
    consistency: float = XFA_CONSISTENCY
    payout_cap: float = PAYOUT_CAP_STANDARD
    payout_share: float = PAYOUT_SHARE_OF_BALANCE
    min_payout: float = PAYOUT_MIN
    trader_split: float = TRADER_SPLIT
    split_free_first: float = SPLIT_FREE_FIRST   # gross payouts paid at 100% before the split
    payout_method_fee: float = PAYOUT_METHOD_FEE
    b2f: bool = False                     # Back2Funded reactivations, default off
    b2f_fee: float = B2F_FEE
    b2f_max: int = B2F_MAX_REACTIVATIONS
    payout_goal: int = XFA_PAYOUT_GOAL
    max_sessions: int = XFA_MAX_SESSIONS
    # True = conservative timing: request at the start of the next session, which then becomes
    # the request day and is left out of the new window (costs one session per payout cycle).
    request_next_session: bool = False

    def __post_init__(self):
        if self.payout_goal < 1:
            raise ValueError("payout_goal must be >= 1")


def payout_cap(payout_path: str, dll: bool) -> float:
    base = {"standard": PAYOUT_CAP_STANDARD, "consistency": PAYOUT_CAP_CONSISTENCY}[payout_path]
    return base * (PAYOUT_CAP_DLL_MULTIPLIER if dll else 1.0)


def max_contracts_for(balance: float, scaling) -> int:
    allowed = scaling[0][1]
    for start, minis in scaling:
        if balance >= start:
            allowed = minis
    return allowed


@dataclass(frozen=True)
class Controls:
    """The trader's own daily stops (checked before each new trade). None = off."""
    profit_stop: float | None = None
    loss_stop: float | None = None


@dataclass(frozen=True)
class Config:
    combine: CombineRules = field(default_factory=CombineRules)
    fees: Fees = field(default_factory=fees_for)
    # Defaults come from make_config() so fees, caps and Back2Funded price agree (NAF + DLL).
    xfa: XfaRules = field(default_factory=lambda: make_config().xfa)
    controls: Controls = field(default_factory=Controls)
    max_months: int | None = CAREER_MAX_MONTHS
    max_spend: float | None = None
    run_xfa: bool = True

    def with_controls(self, profit_stop=None, loss_stop=None) -> "Config":
        return replace(self, controls=Controls(profit_stop, loss_stop))


def make_config(path: str = "naf", dll: bool = True, xfa_path: str = "standard", b2f: bool = False,
                profit_stop: float | None = None, loss_stop: float | None = None,
                max_months: int | None = CAREER_MAX_MONTHS, max_spend: float | None = None,
                payout_goal: int = XFA_PAYOUT_GOAL, xfa_max_sessions: int = XFA_MAX_SESSIONS,
                rebill_every: int = REBILL_EVERY_SESSIONS, run_xfa: bool = True) -> Config:
    """Build a consistent Config: the DLL choice changes prices, payout caps and both accounts."""
    if rebill_every < 1:
        raise ValueError(f"rebill_every must be >= 1 session, got {rebill_every}")
    dll_value = DAILY_LOSS_LIMIT if dll else None
    fees = replace(fees_for(path, dll), rebill_every=rebill_every)
    return Config(
        combine=CombineRules(dll=dll_value),
        fees=fees,
        xfa=XfaRules(payout_path=xfa_path, dll=dll_value, payout_cap=payout_cap(xfa_path, dll),
                     b2f=b2f, b2f_fee=fees.b2f, payout_goal=payout_goal,
                     max_sessions=xfa_max_sessions, payout_method_fee=fees.payout_method_fee),
        controls=Controls(profit_stop, loss_stop),
        max_months=max_months, max_spend=max_spend, run_xfa=run_xfa,
    )
