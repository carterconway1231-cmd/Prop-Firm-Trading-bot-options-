"""The autonomous loop must do exactly what the backtest says, whatever the exchange or a crash throws at it."""
import copy
import dataclasses
import json
from datetime import date

import numpy as np
import pytest

from amtflow import __main__ as cli
from amtflow import backtest, config, profile, synthetic
from amtflow import calendar as cal
from amtflow.execution.adapters import PaperExchange
from amtflow.execution.autopilot import Autopilot, replay, run_day
from amtflow.execution.journal import Journal
from amtflow.execution.oms import OrderManager
from amtflow.profile import Levels
from amtflow.risk import AccountLimits, RiskEngine
from amtflow.tape import DataError, LockedDataError, Tape

CFG, NQ, S = config.load(), config.instrument("NQ"), 10**9
HUGE = AccountLimits(max_loss_per_trade=1e9, max_daily_loss=1e9, max_contracts=1, starting_balance=1e9, trailing_drawdown=1e9,
                     drawdown_locks_at=None, max_consecutive_losses=10**9)       # so that only the baseline day limits bind


@pytest.fixture(scope="module")
def days():
    d = synthetic.days(6, seed=61, per_second=2, pull=0.0006)
    rng = np.random.default_rng(4)
    for t in d:
        t.q_ask = t.q_ask + (rng.random(len(t.q_ts)) < .03) * 6                 # some spreads too wide to trade
    return d


def machine(path, ex, limits=HUGE, heartbeat=60):
    return OrderManager(RiskEngine(limits), Journal(path), ex, symbol="NQH3", ins=NQ, heartbeat_s=heartbeat)


def loop(path, prev, cur, setup, variation, crashes=(), cfg=CFG, limits=HUGE, heartbeat=60):
    """Runs the day; at every crash time everything except the exchange and the files is thrown away and rebuilt."""
    ex, lv, start = PaperExchange(cfg, NQ), profile.levels(prev), 0
    logs = []
    for stop in (*crashes, 1 << 62):
        pilot = Autopilot(cur.day, lv, cfg, NQ, machine(path, ex, limits, heartbeat), setup, variation)
        n = int(np.searchsorted(cur.t_ts, start, side="right"))
        k = int(np.searchsorted(cur.q_ts, start, side="right")) - 1
        pilot.catch_up(zip(cur.t_ts[:n].tolist(), cur.t_px[:n].tolist(), cur.t_sz[:n].tolist(), cur.t_side[:n].tolist()),
                       cur.q_ts[:k + 1].tolist())
        if k >= 0:
            pilot.on_quote(int(cur.q_ts[k]), int(cur.q_bid[k]), int(cur.q_ask[k]))   # a feed starts with a snapshot
        replay(cur, pilot, ex, start, stop)
        logs += pilot.log
        start = stop
    return ex, pilot, logs


def rows(ex):
    return [(o["entry_ts"], o["side"], o["entry"], o["stop"], o["target"], o["exit_ts"], o["exit"], o["reason"], round(o["pnl"], 6))
            for o in ex.done.values()]


def wanted(prev, cur, setup, variation, cfg=CFG):
    r = backtest.run_day(cur, profile.levels(prev), cfg, NQ)
    name = {"time": "exit", "session end": "exit"}
    return ([(t.entry_ts, t.side, t.entry, t.stop, t.target, t.exit_ts, t.exit, name.get(t.exit_reason, t.exit_reason), round(t.net, 6))
             for t in r["trades"] if (t.setup, t.variation) == (setup, variation)],
            {k[2]: n for k, n in r["skips"].items() if k[:2] == (setup, variation)})


