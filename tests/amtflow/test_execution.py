import ast
import dataclasses
from pathlib import Path

import pytest

from amtflow import config
from amtflow.execution import LIVE_EXECUTION_ENABLED
from amtflow.execution.adapters import DisabledAdapter, ExecutionDisabled, SimAdapter
from amtflow.execution.journal import Journal
from amtflow.execution.oms import OrderManager
from amtflow.risk import AccountLimits, RiskEngine

S, NQ = 10**9, config.instrument("NQ")
NEXT = 86_400 * S                                   # the same time on the next date
LIM = AccountLimits(max_loss_per_trade=200, max_daily_loss=400, max_contracts=5, starting_balance=50_000,
                    trailing_drawdown=2_000, drawdown_locks_at=50_000)          # example numbers for the test only
SIG = dict(decision_ts=100 * S, setup="B", variation="price", side=-1, qty=1, stop=1004, target=950)


def risk():
    r = RiskEngine(LIM)
    r.hours = (0, 2 * NEXT)
    return r


def oms(tmp_path, a=None, r=None, quote=True):
    m = OrderManager(r or risk(), Journal(tmp_path / "j.jsonl"), a or SimAdapter(), symbol="NQH7", ins=NQ)
    if quote:
        m.on_quote(100 * S, 996, 997)
    return m


def test_execution_is_off_and_cannot_be_plugged_in(tmp_path):
    assert LIVE_EXECUTION_ENABLED is False
    m = OrderManager(risk(), Journal(tmp_path / "a"), symbol="NQH7", ins=NQ)
    assert isinstance(m.a, DisabledAdapter)
    m.on_quote(100 * S, 996, 997)
    with pytest.raises(ExecutionDisabled):
        m.submit(100 * S, SIG)

    class Real:
        pass

    class Disguised(SimAdapter):
        pass
    for a in (Real(), Disguised()):
        with pytest.raises(PermissionError):
            OrderManager(risk(), Journal(tmp_path / "b"), a, symbol="NQH7", ins=NQ)
    with pytest.raises(AttributeError):
        m.a = Real()                                          # nor swapped in afterwards


ALLOWED = {"__future__", "argparse", "collections", "concurrent", "csv", "dataclasses", "datetime", "functools", "hashlib", "itertools", "json",
           "math", "multiprocessing", "pathlib", "statistics", "sys", "tomllib", "typing", "zoneinfo", "numpy", "pandas", "pyarrow", "numba",
           "topstep_sim"}


def outside(source: str) -> list[str]:
    """Everything in a module that could reach the network, another program or a secret."""
    bad = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Import):
            bad += [a.name for a in n.names if a.name.split(".")[0] not in ALLOWED | {"os"}]
        elif isinstance(n, ast.ImportFrom) and not n.level:
            bad += [n.module] * (n.module.split(".")[0] not in ALLOWED)              # "from os import ..." is refused too
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "os":
            bad += [n.attr] * (n.attr != "fsync")
        elif isinstance(n, ast.Name):
            bad += [n.id] * (n.id in ("__import__", "eval", "exec", "compile", "globals"))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and "://" in n.value and n.value != "://":
            bad.append(n.value)
    return bad


def test_package_has_no_network_or_credentials():
    root = Path(__file__).resolve().parents[2] / "amtflow"
    files = list(root.rglob("*.py"))
    assert len(files) > 10
    for f in files:
        assert not outside(f.read_text(encoding="utf-8")), f
    for sneaky in ("from os import environ", "import os\nos.system('x')", "import os\nos.environ['K']", "import asyncio", "import smtplib",
                   "from urllib import request", "import socket as numpy", "__import__('so' + 'cket')", "eval('1')",
                   "import pandas\npandas.read_csv('https://example.com')", "import importlib"):
        assert outside(sneaky), sneaky


def test_only_local_files_are_opened():
    from datetime import date

    from amtflow.adapters import mbo
    from amtflow.tape import DataError
    for name in ("s3://bucket/x.parquet", "gs://bucket/x.parquet", "https://example.com/x.parquet"):
        with pytest.raises(DataError, match="local files only"):
            mbo.load(name, "NQ", [date(2023, 1, 10)])


