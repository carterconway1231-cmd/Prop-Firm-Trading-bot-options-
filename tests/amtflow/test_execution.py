import ast
from pathlib import Path

import pytest

from amtflow.execution import LIVE_EXECUTION_ENABLED
from amtflow.execution.adapters import DisabledAdapter, ExecutionDisabled, SimAdapter
from amtflow.execution.journal import Journal
from amtflow.execution.oms import OrderManager
from amtflow.risk import AccountLimits, RiskEngine

S = 10**9
LIM = AccountLimits(max_loss_per_trade=200, max_daily_loss=400, max_contracts=5, starting_balance=50_000,
                    trailing_drawdown=2_000, drawdown_locks_at=50_000)          # example numbers for the test only
SIG = dict(decision_ts=100 * S, setup="B", variation="price", side=-1, qty=1, stop=1004, target=950)


def risk():
    r = RiskEngine(LIM)
    r.hours = (0, 10_000 * S)
    return r


def oms(tmp_path, a=None, r=None):
    m = OrderManager(r or risk(), Journal(tmp_path / "j.jsonl"), a or SimAdapter(), symbol="NQH7", root="NQ")
    m.on_data(100 * S)
    return m


def test_execution_is_off_and_cannot_be_plugged_in(tmp_path):
    assert LIVE_EXECUTION_ENABLED is False
    m = OrderManager(risk(), Journal(tmp_path / "a"), symbol="NQH7", root="NQ")
    assert isinstance(m.a, DisabledAdapter)
    m.on_data(100 * S)
    with pytest.raises(ExecutionDisabled):
        m.submit(100 * S, SIG)

    class Real:
        pass
    with pytest.raises(PermissionError):
        OrderManager(risk(), Journal(tmp_path / "b"), Real(), symbol="NQH7", root="NQ")


def test_package_has_no_network_or_credentials():
    root = Path(__file__).resolve().parents[2] / "amtflow"
    banned = {"socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "websocket", "websockets", "signalrcore",
              "subprocess", "getpass", "keyring", "ctypes", "importlib"}
    files = list(root.rglob("*.py"))
    assert len(files) > 10
    for f in files:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
            assert not {m.split(".")[0] for m in mods} & banned, f
            if isinstance(n, ast.Attribute):
                assert n.attr not in ("environ", "getenv", "system", "popen"), f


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
    a.close("NQH7")
    m2.closed(102 * S, -50)
    assert m2.state == "FLAT" and m2.submit(102 * S, SIG) == "duplicate signal" and len(a.sent) == 1


def test_lost_ack_is_never_resent(tmp_path):
    a = SimAdapter()
    a.drop_ack = True
    m = oms(tmp_path, a)
    assert m.submit(100 * S, SIG) == "" and m.state == "SENT"
    a.fill(a.sent[0])
    m.reconcile(101 * S)
    assert m.state == "OPEN" and len(a.sent) == 1