@pytest.mark.parametrize("setup,variation", [("B", "price"), ("B", "reward"), ("A", "price"), ("C", "price"), ("C", "exhaustion")])
def test_loop_equals_backtest(days, tmp_path, setup, variation):
    n, skipped = 0, {}
    for prev, cur in zip(days, days[1:]):
        ex, pilot, log = loop(tmp_path / f"{cur.day}", prev, cur, setup, variation)
        trades, skips = wanted(prev, cur, setup, variation)
        assert rows(ex) == trades
        assert pilot.m.state == "FLAT" and pilot.m.day_over and pilot.m.risk.st.entries == len(trades) == len(ex.sent)
        assert pilot.m.risk.st.day_pnl == pytest.approx(sum(t[-1] for t in trades))
        assert len(log) == len(trades) + sum(skips.values()) and sum(r == "sent" for _, r in log) == len(trades)
        n += len(trades)
        for k, v in skips.items():
            skipped[k] = skipped.get(k, 0) + v
    assert n >= 5, (n, skipped)


def test_loop_equals_backtest_on_rough_tapes(tmp_path):
    """Jumps, late quotes and many prints at one instant, where stop fills differ most."""
    d, n, stops = synthetic.days(5, seed=71, per_second=2, pull=0.004, rough=True), 0, 0
    for prev, cur in zip(d, d[1:]):
        for setup in "BC":
            ex, *_ = loop(tmp_path / f"{cur.day}{setup}", prev, cur, setup, "price")
            trades, _ = wanted(prev, cur, setup, "price")
            assert rows(ex) == trades
            n += len(trades)
            stops += sum(t[1] * (t[3] - t[5 + 1]) > 1 for t in trades if t[7] == "stop")      # worse than stop and slippage
    assert n >= 5 and stops


@pytest.mark.parametrize("name", ["full_rotation", "stop_fixed_40", "time_exit_15", "intrabar", "developing_60", "intrabar, 15 minutes"])
def test_loop_equals_backtest_for_other_brackets(days, tmp_path, name):
    cfg, n = config.load(config.DIR / "experiments" / f"{name.split(',')[0]}.toml"), 0
    if "," in name:                                            # entries inside the minute, so exits inside the minute too
        cfg["exits"] |= {"time_exit_minutes": 15, "stop_mode": "fixed", "stop_fixed_ticks": 60}
    for prev, cur in zip(days[:4], days[1:4]):
        ex, *_ = loop(tmp_path / f"{cur.day}", prev, cur, "B", "price", cfg=cfg)
        trades, _ = wanted(prev, cur, "B", "price", cfg)
        assert rows(ex) == trades
        n += len(trades)
    assert n


