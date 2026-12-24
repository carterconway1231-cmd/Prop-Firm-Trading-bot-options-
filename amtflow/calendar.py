"""Exchange sessions for US equity-index futures research (NYSE regular hours), 2015 onward.

Rules, not a downloaded table: NYSE full closures and 1 p.m. early closes. Contract roll: quarterly expiry on
the 3rd Friday; the front contract is assumed to change on the Monday of expiry week, and the baseline still
requires both sessions to name the SAME dated contract in the data itself.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}
SPECIAL = {date(2018, 12, 5), date(2025, 1, 9)}     # national days of mourning


def _nth(y: int, m: int, wd: int, n: int) -> date:
    d = date(y, m, 1)
    return d + timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))


def _easter(y: int) -> date:
    a, (b, c) = y % 19, divmod(y, 100)
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    mo, da = divmod(h + m - 7 * n + 114, 31)
    return date(y, mo, da + 1)


def _observed(d: date) -> date:
    return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d


@cache
def holidays(y: int) -> frozenset[date]:
    may31 = date(y, 5, 31)
    out = {_nth(y, 1, 0, 3), _nth(y, 2, 0, 3), _easter(y) - timedelta(days=2),
           may31 - timedelta(days=may31.weekday()), _observed(date(y, 7, 4)), _nth(y, 9, 0, 1),
           _nth(y, 11, 3, 4), _observed(date(y, 12, 25))}
    if date(y, 1, 1).weekday() != 5:                # a Saturday New Year is not moved to Friday
        out.add(_observed(date(y, 1, 1)))
    if y >= 2022:
        out.add(_observed(date(y, 6, 19)))
    return frozenset(out | {d for d in SPECIAL if d.year == y})


def is_session(d: date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def is_early_close(d: date) -> bool:
    """1 p.m. ET closes: day after Thanksgiving, Dec 24, and July 3 (Mon-Thu, when it is a session)."""
    if not is_session(d):
        return False
    return (d == _nth(d.year, 11, 3, 4) + timedelta(days=1) or (d.month, d.day) == (12, 24)
            or ((d.month, d.day) == (7, 3) and d.weekday() < 4))


def step(d: date, n: int) -> date:
    """The next (n=1) or previous (n=-1) exchange session."""
    d += timedelta(days=n)
    while not is_session(d):
        d += timedelta(days=n)
    return d


def sessions(a: date, b: date) -> list[date]:
    """Every exchange session from a to b, both included."""
    return [d for i in range((b - a).days + 1) if is_session(d := a + timedelta(days=i))]


def expiry(y: int, m: int) -> date:
    return _nth(y, m, 4, 3)


def front_contract(root: str, d: date) -> str:
    """Expected front contract. The data must confirm it (highest volume)."""
    y = d.year
    for _ in range(2):
        for m in (3, 6, 9, 12):
            if d < expiry(y, m) - timedelta(days=4):
                return f"{root}{CODES[m]}{y % 10}"
        y += 1
    raise AssertionError


def near_roll(d: date) -> bool:
    """True from the Monday before expiry week to expiry Friday."""
    if d.month not in CODES:
        return False
    e = expiry(d.year, d.month)
    return e - timedelta(days=11) <= d <= e


def baseline_eligible(d: date) -> tuple[bool, str]:
    """Can `d` be a baseline trading day? The immediately preceding session must itself be complete."""
    if not is_session(d):
        return False, "exchange closed"
    if is_early_close(d):
        return False, "shortened session"
    p = step(d, -1)
    if is_early_close(p):
        return False, f"previous session {p} was shortened"
    if front_contract("NQ", d) != front_contract("NQ", p):
        return False, "contract roll between sessions"
    return True, "ok"


def next_eligible(d: date) -> date:
    while not baseline_eligible(d)[0]:
        d += timedelta(days=1)
    return d


def ns(d: date, hhmm: str) -> int:
    """New York wall time -> UTC epoch nanoseconds."""
    h, m = map(int, hhmm.split(":"))
    return int(datetime.combine(d, time(h, m), NY).timestamp()) * 1_000_000_000


def day_of(ts: int) -> date:
    """UTC epoch nanoseconds -> New York date."""
    return datetime.fromtimestamp(ts // 1_000_000_000, NY).date()


def status(now: datetime) -> dict:
    now = now.astimezone(NY)
    d = now.date()
    close = "13:00" if is_early_close(d) else "16:00"
    opened = is_session(d) and time(9, 30) <= now.time() < time(*map(int, close.split(":")))
    return {"new_york": now.isoformat(timespec="seconds"), "session_today": is_session(d),
            "early_close": is_early_close(d), "regular_hours_open": opened,
            "front_contract": front_contract("NQ", d), "today_eligible": baseline_eligible(d),
            "last_session": str(step(d + timedelta(days=1), -1) if now.time() >= time(16) else step(d, -1)),
            "next_eligible": str(next_eligible(d))}