@pytest.mark.parametrize("break_it,why", [
    (lambda a, m: setattr(a, "drop_protection", True), "without a protective stop"),
    (lambda a, m: a.pos.update(NQH7=3), "unexpected position"),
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
    assert m.state == "CLOSING" and a.position("NQH7") == 0 and m.awaiting_pnl and not m.risk.st.killed
    m.closed(200 * S, 30)
    m.on_data(201 * S)
    assert m.state == "FLAT" and m.submit(201 * S, {**SIG, "decision_ts": 5}) == "session over"
    m.new_day(300 * S)
    m.on_data(300 * S)
    assert m.submit(300 * S, {**SIG, "decision_ts": 5}) == ""
    m.on_timer(400 * S, 400 * S)                              # pending entry at the close: cancelled, then released
    m.reconcile(400 * S)
    assert m.state == "FLAT" and not a.working("NQH7")


def test_restart_restores_risk_state(tmp_path):
    """The bug this guards: a crash must not hand back a fresh daily loss limit or entry count."""
    a = SimAdapter()
    m = opened(tmp_path, a)
    a.close("NQH7")
    m.closed(102 * S, -150)
    before = m.risk.st
    m2 = oms(tmp_path, a)
    assert m2.risk.st == before and m2.risk.st.day_pnl == -150 and m2.risk.st.entries == 1 and m2.risk.budget() == 200
    assert m2.submit(102 * S, {**SIG, "decision_ts": 7}) == ""
    a.fill(a.sent[-1])
    m2.reconcile(102 * S)
    a.close("NQH7")
    m2.closed(102 * S, -260)                                  # -410 on the day
    m3 = oms(tmp_path, a)
    assert m3.state == "HALTED" and "daily loss" in m3.risk.st.killed
    m3.new_day(500 * S)
    assert m3.state == "FLAT" and m3.risk.st.balance == 49_590 and m3.risk.st.streak == 2
    assert oms(tmp_path, a).risk.st == m3.risk.st


def test_halted_trade_is_still_booked_and_reset_needs_flat(tmp_path):
    a = SimAdapter()
    m = opened(tmp_path, a)
    m.halt(103 * S, "operator")
    with pytest.raises(RuntimeError):
        m.manual_reset(104 * S, "checked")
    m.closed(104 * S, -80)
    assert m.state == "HALTED" and m.risk.st.day_pnl == -80
    m.manual_reset(105 * S, "checked")
    assert m.state == "FLAT" and m.risk.st.losses == 1 and oms(tmp_path, a).state == "FLAT"


def test_crash_between_journal_and_send(tmp_path):
    a = SimAdapter()
    m = oms(tmp_path, a)
    m._record("intent", 100 * S, cid=m.client_id("NQH7", SIG["decision_ts"], "B", "price"), **SIG)
    m2 = oms(tmp_path, a)                                     # died before the order left
    m2.reconcile(101 * S)
    assert m2.state == "FLAT" and not m2.risk.st.open_risk and m2.submit(101 * S, SIG) == "duplicate signal" and not a.sent


def test_journal_survives_a_torn_line(tmp_path):
    j = Journal(tmp_path / "j")
    j.write("intent", 1, cid="x")
    j.close()
    with open(tmp_path / "j", "a") as f:
        f.write('{"kind": "fil')
    assert [e["kind"] for e in Journal(tmp_path / "j").read()] == ["intent"]


def test_sizing_rounds_down_and_uses_smallest_budget():
    r = risk()
    assert r.size(9, 5.0, 3.78, 2, 4) == 2                    # 15 ticks x $5 + 3.78 = 78.78; 200 / 78.78
    assert r.size(60, 5.0, 3.78, 2, 4) == 0                   # one contract does not fit: skip
    r.closed(-150)
    assert r.budget() == 200
    r.st.day_pnl = -390
    assert r.budget() == 10 and r.size(9, 0.5, 1.22, 2, 4) == 1
    r.st.day_pnl = 500
    assert r.budget() == 200                                  # winnings never raise the budget


def test_refusals():
    r = risk()
    assert r.check(1, "SPX", 1) == "unknown market"
    r.reserve("NQ", 1)
    assert "active" in r.check(1, "ES", 1)                # no opposing correlated position
    r.released()
    r.blackouts.append((5, 9, "CPI"))
    assert r.check(6, "NQ", 1) == "news: CPI" and r.check(9, "NQ", 1) == ""
    r.closed(-1); r.closed(-1)
    assert r.check(1, "NQ", 1) == "daily losses"
    r.new_day()
    r.closed(-1); r.new_day(); r.closed(-1); r.new_day()
    assert r.check(1, "NQ", 1) == "consecutive losses"
    r = risk()
    r.hours = None
    assert r.check(1, "NQ", 1) == "outside trading hours"
    r = risk()
    r.closed(-2000)
    assert "drawdown floor" in r.st.killed
    r.new_day()
    assert r.st.killed
    with pytest.raises(ValueError):
        RiskEngine(AccountLimits(0, 1, 1, 1, 1, None))