@pytest.mark.parametrize("minutes,reason", [(15, "time"), (600, "session end")])
def test_the_clock_closes_trades(days, tmp_path, minutes, reason):
    """Stops and targets far away, so that only the time limit or 15:55 can end a trade."""
    cfg, n = config.load(), 0
    cfg["exits"] |= {"stop_mode": "fixed", "stop_fixed_ticks": 2000, "target_mode": "r", "time_exit_minutes": minutes}
    for prev, cur in zip(days[:4], days[1:4]):
        ex, pilot, _ = loop(tmp_path / f"{cur.day}", prev, cur, "B", "price", cfg=cfg)
        trades, _ = wanted(prev, cur, "B", "price", cfg)
        assert rows(ex) == trades and {t[7] for t in trades} <= {"exit"} and pilot.m.state == "FLAT"
        flat = cal.ns(cur.day, "15:55")
        assert all(t[5] == min(t[0] + minutes * 60 * S, flat) + S // 10 for t in trades)
        n += len(trades)
    assert n >= 2


@pytest.mark.parametrize("heartbeat", [60, 2])
def test_crashes_change_nothing(days, tmp_path, heartbeat):
    """Ten restarts a day, some with a trade open, some with an order in flight. With 2 seconds, as in real use, the tapes hold about 30 silences a day."""
    open_at_crash, why = 0, set()
    if heartbeat == 2:
        days = synthetic.days(5, seed=61, per_second=4, pull=0.0006)
    for i, (prev, cur) in enumerate(zip(days, days[1:])):
        whole, calm, log = loop(tmp_path / f"a{i}", prev, cur, "B", "price", heartbeat=heartbeat)
        why |= {r for _, r in log}
        o = cal.ns(cur.day, "09:30")
        rng = np.random.default_rng(i)
        at = [o + int(x) * S + 500_000_000 for x in rng.integers(60, 23_000, 8)]
        at += [r[0] - 50_000_000 for r in rows(whole)[:1]] + [r[5] - S for r in rows(whole)[:1]]    # in flight; just before the exit
        at = sorted(set(at))
        broken, pilot, _ = loop(tmp_path / f"b{i}", prev, cur, "B", "price", at, heartbeat=heartbeat)
        assert rows(broken) == rows(whole) and len(set(broken.sent)) == len(broken.sent)
        assert (pilot.m.state, pilot.m.risk.st.killed) == (calm.m.state, calm.m.risk.st.killed)
        assert pilot.m.risk.st.day_pnl == pytest.approx(sum(r[-1] for r in rows(whole)))
        open_at_crash += sum(r[0] < c < r[5] for r in rows(whole) for c in at)
    assert open_at_crash >= 3 and ("the feed was silent, so this signal may be wrong" in why) == (heartbeat == 2)


def test_risk_engine_has_the_last_word(days, tmp_path):
    small = AccountLimits(max_loss_per_trade=20, max_daily_loss=400, max_contracts=5, starting_balance=50_000,
                          trailing_drawdown=2_000, drawdown_locks_at=50_000)
    big = AccountLimits(max_loss_per_trade=3_000, max_daily_loss=6_000, max_contracts=90, starting_balance=50_000,
                        trailing_drawdown=9_000, drawdown_locks_at=50_000)      # test numbers, chosen to give many contracts
    prev, cur = days[:2]
    ex, _, log = loop(tmp_path / "s", prev, cur, "B", "price", limits=small)
    assert not ex.sent and any(r == "risk budget cannot support one contract" for _, r in log)
    ex, pilot, _ = loop(tmp_path / "b", prev, cur, "B", "price", limits=big)
    first = next(iter(ex.done.values()))
    risk = next(t.risk_ticks for t in backtest.run_day(cur, profile.levels(prev), CFG, NQ)["trades"] if t.entry_ts == first["entry_ts"])
    stressed = lambda gap: (risk + 1 + gap) * 5 + 3.78                          # stop slippage 1, gap allowance, fees
    assert first["qty"] == int(3_000 // stressed(4)) < int(3_000 // stressed(0)) < 90
    assert pilot.m.risk.st.balance == pytest.approx(50_000 + sum(o["pnl"] for o in ex.done.values()))


def held(tmp_path):
    """A loop with one trade open at the exchange."""
    ex = PaperExchange(CFG, NQ)
    m = machine(tmp_path / "j", ex, heartbeat=2)
    m.risk.hours = (0, 1 << 60)
    ex.events(100 * S, [(996, 997)], [])
    m.on_quote(100 * S, 996, 997)
    assert m.submit(100 * S, dict(decision_ts=1, setup="B", variation="price", side=-1, qty=1, stop=1004, target=950)) == ""
    return ex, m


def test_in_and_out_between_two_checks_is_still_counted(tmp_path):
    ex, m = held(tmp_path)
    ex.events(101 * S, [(1003, 1004)], [])
    m.reconcile(102 * S)                                       # flat again, nothing working: it looks as if nothing happened
    m.settle(102 * S)
    assert m.state == "FLAT" and m.risk.st.entries == m.risk.st.losses == 1 and m.risk.st.day_pnl == -(10 * 5 + 3.78)


@pytest.mark.parametrize("kind", ["exit", "closing", "halt"])
def test_crash_between_journal_and_close_still_closes(tmp_path, kind):
    ex, m = held(tmp_path)
    ex.events(101 * S, [(990, 991)], [])
    m.reconcile(101 * S)
    m._record(kind, 102 * S, why="x")                          # written down, then the process died before asking the exchange
    m2 = machine(tmp_path / "j", ex, heartbeat=2)
    assert ex.position("NQH3") == -1 and m2.state in ("CLOSING", "HALTED")
    ex.advance(110 * S)
    m2.reconcile(110 * S)
    ex.advance(111 * S)
    m2.settle(111 * S)
    assert ex.position("NQH3") == 0 and m2.active is None and m2.risk.st.day_pnl == (995 - 992) * 5 - 3.78
    assert m2.state == ("HALTED" if kind == "halt" else "FLAT") and m2.day_over == (kind == "closing")


def test_halt_before_the_entry_fills_books_nothing(tmp_path):
    ex, m = held(tmp_path)
    m.halt(100 * S + 1, "operator")
    ex.advance(200 * S)
    m.settle(200 * S)
    assert m.active is None and m.state == "HALTED" and m.risk.st.entries == 0 and m.risk.st.day_pnl == 0 and not ex.done


@pytest.mark.parametrize("side", [1, -1])
def test_paper_exchange_by_hand(side):
    """Long from 1001 (ask 1000 plus a tick), stop 990, target 1010; the short is its mirror. What one instant does to it:"""
    flip = lambda q: [(b, a) if side > 0 else (-a, -b) for b, a in q]

    def after(quotes=(), prints=()):
        ex = PaperExchange(CFG, NQ)
        ex.events(0, flip([(999, 1000)]), [])
        ex.bracket("a", "NQH3", side, 1, side * 990, side * 1010)
        ex.events(S, flip([(999, 1000)]), [])
        o = ex.done["a"]
        assert (o["entry_ts"], side * o["entry"]) == (S // 10, 1001) and "exit" not in o
        ex.events(2 * S, flip(quotes), [side * p for p in prints])
        return (o["reason"], side * o["exit"]) if "exit" in o else None
    assert after(prints=[991]) is None and after(prints=[990]) == ("stop", 989)
    assert after(prints=[990, 985]) == ("stop", 984)                              # the trade went lower than the quote says
    assert after([(990, 991)]) == ("stop", 989) and after([(984, 986)]) == ("stop", 983)
    assert after([(1010, 1011)]) is None and after([(1011, 1012)]) == ("target", 1010)
    assert after([(1011, 1012)], [990]) == ("stop", 989)                          # both in one instant
    ex = PaperExchange(CFG, NQ)                                                   # the market ran past the stop while the order was on its way
    ex.events(0, flip([(999, 1000)]), [])
    ex.bracket("a", "NQH3", side, 1, side * 990, side * 1010)
    ex.events(S // 20, flip([(987, 989)]), [])
    ex.advance(S)
    o = ex.done["a"]
    assert (o["reason"], o["entry_ts"], o["exit_ts"], side * o["entry"], side * o["exit"]) == ("stop", S // 10, S // 10, 990, 986)


def test_a_silent_feed_spoils_the_signal(tmp_path):
    """The real high of a minute, or its real close, may have printed while the connection was down. Such a minute is not used."""
    lv, o = Levels(950, 1000, 900, 1), cal.ns(date(2023, 1, 10), "09:30")

    def day(silent, quotes_go_on=False, cfg=CFG, at=300, px=None, restart=None, premarket=(), recorded=True):
        """A failed extension in the minute that starts `at` seconds after the open."""
        px = px or (lambda t: 980 if t < at else 1000 if t < at + 1 else 1003 if t < at + 30 else 996)
        ex, seen, alive = PaperExchange(cfg, NQ), [], []
        new = lambda n: Autopilot(date(2023, 1, 10), lv, cfg, NQ, machine(tmp_path / f"{len(list(tmp_path.iterdir()))}", ex, heartbeat=2), "B", "price")
        pilot = new(0)
        for t in premarket:
            pilot.on_quote(o + t * S, 979, 980)
            pilot.on_trade(o + t * S, 980, 1, -1)
        for t in np.arange(0, at + 61, .5):
            here, ts = not silent[0] < t < silent[1], o + int(t * S)
            if t == restart:
                pilot = new(1)
                pilot.catch_up(seen, alive if recorded else ())
            if here or quotes_go_on:
                alive.append(ts)
                ex.events(ts, [(px(t) - 1, px(t))], [px(t)])
                pilot.on_quote(ts, px(t) - 1, px(t))
                if here:
                    seen.append((ts, px(t), 1, -1))
                    pilot.on_trade(*seen[-1])
                pilot.on_timer(ts)
        return [r for _, r in pilot.log]
    refused = ["the feed was silent, so this signal may be wrong"]
    assert day((0, 0)) == ["sent"]
    assert day((320, 323)) == refused and day((320, 321.9)) == ["sent"]                     # more than a heartbeat
    assert day((60, 180)) == refused and day((60, 179.5)) == ["sent"]                       # fine again after two complete quiet minutes
    assert day((-1, 3), at=120) == refused and day((-1, 2), at=120) == ["sent"]             # a feed that only starts after the open
    assert day((-1, 180), True) == refused and day((-1, 179.5), True) == ["sent"]           # the same with only the trades late
    assert day((0, 0), at=120, premarket=(-400, -100)) == ["sent"]                          # a quiet premarket is normal
    assert day((358, 360.5)) == refused and day((358.5, 360.5)) == ["sent"]                 # over the end of the minute, and back in time to send
    assert day((357, 361)) == []                                                            # nobody knows yet that the minute is over
    for bad, fine in (((302, 317.5), (302, 317)), ((344.5, 361), (345, 361)), ((100, 180), (100, 179.5))):          # only the trades stop
        assert day(bad, True) == refused and day(fine, True) == ["sent"]
    for gap, quotes in (((320, 323), False), ((60, 180), False), ((60, 179.5), False), ((200, 204), True), ((100, 180), True), ((100, 179.5), True)):
        assert day(gap, quotes, restart=350) == day(gap, quotes)                            # a restart knows what was known before it
    assert day((118, 122), at=240, restart=290) == day((118, 122), at=240) == refused       # the minute of its return does not count
    assert day((200, 204), True, restart=290) == ["sent"]                                   # trades may pause for a moment ...
    assert day((200, 204), True, restart=290, recorded=False) == refused                    # ... but only recorded quotes prove that it was no silence
    fast = config.load(config.DIR / "experiments" / "intrabar.toml")
    assert day((60, 180), cfg=fast) == refused and day((60, 179.5), cfg=fast) == ["sent"]

    # An attempt in minute 3, a touch in minute 4, one quiet minute: minute 6 comes too early. Nor is it sent when nobody saw the attempt.
    early = lambda t: 980 if t < 123 or 190 <= t < 305 else 1000 if t < 126 or 180 <= t < 310 else 1003 if t < 150 or t < 330 and t > 300 else 1006 if t < 180 else 996
    for silent, log in (((0, 0), []), ((122, 170), refused)):
        assert day(silent, px=early) == day(silent, True, px=early) == day(silent, px=early, restart=200) == log
    later = lambda t: 980 if 180 <= t < 300 else early(t)                                   # without that touch the edge was quiet long enough
    assert day((0, 0), px=later) == day((122, 170), px=later) == day((122, 170), px=later, restart=290) == ["sent"]


def test_a_developing_profile_needs_the_whole_day(tmp_path):
    a, b = synthetic.days(2, seed=61, per_second=2, pull=0.0006)
    cfg = config.load(config.DIR / "experiments" / "developing_60.toml")

    def day(gap, since="09:40"):
        """Both feeds silent for `gap` seconds."""
        t, start = copy.copy(b), cal.ns(b.day, since)
        for ts, more in (("t_ts", ("t_px", "t_sz", "t_side")), ("q_ts", ("q_bid", "q_ask"))):
            keep = (getattr(t, ts) <= start) | (getattr(t, ts) > start + gap * S)
            for f in (*more, ts):
                setattr(t, f, getattr(t, f)[keep])
        ex = PaperExchange(cfg, NQ)
        pilot = Autopilot(t.day, profile.levels(a), cfg, NQ, machine(tmp_path / f"{gap}{since[-2:]}", ex, heartbeat=20), "B", "price")
        replay(t, pilot, ex)
        return {r for _, r in pilot.log}
    assert "sent" in day(10) and day(30) == day(90, "09:29") == {"the feed was silent, so this signal may be wrong"}


def test_a_trade_that_just_ended_does_not_block_the_next_signal(tmp_path):
    """The target fills between two ticks of the clock. The loop has to learn that before it looks at the new signal."""
    o, ex = cal.ns(date(2023, 1, 10), "09:30"), PaperExchange(CFG, NQ)
    pilot = Autopilot(date(2023, 1, 10), Levels(950, 1000, 900, 1), CFG, NQ, machine(tmp_path / "j", ex), "B", "price")
    px = lambda t: 980 if t % 180 < 120 else 1000 if t % 180 < 121 else 1003 if t % 180 < 150 else 996
    for t in np.arange(0, 359.6, .5):                          # the same failed extension twice: decided at 3 and at 6 minutes
        ts = o + int(t * S)
        ex.events(ts, [(px(t) - 1, px(t))], [px(t)])
        pilot.on_quote(ts, px(t) - 1, px(t))
        pilot.on_trade(ts, px(t), 1, -1)
        pilot.on_timer(ts)
    assert pilot.m.state == "OPEN"
    ex.events(o + 3599 * S // 10, [(947, 948)], [])
    pilot.on_timer(o + 360 * S)
    assert [r for _, r in pilot.log] == ["sent", "sent"] and pilot.m.state == "SENT"


def test_old_signals_and_unsupported_settings_are_refused(days, tmp_path):
    prev, cur = days[:2]
    pilot = Autopilot(cur.day, profile.levels(prev), CFG, NQ, machine(tmp_path / "o", PaperExchange(CFG, NQ)), "B", "price")
    o = next(o for o in backtest.run_day(cur, profile.levels(prev), CFG, NQ)["opportunities"] if o.signals["price"] and o.setup == "B")
    assert pilot._send(o, o.decision_ts + 3 * S) == "signal too old"
    assert pilot._send(dataclasses.replace(o, ambiguous=True), o.decision_ts) == "ambiguous"
    for name in ("candle_poc_entry", "delta_trail", "partial_1r", "breakeven_1r", "stop_volatility", "composite_5", "overnight"):
        with pytest.raises(ValueError):
            Autopilot(cur.day, profile.levels(prev), config.load(config.DIR / "experiments" / f"{name}.toml"), NQ, pilot.m)
    for setup, variation in (("D", "price"), ("b", "price"), ("B", "rewards")):             # a typo is not "no signals today"
        with pytest.raises(ValueError, match="unknown strategy"):
            Autopilot(cur.day, profile.levels(prev), CFG, NQ, pilot.m, setup, variation)
    with pytest.raises(ValueError, match="not made for ES"):
        Autopilot(cur.day, profile.levels(prev), CFG, config.instrument("ES"), pilot.m, "B", "large_trade")


def test_news_windows_and_sealed_days(tmp_path, looks):
    lim = AccountLimits(max_loss_per_trade=900, max_daily_loss=1800, max_contracts=1, starting_balance=50_000, trailing_drawdown=2_000)
    a, b = synthetic.days(2, seed=61, per_second=1)
    for bad in ("14:15-13:55", "01:55-01:55", "1:55-2:15", "15:55-16:30"):              # the third is 2 o'clock in the afternoon, typed wrongly
        with pytest.raises(ValueError, match="a news window must"):
            run_day(a, b, CFG, lim, tmp_path / "n", no_trade=[bad])
    a, b = synthetic.days(2, seed=61, first=date(2024, 6, 4), per_second=4)
    assert run_day(a, b, CFG, lim, tmp_path / "made-up")["config"] == "baseline"
    a.synthetic = b.synthetic = False
    with pytest.raises(DataError, match="sealed"):
        run_day(a, b, CFG, lim, tmp_path / "s")
    a.save(tmp_path / "a.npz"), b.save(tmp_path / "b.npz")
    (tmp_path / "l.toml").write_text("max_loss_per_trade=900\nmax_daily_loss=1800\nmax_contracts=1\nstarting_balance=50000\ntrailing_drawdown=2000\n")
    go = lambda *more: cli.main(["autopilot", str(tmp_path / "a.npz"), str(tmp_path / "b.npz"), "--limits", str(tmp_path / "l.toml"),
                                 "--journal", str(tmp_path / "c"), *more])
    with pytest.raises(DataError, match="sealed.*--final"):
        go()
    assert not looks.exists()
    assert go("--final") == 0 and json.loads(looks.read_text())["first"] == str(b.day)
    again = lambda tag, *who: run_day(a, b, CFG, lim, tmp_path / tag, *who, final=True)["earlier_looks"]
    assert again("d") == 0 and again("e", "C", "price") == 2                    # a repeat; then another strategy on the same day
    b.t_px[-1] += 1
    assert again("f") == 3                                                      # the same day from another tape


@pytest.mark.parametrize("off,why", [(-1, "stop"), (0, "exit"), (1, "exit")])
def test_a_print_right_at_the_time_limit(tmp_path, off, why):
    o, lv = cal.ns(date(2023, 1, 10), "09:30"), Levels(950, 1000, 900, 1)
    px = lambda t: 980 if t < 120 else 1000 if t < 121 else 1003 if t < 150 else 996
    ts = [o + int(t * S) for t in np.arange(0, 2100, .5)]
    p, limit = [px((x - o) / S) for x in ts], o + 180 * S + S // 10 + 1800 * S
    k = int(np.searchsorted(ts, limit + off, side="right"))
    t = Tape("NQH3", date(2023, 1, 10), [*ts[:k], limit + off, *ts[k:]], [*p[:k], 1004, *p[k:]], [1] * (len(ts) + 1), [-1] * (len(ts) + 1),
             ts, [x - 1 for x in p], p)
    ex = PaperExchange(CFG, NQ)
    replay(t, Autopilot(t.day, lv, CFG, NQ, machine(tmp_path / "j", ex), "B", "price"), ex)
    a, b = next(iter(ex.done.values())), next(x for x in backtest.run_day(t, lv, CFG, NQ)["trades"] if (x.setup, x.variation) == ("B", "price"))
    assert a["reason"] == why and (a["exit_ts"], a["exit"]) == (b.exit_ts, b.exit)


def test_the_day_before_must_be_the_real_one(tmp_path):
    """Every refusal by its own message, so that one check cannot stand in for another."""
    lim = AccountLimits(max_loss_per_trade=900, max_daily_loss=1800, max_contracts=1, starting_balance=50_000, trailing_drawdown=2_000)
    d = synthetic.days(3, seed=61, per_second=1)
    go = lambda a, b, **k: run_day(a, b, CFG, lim, tmp_path / "x", **k)
    change = lambda t, **k: (c := copy.copy(t), [setattr(c, n, v) for n, v in k.items()])[0]
    cut = d[1].t_ts < cal.ns(d[1].day, "12:00")
    hole = change(d[1], **{k: getattr(d[1], k)[cut] for k in ("t_ts", "t_px", "t_sz", "t_side")})
    for a, b in ((d[0], d[2]), (change(d[0], synthetic=False), d[1]), (change(d[0], symbol="NQM3"), d[1]), (change(d[0], kind="overnight"), d[1]), (d[0], change(d[1], kind="overnight")),
                 (d[0], hole)):
        with pytest.raises(DataError, match="needs the complete session just before"):
            go(a, b)
    a, b = synthetic.days(2, seed=61, first=date(2026, 8, 24), per_second=1)
    with pytest.raises(LockedDataError):
        go(a, b)
    assert go(a, b, exam=True)["simulated"]
    with pytest.raises(DataError, match="shortened"):
        go(change(d[0], day=date(2023, 7, 3)), change(d[1], day=date(2023, 7, 5)))


def test_the_journal_tells_the_whole_trade(days, tmp_path):
    ex, *_ = loop(tmp_path / "j", *days[:2], "B", "price")
    shut = [r for r in Journal(tmp_path / "j").read() if r["kind"] == "closed"]
    assert shut and [(r["entry_ts"], r["entry"], r["exit_ts"], r["exit"], r["reason"], r["pnl"]) for r in shut] == \
        [(o["entry_ts"], o["entry"], o["exit_ts"], o["exit"], o["reason"], o["pnl"]) for o in ex.done.values()]


def test_command_line(tmp_path, capsys):
    days = synthetic.days(3, seed=61, per_second=8, pull=0.0006)        # dense, because this loop uses the real 2-second heartbeat
    a, b, c = (tmp_path / f"{t.day}.npz" for t in days)
    for t, p in zip(days, (a, b, c)):
        t.save(p)
    lim, j = tmp_path / "limits.toml", tmp_path / "j.jsonl"
    run = lambda x, y, *more: cli.main(["autopilot", str(x), str(y), "--limits", str(lim), "--journal", str(j), "--variation", "price", *more])
    lim.write_text((config.DIR / "limits.example.toml").read_text())
    with pytest.raises(ValueError):                            # the unfilled example is refused
        run(a, b)
    lim.write_text("max_loss_per_trade=900\nmax_daily_loss=1800\nmax_contracts=1\nstarting_balance=50000\ntrailing_drawdown=2000\n"
                   "drawdown_locks_at=50000\n")
    assert run(a, b, "--journal", str(tmp_path / "news.jsonl"), "--no-trade", "09:30-12:00", "--no-trade", "12:00-16:00") == 0
    quiet = json.loads(capsys.readouterr().out)
    assert not quiet["trades"] and {x["result"] for x in quiet["signals"]} & {"news: 09:30-12:00", "news: 12:00-16:00"}
    assert run(a, b) == 0
    one = json.loads(capsys.readouterr().out)
    assert one["simulated"] and one["synthetic"] and [t["entry"] for t in one["trades"]] == [r[2] for r in wanted(*days[:2], "B", "price")[0]]
    with pytest.raises(ValueError):                            # the same day twice would double-count
        run(a, b)
    assert run(b, c) == 0
    two = json.loads(capsys.readouterr().out)
    assert two["balance"] == pytest.approx(one["balance"] + two["day_pnl"], abs=.02)
    asked = lambda what, *more: (cli.main([what, str(j), "--limits", str(lim), "--note", "I want to look first", *more]), json.loads(capsys.readouterr().out))[1]
    assert asked("halt")["kill_switch"] == "by hand: I want to look first" and asked("halt")["state"] == "HALTED"
    d = synthetic.days(4, seed=61, per_second=8, pull=0.0006)[3]
    d.save(tmp_path / "d.npz")
    fork = tmp_path / "halted.jsonl"
    fork.write_text(j.read_text())
    assert run(c, tmp_path / "d.npz", "--journal", str(fork)) == 0                              # the next day starts halted and trades nothing
    r = json.loads(capsys.readouterr().out)
    assert (r["state"], r["trades"]) == ("HALTED", []) and "state HALTED" in (why := {x["result"] for x in r["signals"]}) and "sent" not in why
    assert asked("reset") == {"state": "FLAT", "kill_switch": "", "balance": two["balance"]}
    lim.write_text(lim.read_text().replace("50000\n", "49000\n", 1))                          # "updating" the balance would count the losses twice
    with pytest.raises(DataError, match="started with starting_balance"):
        run(c, tmp_path / "d.npz")
    with pytest.raises(DataError, match="started with starting_balance"):
        asked("reset")
    lim.write_text(lim.read_text().replace("49000\n", "50000\n", 1).replace("max_loss_per_trade=900", "max_loss_per_trade=800"))      # tighter risk is fine
    assert run(c, tmp_path / "d.npz") == 0 and json.loads(capsys.readouterr().out)["state"] == "FLAT"
    for what in ("halt", "reset"):
        with pytest.raises(DataError, match="no journal"):
            cli.main([what, str(tmp_path / "typo.jsonl"), "--limits", str(lim), "--note", "x"])
    assert not (tmp_path / "typo.jsonl").exists()
    late = copy.copy(days[1])
    late.day = date(2026, 8, 24)
    late.save(tmp_path / "late.npz")
    with pytest.raises(LockedDataError):
        run(a, tmp_path / "late.npz")