def test_lifecycle_duplicate_and_restart(tmp_path):
    a = SimAdapter()
    m = oms(tmp_path, a)
    assert m.submit(100 * S, SIG) == "" and m.state == "SENT"
    assert m.submit(100 * S, SIG) == "state SENT"
    a.fill(a.sent[0])
    m.reconcile(101 * S)
    assert m.state == "OPEN" and m.risk.st.entries == 1
    m2 = oms(tmp_path, a)                                     # crash and restart mid-trade
    assert m2.state == "OPEN"
    a.close("NQH7", -50)
    m2.settle(102 * S)
    assert m2.state == "FLAT" and m2.submit(102 * S, SIG) == "duplicate signal" and len(a.sent) == 1


def test_lost_ack_is_never_resent(tmp_path):
    a = SimAdapter()
    a.faults.add("ack")
    m = oms(tmp_path, a)
    assert m.submit(100 * S, SIG) == "" and m.state == "SENT"
    a.fill(a.sent[0])
    m.reconcile(101 * S)
    assert m.state == "OPEN" and len(a.sent) == 1


@pytest.mark.parametrize("break_it,why", [
    (lambda a, m: a.faults.add("protection"), "without a protective stop"),
    (lambda a, m: a.pos.update(NQH7=3), "size mismatch"),
])
def test_mismatch_halts_and_flattens(tmp_path, break_it, why):
    a = SimAdapter()
    m = oms(tmp_path, a)
    m.submit(100 * S, SIG)
    break_it(a, m)
    a.fill(a.sent[0])
    m.reconcile(101 * S)
    assert m.state == "HALTED" and why in m.risk.st.killed and a.position("NQH7") == 0 and not a.working("NQH7")
    assert oms(tmp_path, a).state == "HALTED"                 # a restart does not clear the kill switch


def test_stale_data_halts(tmp_path):
    m = oms(tmp_path)
    assert m.submit(103 * S, SIG) == "market data stale"
    m.submit(101 * S, SIG)
    m.on_timer(101 * S, 200 * S)
    assert m.state == "SENT"
    m.on_timer(104 * S, 200 * S)
    assert m.state == "HALTED"


def opened(tmp_path, a):
    m = oms(tmp_path, a)
    assert m.submit(100 * S, SIG) == ""
    a.fill(a.sent[-1])
    m.reconcile(101 * S)
    assert m.state == "OPEN"
    return m


def test_session_end_is_a_normal_shutdown(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    m.on_timer(200 * S, 200 * S)
    assert m.state == "CLOSING" and a.position("NQH7") == 0 and not m.risk.st.killed
    m.settle(200 * S)
    assert m.state == "CLOSING"                               # flat, but the exchange has not said the result yet: wait
    m.closed(200 * S, 30)
    m.on_quote(201 * S, 996, 997)
    assert m.state == "FLAT" and m.submit(201 * S, {**SIG, "decision_ts": 5}) == "session over"
    m.new_day(NEXT)
    m.on_quote(NEXT, 996, 997)
    assert m.submit(NEXT, {**SIG, "decision_ts": 5}) == ""
    m.on_timer(NEXT + 9 * S, NEXT + 9 * S)                    # pending entry at the close: cancelled, then released
    m.reconcile(NEXT + 9 * S)
    assert m.state == "FLAT" and not a.working("NQH7")


def test_restart_restores_risk_state(tmp_path):
    """The bug this guards: a crash must not hand back a fresh daily loss limit or entry count."""
    a = SimAdapter()
    m = opened(tmp_path, a)
    a.close("NQH7", -150)
    m.settle(102 * S)
    before = m.risk.st
    m2 = oms(tmp_path, a)
    assert m2.risk.st == before and m2.risk.st.day_pnl == -150 and m2.risk.st.entries == 1 and m2.risk.budget() == 200
    assert m2.submit(102 * S, {**SIG, "decision_ts": 7}) == ""
    a.fill(a.sent[-1])
    m2.reconcile(102 * S)
    a.close("NQH7", -260)                                     # -410 on the day
    m2.settle(102 * S)
    m3 = oms(tmp_path, a)
    assert m3.state == "HALTED" and "daily loss" in m3.risk.st.killed
    m3.new_day(NEXT)
    assert m3.state == "FLAT" and m3.risk.st.balance == 49_590 and m3.risk.st.streak == 2
    assert oms(tmp_path, a).risk.st == m3.risk.st


def test_halted_trade_is_still_booked_and_reset_needs_flat(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    a.faults.add("flatten")
    m.halt(100 * S, "operator")
    with pytest.raises(RuntimeError, match="flatten first"):
        m.manual_reset(101 * S, "did not look")
    a.faults.clear()
    m.reconcile(103 * S)
    with pytest.raises(RuntimeError, match="book the last trade"):
        m.manual_reset(104 * S, "checked")
    m.closed(104 * S, -80)
    assert m.state == "HALTED" and m.risk.st.day_pnl == -80
    m.manual_reset(105 * S, "checked")
    assert m.state == "FLAT" and m.risk.st.losses == 1 and oms(tmp_path, a).state == "FLAT"


@pytest.mark.parametrize("what", ["position", "order"])
def test_anything_unknown_while_flat_halts(tmp_path, what):
    a = SimAdapter()
    m = oms(tmp_path, a)
    a.pos.update(NQH7=1) if what == "position" else a.orders.update(other={"symbol": "NQH7"})
    m.reconcile(101 * S)
    assert m.state == "HALTED" and "while flat" in m.risk.st.killed and not a.position("NQH7") and not a.working("NQH7")


@pytest.mark.parametrize("what", ["position", "order"])
def test_nothing_is_sent_on_top_of_something_unknown(tmp_path, what):
    a = SimAdapter()
    m = oms(tmp_path, a)
    a.pos.update(NQH7=1) if what == "position" else a.orders.update(other={"symbol": "NQH7"})
    assert m.submit(100 * S, SIG) == "reconciliation failed" and not a.sent
    assert m.state == "HALTED" and not a.position("NQH7") and not a.working("NQH7")


@pytest.mark.parametrize("wrong", [lambda a: a.pos.update(NQH7=1), lambda a: a.pos.update(NQH7=-3),
                                   lambda a: a.orders.update(other={"symbol": "NQH7"})], ids=["other side", "too many", "second order"])
def test_a_pending_entry_that_turns_into_something_else_halts(tmp_path, wrong):
    a = SimAdapter()
    m = oms(tmp_path, a)
    m.submit(100 * S, {**SIG, "qty": 2})
    wrong(a)
    m.reconcile(100 * S + 1)                                  # at once, not after the waiting time for a fill
    assert m.state == "HALTED" and "while an entry was pending" in m.risk.st.killed and not a.position("NQH7") and not a.working("NQH7")


def test_any_error_while_sending_leaves_it_to_the_exchange(tmp_path):
    a = SimAdapter()
    send = a.bracket

    def fails(*x):
        send(*x)
        raise RuntimeError("something else than a timeout")
    a.bracket = fails
    m = oms(tmp_path, a)
    assert m.submit(100 * S, SIG) == "" and m.state == "SENT" and m.j.read()[-1]["error"] == "RuntimeError"


def test_exit_only_closes_an_open_trade(tmp_path):
    a = SimAdapter()
    m = oms(tmp_path, a)
    m.exit(100 * S, "time")
    m.submit(100 * S, SIG)
    m.exit(100 * S, "time")
    assert m.state == "SENT" and a.working("NQH7") and [e["kind"] for e in m.j.read()] == ["intent"]
    m.halt(100 * S, "operator")
    m.exit(101 * S, "time")
    assert m.state == "HALTED" and [e["kind"] for e in m.j.read()] == ["intent", "halt"]


def test_nothing_is_booked_while_something_is_left(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    m.exit(101 * S, "time")
    a.done[a.sent[0]]["pnl"] = -50
    a.orders["leftover"] = {"symbol": "NQH7"}
    m.settle(102 * S)
    assert m.active and m.risk.st.day_pnl == 0
    m.reconcile(104 * S)                                      # asks again to be flat
    m.settle(104 * S)
    assert m.active is None and m.risk.st.day_pnl == -50


def test_a_close_the_exchange_does_not_show_is_not_believed(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    m.closed(102 * S, 500)
    assert m.state == "HALTED" and "does not match" in m.risk.st.killed and m.risk.st.day_pnl == 0 and a.position("NQH7") == 0


def test_an_order_nobody_can_find_needs_a_person(tmp_path):
    """Died after writing the intent and before sending. From here that looks the same as an order still on its way."""
    a = SimAdapter()
    m = oms(tmp_path, a)
    m._record("intent", 100 * S, cid=m.client_id("NQH7", SIG["decision_ts"], "B", "price"), **SIG)
    m2 = oms(tmp_path, a)
    m2.reconcile(101 * S)
    m2.settle(101 * S)
    assert m2.state == "SENT"
    m2.reconcile(103 * S)
    m2.settle(103 * S)
    assert m2.state == "HALTED" and m2.active and not a.sent
    m2.manual_reset(110 * S, "checked: the order never reached the exchange")
    m2.on_quote(110 * S, 996, 997)
    assert m2.state == "FLAT" and not m2.risk.st.open_risk and m2.submit(110 * S, SIG) == "duplicate signal" and m2.risk.st.entries == 0


@pytest.mark.parametrize("faults", [{"listing"}, {"listing", "ack"}])
def test_an_order_still_in_flight_is_not_written_off(tmp_path, faults):
    """Once this freed the slot, so the real loss was in no record and the day's loss limit could be passed."""
    a = SimAdapter()
    a.faults |= faults
    m = oms(tmp_path, a)
    assert m.submit(100 * S, SIG) == ""
    m.reconcile(100 * S + 1)
    assert m.state == "SENT" and m.submit(100 * S + 1, {**SIG, "decision_ts": 5}) == "state SENT"
    a.faults.clear()
    a.fill(a.sent[0])
    a.close("NQH7", -350)
    m.reconcile(101 * S)
    m.settle(101 * S)
    assert m.state == "FLAT" and m.risk.st.entries == m.risk.st.losses == 1 and m.risk.budget() == 50


def test_a_late_fill_after_giving_up_is_closed_and_booked(tmp_path):
    a = SimAdapter()
    a.faults.add("listing")
    m = oms(tmp_path, a)
    m.submit(100 * S, SIG)
    m.reconcile(103 * S)
    assert m.state == "HALTED"
    a.faults.clear()
    a.fill(a.sent[0])                                         # it arrives after all
    m.reconcile(106 * S)
    assert a.position("NQH7") == 0
    a.done[a.sent[0]]["pnl"] = -120
    m.settle(107 * S)
    assert m.active is None and m.risk.st.entries == 1 and m.risk.st.day_pnl == -120 and m.state == "HALTED"


def test_an_entry_that_stays_pending_is_a_fault(tmp_path):
    a = SimAdapter()
    m = oms(tmp_path, a)
    m.submit(100 * S, SIG)
    m.reconcile(102 * S)
    assert m.state == "SENT"
    m.reconcile(103 * S)
    m.settle(103 * S)
    assert m.state == "HALTED" and not a.working("NQH7") and m.active is None and m.risk.st.entries == 0


def test_a_partial_fill_may_finish_but_not_linger(tmp_path):
    for ending in ("fills", "hangs"):
        a = SimAdapter()
        m = oms(tmp_path / ending, a)
        assert m.submit(100 * S, {**SIG, "qty": 2}) == ""
        a.pos["NQH7"] = -1
        m.reconcile(101 * S)
        assert m.state == "SENT"
        if ending == "fills":
            a.pos["NQH7"] = 0
            a.fill(a.sent[0])
            m.reconcile(102 * S)
            assert m.state == "OPEN"
        else:
            m.reconcile(103 * S)
            assert m.state == "HALTED" and a.position("NQH7") == 0


@pytest.mark.parametrize("how", ["crash", "lost cancel", "fills meanwhile"])
def test_after_the_session_end_nothing_is_left_open(tmp_path, how):
    """An entry pending at the close once became a position that nobody closed."""
    a, end = SimAdapter(), 101 * S
    m = oms(tmp_path, a)
    m.submit(100 * S, SIG)
    if how == "crash":
        m._record("day_over", end)                            # written down, then the process died before asking the exchange
        m = oms(tmp_path, a, quote=False)
    else:
        a.faults.add("flatten")
        m.on_timer(end, end)
        assert m.state == "SENT"
    if how == "fills meanwhile":
        a.fill(a.sent[0])
    a.faults.clear()
    for t in range(102, 110):
        m.reconcile(t * S)
        m.settle(t * S)
        m.on_timer(t * S, end)
    assert a.position("NQH7") == 0 and not a.working("NQH7")
    if how == "fills meanwhile":
        a.done[a.sent[0]]["pnl"] = -20
        m.settle(111 * S)
        assert m.risk.st.entries == 1 and m.risk.st.day_pnl == -20
    assert m.active is None and m.state == "FLAT" and m.day_over


def test_a_result_that_is_not_known_yet_never_reaches_the_journal(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    a.close("NQH7")                                           # flat, the money is still being worked out
    for bad in (None, float("nan")):
        m.settle(102 * S)
        with pytest.raises((TypeError, ValueError)):
            m.closed(102 * S, bad)
    assert m.active and [e["kind"] for e in m.j.read()] == ["intent", "filled"]
    a.done[a.sent[0]]["pnl"] = -45
    m.settle(103 * S)
    assert m.active is None and oms(tmp_path, a).risk.st.day_pnl == -45


def test_a_fill_counts_even_when_a_halt_came_first(tmp_path):
    a = SimAdapter()
    m = oms(tmp_path, a)
    m.submit(100 * S, SIG)
    a.fill(a.sent[0])
    m.halt(100 * S, "operator")
    a.done[a.sent[0]]["pnl"] = -10
    m.settle(101 * S)
    assert m.risk.st.entries == m.risk.st.losses == 1 and m.state == "HALTED"


def test_only_the_daily_limit_expires_overnight(tmp_path):
    for last_word in ("", "do not trade again"):
        a = SimAdapter()
        m = opened(tmp_path / (last_word or "x"), a)
        a.close("NQH7", -410)
        m.settle(102 * S)
        assert m.state == "HALTED"
        if last_word:
            m.halt(103 * S, last_word)
        m.new_day(NEXT)
        assert m.state == ("HALTED" if last_word else "FLAT") and m.risk.st.day_pnl == 0


def test_a_restart_gives_the_feed_time_to_speak(tmp_path):
    a = SimAdapter()
    opened(tmp_path, a)
    m = oms(tmp_path, a, quote=False)
    m.on_timer(101 * S, 200 * S)
    assert m.state == "OPEN" and a.position("NQH7") == -1
    m.on_timer(104 * S, 200 * S)
    assert m.state == "HALTED" and a.position("NQH7") == 0    # still silent after a heartbeat
    m = oms(tmp_path / "new", quote=False)
    m.on_timer(100 * S, 200 * S)
    assert m.submit(100 * S, SIG) == "market data stale"      # no quote, no order


def test_a_new_day_first_books_what_yesterday_left(tmp_path):
    a = SimAdapter()
    opened(tmp_path, a)
    a.close("NQH7", -90)                                      # the stop did its work while the program was down
    m = oms(tmp_path, a, quote=False)
    m.new_day(NEXT)
    assert m.state == "FLAT" and m.risk.st.balance == 49_910 and m.risk.st.day_pnl == m.risk.st.entries == 0 and m.risk.st.streak == 1


def test_the_same_day_cannot_be_started_twice(tmp_path):
    """A program that restarts at noon makes its start-of-day call again. That once handed back a fresh loss limit."""
    a = SimAdapter()
    m = oms(tmp_path, a)
    m.new_day(90 * S)
    assert m.submit(100 * S, SIG) == ""
    a.fill(a.sent[0])
    m.reconcile(101 * S)
    a.close("NQH7", -410)
    m.settle(102 * S)
    for x in (m, oms(tmp_path, a)):
        x.new_day(200 * S)
        assert x.state == "HALTED" and x.risk.st.day_pnl == -410 and x.risk.st.entries == 1
    m.new_day(NEXT)
    assert m.state == "FLAT" and m.risk.st.day_pnl == m.risk.st.entries == 0
    first = oms(tmp_path / "no start call", a)                # traded without ever calling it: the date still counts as begun
    a.sent.clear()
    first.submit(100 * S, SIG)
    a.fill(a.sent[0])
    first.reconcile(101 * S)
    a.close("NQH7", -150)
    first.settle(102 * S)
    first.new_day(200 * S)
    assert first.risk.st.day_pnl == -150 and first.risk.st.entries == 1


def test_a_new_day_does_not_begin_on_top_of_a_position(tmp_path):
    a = SimAdapter()
    m = oms(tmp_path, a)
    a.pos["NQH7"] = 2
    a.faults.add("flatten")
    m.new_day(NEXT)
    kinds = lambda: [e["kind"] for e in m.j.read()]
    assert m.state == "HALTED" and "new_day" not in kinds()
    a.faults.clear()
    m.reconcile(NEXT + 3 * S)
    m.manual_reset(NEXT + 4 * S, "looked")
    assert m.state == "FLAT" and kinds()[-2:] == ["reset", "new_day"]


def test_a_blocked_new_day_starts_after_the_reset(tmp_path):
    a = SimAdapter()
    opened(tmp_path, a)
    a.close("NQH7")                                           # flat, no result: a person has to look it up
    m = oms(tmp_path, a, quote=False)
    m.new_day(NEXT)
    assert m.state == "HALTED"
    m = oms(tmp_path, a, quote=False)
    m.closed(NEXT + S, 700)
    m.manual_reset(NEXT + 2 * S, "looked it up")
    assert m.state == "FLAT" and m.risk.st.entries == 0 and m.risk.st.high_eod == 50_700
    assert oms(tmp_path, a).risk.st == m.risk.st


@pytest.mark.parametrize("change,why", [
    (dict(stop=100_000), "planned loss"), (dict(stop=1036), "planned loss"), (dict(qty=3), "planned loss"), (dict(stop=990), "wrong side"),
    (dict(target=1010), "wrong side"), (dict(side=1), "wrong side"), (dict(side=2, stop=900, target=1100), "wrong side"),
    (dict(qty=0), "contract count"), (dict(qty=-1), "contract count")])
def test_the_order_manager_checks_the_order_itself(tmp_path, change, why):
    """Whoever calls it, however wrong the size or the stop: at most the risk budget (here $200) goes out, slippage and a gap included.
    Three contracts lose $131 at their stop, but $206 with 5 more ticks each."""
    a = SimAdapter()
    m = oms(tmp_path, a)
    assert why in m.submit(100 * S, {**SIG, **change}) and not a.sent and not m.j.read()
    assert m.submit(100 * S, {**SIG, "qty": 2}) == ""         # 2 x (13 ticks x $5 + $3.78) = $138


def test_a_full_disk_still_flattens(tmp_path):
    a = SimAdapter()
    a.faults.add("protection")
    m = oms(tmp_path, a)
    m.submit(100 * S, SIG)
    a.fill(a.sent[0])
    m.j.write = lambda *x, **k: (_ for _ in ()).throw(OSError("no space left"))
    with pytest.raises(OSError):
        m.reconcile(101 * S)
    assert a.position("NQH7") == 0 and m.state == "HALTED" and "journal" in m.risk.st.killed


def test_a_loss_limit_survives_an_edited_limits_file(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    a.close("NQH7", -410)
    m.settle(102 * S)
    looser = RiskEngine(AccountLimits(5_000, 9_000, 5, 50_000, 20_000, None))
    assert oms(tmp_path, a, looser).state == "HALTED"


def test_the_entry_time_does_not_depend_on_the_report(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    a.faults.add("report")
    assert m.entry_ts == 101 * S and oms(tmp_path, a).entry_ts == 101 * S
    m.settle(102 * S)
    assert m.state == "OPEN"


def test_journal_survives_a_torn_line(tmp_path):
    j = Journal(tmp_path / "j")
    j.write("intent", 1, cid="x")
    j.close()
    with open(tmp_path / "j", "a") as f:
        f.write('{"kind": "fil')
    assert [e["kind"] for e in Journal(tmp_path / "j").read()] == ["intent"]
    (tmp_path / "j").write_text('\n{"kind": "intent", "ts": 1}\n\n{"kind": "halt", "ts": 3}\n \n')       # an editor added empty lines
    assert [e["kind"] for e in Journal(tmp_path / "j").read()] == ["intent", "halt"]


def test_a_journal_damaged_in_the_middle_is_refused(tmp_path):
    (tmp_path / "j").write_text('{"kind": "intent", "ts": 1}\n{"kind": "fil\n{"kind": "halt", "ts": 3}\n')
    with pytest.raises(ValueError):
        Journal(tmp_path / "j")


def test_every_line_is_on_disk_before_the_order_leaves(tmp_path, monkeypatch):
    import os
    synced = []
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(os.fstat(fd).st_size))       # what the file holds when the disk is told to keep it
    a = SimAdapter()
    m = oms(tmp_path, a)
    send = a.bracket
    a.bracket = lambda *x: (synced.append("sent"), send(*x))
    m.submit(100 * S, SIG)
    assert synced == [(tmp_path / "j.jsonl").stat().st_size, "sent"]


def test_repairing_the_journal_cannot_lose_it(tmp_path, monkeypatch):
    j = Journal(tmp_path / "j")
    j.write("halt", 1, why="x")
    j.close()
    with open(tmp_path / "j", "a") as f:
        f.write('{"kind": "fil')

    def dies(self, data):
        open(self, "wb").close()
        raise KeyboardInterrupt
    monkeypatch.setattr(Path, "write_bytes", dies)            # a crash in the middle of rewriting the file
    try:
        Journal(tmp_path / "j")
    except KeyboardInterrupt:
        pass
    assert (tmp_path / "j").read_text().count("\n") == 1


def test_sizing_rounds_down_and_uses_smallest_budget():
    r = risk()
    assert r.size(9, 5.0, 3.78) == 2                          # 9 ticks, 1 of slippage, 4 for a gap: 14 x $5 + 3.78 = 73.78; 200 / 73.78
    assert r.size(60, 5.0, 3.78) == 0                         # one contract does not fit: skip
    r.closed(-150)
    assert r.budget() == 200
    r.st.day_pnl = -390
    assert r.budget() == 10 and r.size(9, 0.5, 1.22) == 1
    r.st.day_pnl = 500
    assert r.budget() == 200                                  # winnings never raise the budget
    r = RiskEngine(dataclasses.replace(LIM, max_loss_per_trade=900))
    r.closed(300)
    assert r.budget() == 400                                  # nor the daily limit, when that is the smaller one


def test_the_drawdown_floor_trails_and_locks():
    r, free = risk(), RiskEngine(dataclasses.replace(LIM, drawdown_locks_at=None))
    r.closed(1_500)
    assert r.floor == 48_000                                  # winnings of today do not move it yet
    r.new_day()
    assert r.floor == 49_500
    for x in (r, free):
        x.closed(4_000)
        x.new_day()
    assert r.floor == 50_000 and free.floor == 52_000         # one stops rising at the lock, the other never does
    r.st.balance = 50_120
    assert r.budget() == 120 and "planned loss" in r.check(1, "NQ", 1, 121)          # little is left above the floor


def test_a_win_ends_the_losing_streak():
    r = risk()
    for pnl in (-1, -1, 1, -1):
        r.closed(pnl)
        r.new_day()
    assert r.st.streak == 1


def test_a_losing_streak_stops_the_loop_until_a_person_resets_it(tmp_path):
    """It once refused every signal for good while the state still said FLAT and the kill switch looked empty."""
    m = oms(tmp_path)
    for i in range(LIM.max_consecutive_losses):
        now = 100 * S + i * NEXT
        assert (m.state, m.risk.st.killed) == ("FLAT", "")
        m.risk.hours = (0, 9 * NEXT)
        m.on_quote(now, 996, 997)
        assert m.submit(now, {**SIG, "decision_ts": now}) == ""
        m.a.fill(m.a.sent[-1])
        m.reconcile(now + S)
        m.a.flatten("NQH7")
        m.closed(now + 2 * S, -10)
        m.new_day(now + NEXT - S)
    assert (m.state, m.risk.st.killed) == ("HALTED", "consecutive losses") and "HALTED" in m.submit(6 * NEXT, SIG)
    looser = OrderManager(RiskEngine(dataclasses.replace(LIM, max_consecutive_losses=9)), Journal(tmp_path / "j.jsonl"), SimAdapter(), symbol="NQH7", ins=NQ)
    assert (looser.state, looser.risk.st.killed) == ("HALTED", "consecutive losses")          # looser limits do not undo it
    m.manual_reset(7 * NEXT, "looked at the losses")
    assert (m.state, m.risk.st.streak, m.risk.st.killed) == ("FLAT", 0, "")


def test_refusals():
    r = risk()
    assert r.check(1, "SPX", 1, 50) == "unknown market"
    r.reserve("NQ", 1)
    assert "active" in r.check(1, "ES", 1, 50)                # no opposing correlated position
    r.released()
    r.blackouts.append((5, 9, "CPI"))
    assert r.check(6, "NQ", 1, 50) == "news: CPI" and r.check(9, "NQ", 1, 50) == ""
    r.closed(-1); r.closed(-1)
    assert r.check(1, "NQ", 1, 50) == "daily losses"
    r.new_day()
    r.closed(-1); r.new_day(); r.closed(-1); r.new_day()
    assert r.check(1, "NQ", 1, 50) == "kill switch: consecutive losses"
    r = risk()
    r.hours = (10, 20)
    assert [r.check(t, "NQ", 1, 50) for t in (9, 10, 19, 20)] == ["outside trading hours", "", "", "outside trading hours"]
    r = risk()
    r.st.day_pnl = -400
    assert r.check(1, "NQ", 1, 50) == "no risk budget left"
    r = risk()
    r.hours = None
    assert r.check(1, "NQ", 1, 50) == "outside trading hours"
    r = risk()
    r.closed(-2000)
    assert "drawdown floor" in r.st.killed
    r.new_day()
    assert r.st.killed
    r = risk()
    assert r.check(1, "NQ", 1, 200) == "" and "planned loss" in r.check(1, "NQ", 1, 200.01)


@pytest.mark.parametrize("change", [
    dict(max_loss_per_trade=0), dict(max_daily_loss=float("inf")), dict(trailing_drawdown=float("nan")), dict(starting_balance=0),
    dict(max_contracts=1.5), dict(max_entries_per_day=2.5), dict(max_losses_per_day=0), dict(max_contracts=True),
    dict(drawdown_locks_at=0), dict(drawdown_locks_at=47_999), dict(trailing_drawdown=50_001)])
def test_limits_that_make_no_sense_are_refused(change):
    """A zero left in drawdown_locks_at once switched the drawdown floor off without a word."""
    RiskEngine(dataclasses.replace(LIM, drawdown_locks_at=48_000))
    RiskEngine(dataclasses.replace(LIM, drawdown_locks_at=None))
    with pytest.raises(ValueError):
        RiskEngine(dataclasses.replace(LIM, **change))
