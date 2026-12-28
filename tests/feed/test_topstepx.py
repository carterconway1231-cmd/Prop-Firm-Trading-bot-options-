"""A pretend TopstepX that speaks the documented protocol. Nothing here has seen the real service."""
import ast
import io
import itertools
import json
import logging
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("websockets", minversion="17")
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from amtflow import calendar as cal
from amtflow import config, live, profile, synthetic
from feed import topstepx as feed

KEY, TOKEN, USER, CID, END = "k-secret-7Qm2", "t.secret.token", "jane.trader", "CON.F.US.ENQ.H27", "\x1e"
CONTRACTS = [{"id": CID, "name": "NQH7", "description": "E-mini NASDAQ-100: March 2027", "tickSize": 0.25, "tickValue": 5, "activeContract": True,
              "symbolId": "F.US.ENQ"}, {"id": "CON.F.US.MNQ.H27", "name": "MNQH7", "tickSize": 0.25}]
DROP, nap = object(), time.sleep                                 # the feed's own pauses are only noted, see `service`


def iso(t: int) -> str:
    return f"{datetime.fromtimestamp(t // 10**9, timezone.utc):%Y-%m-%dT%H:%M:%S}.{t % 10**9 // 100:07d}+00:00"


def quote(bid, ask, t=None, **more):
    return {"type": 1, "target": "GatewayQuote", "arguments": [CID, {
        "symbol": "F.US.ENQ", "symbolName": "/NQ", "lastPrice": bid, "bestBid": bid, "bestAsk": ask, "change": 25.5, "changePercent": 0.14,
        "open": 1.0, "high": 1.0, "low": 1.0, "volume": 12000, "lastUpdated": iso(t or time.time_ns()), "timestamp": iso(t or time.time_ns()), **more}]}


def trade(px, size, side, t=None, **more):
    return {"type": 1, "target": "GatewayTrade", "arguments": [CID, {
        "symbolId": "F.US.ENQ", "price": px, "timestamp": iso(t or time.time_ns()), "type": side, "volume": size, **more}]}


class Service:
    """`script` holds one list per connection: messages, DROP (cut the line) or a number of seconds to wait."""

    def __init__(self, script=((),), login=None, contracts=None, off=0, results=(0, 0), greet=None, moved=None, cut=0):
        self.login = login or {"token": TOKEN, "success": True, "errorCode": 0, "errorMessage": None}
        self.contracts, self.off, self.results, self.greet = contracts or {"contracts": CONTRACTS, "success": True, "errorCode": 0}, off, results, greet or {}
        self.script, self.asked, self.hub, self.paths, self.moved = list(script), [], [], [], None
        me = self

        class Rest(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.asked.append((self.path, body, self.headers.get("Authorization")))
                answer = me.login if self.path.endswith("loginKey") else me.contracts
                out = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response_only(302 if moved else 200 if self.path in feed.CALLS else 404)
                if moved:
                    self.send_header("Location", moved + self.path)
                self.send_header("Date", me.off if isinstance(me.off, str) else format_datetime(datetime.fromtimestamp(time.time() + me.off, timezone.utc), usegmt=True))
                self.send_header("Content-Length", str(len(out) + cut))
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self):
                me.asked.append((self.path, None, self.headers.get("Authorization")))

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Rest)
        self.ws = serve(self.talk, "127.0.0.1", 0, process_request=self.door, ping_interval=None)
        threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True).start()
        threading.Thread(target=self.ws.serve_forever, daemon=True).start()

    def door(self, ws, request):
        self.paths.append(request.path)
        if self.moved:
            answer = ws.respond(302, "moved")
            answer.headers["Location"] = self.moved + request.path
            return answer
        if f"access_token={TOKEN}" not in request.path:
            return ws.respond(401, "no")

    def talk(self, ws):
        play = self.script.pop(0) if self.script else ()
        try:
            hub = [ws.recv()]
            self.hub.append(hub)
            ws.send(json.dumps(self.greet) + END)
            if self.greet:
                return
            for r in self.results:
                hub.append(ws.recv())
                ws.send(json.dumps({"type": 3, "invocationId": json.loads(hub[-1].strip(END))["invocationId"], "result": r}) + END)
            for m in play:
                if m is DROP:
                    ws.socket.close()
                    return
                if isinstance(m, (int, float)):
                    nap(m)
                else:
                    ws.send(m if isinstance(m, str) else json.dumps(m) + END)
            while True:
                hub.append(ws.recv(timeout=5))
        except (ConnectionClosed, OSError):                     # TimeoutError is an OSError: no test may hang
            pass

    def close(self):
        self.http.shutdown(), self.ws.shutdown()


@pytest.fixture
def service(monkeypatch, capsys):
    made, waits = [], []

    def start(*a, **kw):
        s = Service(*a, **kw)
        made.append(s)
        monkeypatch.setattr(feed, "API", f"http://127.0.0.1:{s.http.server_port}")
        monkeypatch.setattr(feed, "HUB", f"ws://127.0.0.1:{s.ws.socket.getsockname()[1]}/hubs/market")
        s.waits = waits
        return s
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(readline=lambda: USER + "\n"))
    monkeypatch.setattr(feed.getpass, "getpass", lambda prompt: KEY + " ")         # pasting may add a blank
    monkeypatch.setattr(feed.cal, "ns", lambda *a: 0)                              # as if started after 16:00: no test depends on the time of day
    monkeypatch.setattr(feed.time, "sleep", waits.append)
    yield start
    for s in made:
        s.close()


BYE = {"type": 1, "target": "GatewayLogout", "arguments": []}


def run(capsys, symbol="NQH7"):
    code = feed.main([symbol, "--own-device"])
    out, err = capsys.readouterr()
    assert not any(x in out + err for x in (KEY, TOKEN)), "a secret was printed"
    return code, [json.loads(x) for x in out.splitlines()], err


def test_live_messages_become_event_lines(service, capsys):
    t = time.time_ns() // 100 * 100
    s = service([[{"type": 6}, quote(25100.0, 25100.5, t), trade(25100.5, 3, 0, t + 100), trade(25100.0, 2, 1, t + 200),
                  json.dumps(quote(25100.25, 25100.5)) + END + json.dumps(trade(25100.25, 4, 1)) + END, {"type": 1, "target": "SomethingNew", "arguments": []}, BYE]])
    before = time.time_ns()
    code, got, err = run(capsys)
    assert code == 1 and "TopstepX ended this login" in err
    assert got[:3] == [{"c": "NQH7", "k": "q", "ts": t, "rx": got[0]["rx"], "bid": 100400, "ask": 100402},
                       {"c": "NQH7", "k": "t", "ts": t + 100, "rx": got[1]["rx"], "px": 100402, "sz": 3, "side": 1},
                       {"c": "NQH7", "k": "t", "ts": t + 200, "rx": got[2]["rx"], "px": 100400, "sz": 2, "side": -1}]
    rx = [e["rx"] for e in got]
    assert [e["k"] for e in got[3:]] == ["q", "t"] and before <= rx[0] and rx == sorted(set(rx)) and rx[-1] <= time.time_ns()       # also two messages in one packet
    # What went out: the two requests, the greeting and the two subscriptions. The key goes to the login only.
    assert s.asked == [("/api/Auth/loginKey", {"userName": USER, "apiKey": KEY}, None), ("/api/Contract/available", {"live": False}, f"Bearer {TOKEN}")]
    assert s.paths == [f"/hubs/market?access_token={TOKEN}"]
    assert [json.loads(m.strip(END)) for m in s.hub[0]] == [
        {"protocol": "json", "version": 1}, *({"type": 1, "invocationId": str(i), "target": f"SubscribeContract{x}", "arguments": [CID]}
                                              for i, x in enumerate(("Quotes", "Trades")))]


def market(cid=CID, symbol="NQH7", now=0):
    m = feed.Market(symbol, cid, 0.25)
    m.connected(now)
    return m


def test_the_examples_in_the_documentation():
    m = market("CON.F.US.EP.U25", "ESU5")
    q = {"symbol": "F.US.EP", "symbolName": "/ES", "lastPrice": 2100.25, "bestBid": 2100.00, "bestAsk": 2100.50, "change": 25.50, "changePercent": 0.14,
         "open": 2090.00, "high": 2110.00, "low": 2080.00, "volume": 12000, "lastUpdated": "2024-07-21T13:45:00Z", "timestamp": "2024-07-21T13:45:00Z"}
    t = {"symbolId": "F.US.EP", "price": 2100.25, "timestamp": "2024-07-21T13:45:00Z", "type": 0, "volume": 2}
    at = 1721569500 * 10**9
    assert m.lines("GatewayQuote", ["CON.F.US.EP.U25", q], 5) == [{"c": "ESU5", "k": "q", "ts": at, "rx": 5, "bid": 8400, "ask": 8402}]
    want = {"c": "ESU5", "k": "t", "ts": at, "rx": 6, "px": 8401, "sz": 2, "side": 1}
    assert m.lines("GatewayTrade", ["CON.F.US.EP.U25", t], 6) == [want]
    assert m.lines("GatewayTrade", ["CON.F.US.EP.U25", [t, t]], 6) == [want, want]                                 # several trades in one message
    assert m.lines("GatewayDepth", ["CON.F.US.EP.U25", {}], 6) == []
    assert feed.ns("2024-07-21T15:45:00.1234567+02:00") == at + 123_456_700 and feed.ns("2024-07-21T13:45:00.5Z") == at + 5 * 10**8


def test_a_quote_may_leave_fields_out_and_zero_means_no_price():
    m = market()
    say = lambda **d: [(e["bid"], e["ask"]) for e in m.lines("GatewayQuote", [CID, {"timestamp": "2024-07-21T13:45:00Z", **d}], 1)]
    assert say(bestBid=100.0) == [] and say(bestAsk=100.5) == [(400, 402)] and say(bestBid=100.25) == [(401, 402)] and say(lastPrice=1.0) == [(401, 402)]
    assert say(bestBid=0) == [] and say(bestAsk=100.75) == [] and say(bestBid=100.5, bestAsk=None) == [(402, 403)]
    # One side moves up to the other. The market is not locked: the message about the other side is on its way.
    assert say(bestBid=100.75) == [] and say(lastPrice=1.0) == [] and say(bestAsk=101.0) == [(403, 404)] and say(bestBid=101.0, bestAsk=101.0) == [(404, 404)]


def test_only_trades_need_the_time_of_the_exchange():
    """A quote without a usable time still holds a bid and an ask. The delay is measured on the trades."""
    for odd in ({}, {"timestamp": None}, {"timestamp": "2024-07-21T13:45:00"}, {"timestamp": "0001-13-01T00:00:00Z"}):
        assert market().lines("GatewayQuote", [CID, {"bestBid": 100.0, "bestAsk": 100.5, **odd}], 7) == [{"c": "NQH7", "k": "q", "ts": 7, "rx": 7, "bid": 400, "ask": 402}]
        with pytest.raises(feed.Stop, match="does not describe"):
            market().lines("GatewayTrade", [CID, {"price": 100.0, "volume": 1, "type": 0, **odd}], 7)


@pytest.mark.parametrize("step", [1, 15_625_000])
def test_a_day_through_the_feed_gives_the_same_signals_as_the_tape(tmp_path, monkeypatch, step):
    """Also when the clock moves in steps of 16 ms, as it does on Windows before Python 3.13: the order must survive."""
    cfg = config.load()
    a, b = synthetic.days(2, seed=5, per_second=5, pull=0.004)
    stores = live.LevelStore(tmp_path / "direct"), live.LevelStore(tmp_path / "wire")
    for store in stores:
        store.save(profile.levels(a, cfg["profile"]["value_area_pct"]))
    direct, wire = (live.Observer(b.symbol, b.day, cfg, store) for store in stores)
    m, clock, now = market(symbol=b.symbol), [0], feed.arrivals()
    monkeypatch.setattr(feed.time, "time_ns", lambda: clock[0])
    for e in live.events(b):
        direct.on_event(e)
        clock[0] = e["rx"] // step * step
        x = quote(e["bid"] / 4, e["ask"] / 4, e["ts"]) if e["k"] == "q" else trade(e["px"] / 4, e["sz"], {1: 0, -1: 1}[e["side"]], e["ts"])
        for line in m.lines(x["target"], json.loads(json.dumps(x["arguments"])), next(now)):
            wire.on_event(line)
    direct, wire = direct.finish(), wire.finish()
    same = lambda r: [(o["decision_ts"], o["level"], o["side"], o["setup"], o["signals"]) for o in r["opportunities"]]
    assert same(direct) == same(wire) and len(same(direct)) > 3 and wire["data"]["ok_signals"] and wire["profile"] == "stored"
    assert wire["data"]["sides_against_quotes"] == direct["data"]["sides_against_quotes"] < .01 and wire["data"]["volume"] == direct["data"]["volume"]


def test_a_broken_line_leaves_a_hole_that_the_observer_sees(service, capsys, monkeypatch):
    real, now = time.time_ns, time.time_ns()
    s = service([[quote(25100.0, 25100.5), trade(25100.5, 1, 0), DROP], [DROP],
                 [quote(25101.0, 25101.5), trade(25000.0, 9, 0, now), trade(25101.5, 1, 0, now + 15 * 10**9), BYE]])
    monkeypatch.setattr(feed.time, "time_ns", lambda: real() + int(sum(s.waits) * 10**9))                          # the pauses are only pretended
    code, got, err = run(capsys)
    assert s.waits == [5, 10] and [e.get("px") for e in got] == [None, 100402, None, 100406]                       # the trade from before the break is not news
    assert got[2]["rx"] - got[1]["rx"] > config.load()["execution"]["max_quote_age_ms"] * 10**6 and len(s.asked) == 2
    assert err.count("connection lost") == 2 and code == 1


def test_no_trade_is_written_twice(service, capsys, monkeypatch):
    """This clock is 2.9 seconds slow, so a trade from just before the break looks like news after it."""
    real, t = time.time_ns, time.time_ns()
    s = service([[quote(25100.0, 25100.5), trade(25100.5, 1, 0, t), DROP],
                 [trade(25100.5, 1, 0, t), trade(25100.0, 7, 1, t - 10**9), trade(25101.0, 1, 0, t + 5 * 10**9), BYE]])
    monkeypatch.setattr(feed.time, "time_ns", lambda: real() + int((sum(s.waits) - 2.9) * 10**9))
    code, got, err = run(capsys)
    assert [e["px"] for e in got if e["k"] == "t"] == [100402, 100404]


def test_a_clock_that_is_set_back_never_turns_the_order_around(service, capsys, monkeypatch):
    s = service([[quote(25100.0, 25100.5), DROP], [quote(25101.0, 25101.5), BYE]])
    real = time.time_ns
    monkeypatch.setattr(feed.time, "time_ns", lambda: real() - 3600 * 10**9 * len(s.waits))                         # an hour back during the break
    code, got, err = run(capsys)
    assert len(got) == 2 and got[1]["rx"] > got[0]["rx"]


def test_waiting_ends_after_eight_tries(service, capsys):
    s = service([[quote(25100.0, 25100.5), DROP]] + [[DROP]] * 20)
    code, got, err = run(capsys)
    assert code == 1 and s.waits == [5, 10, 20, 40, 60, 60, 60, 60] and "no connection after 8 tries" in err and len(got) == 1


def test_a_line_without_data_is_cut_and_ours_is_kept_alive(service, capsys, monkeypatch):
    """Its pings prove nothing: the data can stand still behind a line that lives."""
    monkeypatch.setattr(feed, "PING", 0.05), monkeypatch.setattr(feed, "SILENT", 0.4), monkeypatch.setattr(feed, "TRIES", 0)
    for more in ([], [{"type": 6}, .05] * 30):
        s = service([[quote(25100.0, 25100.5), *more]])
        code, got, err = run(capsys)
        assert code == 1 and "no quote or trade for 0.4 seconds" in err and len(got) == 1
        assert [json.loads(m.strip(END)) for m in s.hub[0][3:]].count({"type": 6}) > 3 or more
    s = service([[quote(25100.0, 25100.5), .2] * 5 + [BYE]])
    assert "ended this login" in run(capsys)[2]


def test_the_feed_ends_by_itself_shortly_after_the_close(service, capsys, monkeypatch):
    """If the data stops in the afternoon, no event after 16:00 tells the observer to write its report. The end of the lines does."""
    s = service([[quote(25100.0, 25100.5)] + [{"type": 6}, .1] * 80])
    real, t, asked = time.time_ns, time.time_ns(), []
    monkeypatch.setattr(feed.cal, "ns", lambda *a: asked.append(a) or t + 10**9)                                    # 16:00 is one second away,
    monkeypatch.setattr(feed.time, "time_ns", lambda: t + (real() - t) * 20)                                       # and this clock runs 20 times as fast
    code, got, err = run(capsys)
    assert code == 0 and "finished: the session is over" in err and len(got) == 1 and s.waits == [] and asked == [(cal.day_of(t), "16:00")]


@pytest.mark.parametrize("kw, words", [
    ({"login": {"token": None, "success": False, "errorCode": 3, "errorMessage": None}}, "not the e-mail address"),
    ({"login": {"token": None, "success": False, "errorCode": 9, "errorMessage": None}}, "no active API subscription"),
    ({"login": {"token": None, "success": False, "errorCode": 77, "errorMessage": None}}, "error 77"),
    ({"login": {"token": "other", "success": True, "errorCode": 0}}, "no longer accepts this login"),
    ({"contracts": {"contracts": [], "success": True, "errorCode": 0}}, "lists 0 contracts named NQH7"),
    ({"contracts": {"contracts": [{**CONTRACTS[0], "tickSize": 0.5}], "success": True, "errorCode": 0}}, "a tick of 0.5"),
    ({"contracts": {"contracts": None, "success": False, "errorCode": 1, "errorMessage": "No market data for this user"}}, "error 1, No market data for this user"),
    ({"contracts": [1]}, "available is not the one in the documentation"), ({"contracts": b"null"}, "available is not the one in the documentation"),
    ({"contracts": {"contracts": [{"id": CID}], "success": True, "errorCode": 0}}, "does not look like the one in the documentation"),
    ({"login": b"<html>"}, "loginKey is not the one in the documentation"), ({"cut": 9}, "cannot be reached (IncompleteRead)"),
    ({"moved": "http://127.0.0.1:9"}, "answered 302"),
    ({"off": 600}, "clock is -"), ({"off": -600}, "clock is +"),
    ({"greet": {"error": "Requested protocol 'json' is not available."}}, "refused the connection"),
    ({"results": (4, 4)}, "took over the market data"), ({"results": (0, 2)}, "refused the subscription: 2"),
    ({"script": [[{"type": 3, "invocationId": "0", "error": "no such contract"}]]}, "refused the subscription: no such contract"),
    ({"script": [[{"type": 1, "target": "GatewayMarketDataReplaced", "arguments": []}]]}, "took over the market data"),
    ({"script": [[{"type": 7, "error": "bye"}]]}, "closed the connection: bye"),
    ({"script": [["{}"]]}, "incomplete message"), ({"script": [["nonsense" + END]]}, "not a SignalR message"), ({"script": [["5" + END]]}, "not a SignalR message"),
])
def test_what_stops_the_feed_at_once(service, capsys, kw, words):
    s = service(**kw)
    code, got, err = run(capsys)
    assert code == 1 and words in err and got == [] and s.waits == []


def test_a_close_that_invites_us_back_is_followed(service, capsys):
    s = service([[{"type": 7, "error": "restart", "allowReconnect": True}], [quote(25100.0, 25100.5), BYE]])
    code, got, err = run(capsys)
    assert s.waits == [5] and len(got) == 1


@pytest.mark.parametrize("bad", [
    lambda: quote(25100.1, 25100.5), lambda: quote("25100", 25100.5), lambda: trade(25100.0, 1, 2), lambda: trade(25100.0, 1, None),
    lambda: trade(25100.0, 1.5, 0), lambda: trade(25100.0, 0, 0), lambda: trade(None, 1, 0), lambda: trade(25100.1, 1, 0), lambda: trade(25100.0, 1, 0, timestamp="now"),
    lambda: {"type": 1, "target": "GatewayTrade", "arguments": [CID]}, lambda: {"type": 1, "target": "GatewayQuote", "arguments": [CID, 5]},
    lambda: {"type": 1, "target": "GatewayTrade", "arguments": ["CON.F.US.EP.H27", trade(25100.0, 1, 0)["arguments"][1]]}])
def test_anything_undocumented_stops_the_feed_and_is_shown(service, capsys, bad):
    service([[bad(), quote(25100.0, 25100.5), BYE]])
    code, got, err = run(capsys)
    assert code == 1 and got == [] and "the documentation does not describe" in err and bad()["target"] in err


def test_only_on_your_own_computer(service, capsys):
    s = service()
    with pytest.raises(SystemExit) as e:
        feed.main(["NQH7"])
    assert e.value.code == 2 and "your own device" in capsys.readouterr().err and s.asked == []
    for symbol in ("NQ", "CLH7", ""):
        with pytest.raises(SystemExit):
            feed.main([symbol, "--own-device"])
        assert "for example NQH7" in capsys.readouterr().err and s.asked == []


def test_the_key_is_typed_and_never_taken_from_the_environment(service, capsys, monkeypatch):
    """Nothing is sent before a usable key has arrived: a console that does not paste by itself turns Ctrl-V into one invisible character."""
    s, prompts, keys = service([[BYE]]), [], ["", "\x16", KEY + " "]
    monkeypatch.setenv("TOPSTEPX_USER", "other"), monkeypatch.setenv("TOPSTEPX_KEY", "other")
    monkeypatch.setattr(feed.getpass, "getpass", lambda prompt: prompts.append((prompt, len(s.asked))) or keys.pop(0))
    code, got, err = run(capsys)
    assert prompts == [("Paste your API key (it stays invisible) and press Enter: ", 0)] * 3 and err.count("No usable key arrived") == 2 and got == []
    assert err.startswith("Type your TopstepX user name and press Enter:\n") and s.asked[0][1] == {"userName": USER, "apiKey": KEY}


def test_the_token_goes_nowhere_else(service, capsys, caplog):
    """A redirect would carry it to another address, and the library's own log shows the address with the token in it."""
    other = service()
    s = service(moved=f"http://127.0.0.1:{other.http.server_port}")
    with pytest.raises(feed.Stop, match="answered 302"):
        feed.contract("NQH7", TOKEN)
    assert s.asked[0][2] == f"Bearer {TOKEN}" and other.asked == []
    s = service()
    s.moved = f"ws://127.0.0.1:{other.ws.socket.getsockname()[1]}"
    code, got, err = run(capsys)
    assert code == 1 and got == [] and "after 8 tries (SecurityError)" in err and len(s.paths) == 9 and other.paths == []
    caplog.set_level(logging.DEBUG)
    service([[quote(25100.0, 25100.5), DROP], [BYE]])
    run(capsys)
    assert caplog.records and not [r for r in caplog.records if not r.name.startswith("websockets.server")]


def test_an_odd_answer_to_the_subscription_is_shown(service, capsys):
    service([[quote(25100.0, 25100.5), BYE]], results=(None, {"success": False, "errorCode": 4}))
    code, got, err = run(capsys)
    assert len(got) == 1 and 'answered the subscription with {"success": false, "errorCode": 4}' in err and err.count("answered the subscription") == 1


ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize("lines, code, words", [(1, 0, "finished: the observer takes no more lines"), (0, 1, "stopped: the observer is not running")])
def test_it_ends_when_the_observer_has_ended(service, tmp_path, lines, code, words):
    """After its report, or because it never started, for example with yesterday's date."""
    service([(x for _ in itertools.count() for x in (quote(25100.0, 25100.5), .01))])                             # quotes without end, as in life
    start = (f"import sys, feed.topstepx as f; f.API, f.HUB = {feed.API!r}, {feed.HUB!r}; f.getpass.getpass = lambda p: {KEY!r}; f.cal.ns = lambda *a: 0; "
             "sys.exit(f.main(['NQH7', '--own-device']))")
    with open(tmp_path / "screen", "w+") as screen:
        p = subprocess.Popen([sys.executable, "-c", start], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=screen, text=True, cwd=ROOT)
        try:
            p.stdin.write(USER + "\n"), p.stdin.close()
            got = [json.loads(p.stdout.readline())["k"] for _ in range(lines)]
            p.stdout.close()
            assert p.wait(30) == code and got == ["q"] * lines
        finally:
            p.kill()
        screen.seek(0)
        err = screen.read()
    assert words in err and "Traceback" not in err and TOKEN not in err


def test_a_frozen_window_does_not_stop_the_recording(service, capsys, monkeypatch):
    """A click into a Windows console holds all output until a key is pressed."""
    class Window(io.StringIO):
        free = threading.Event()

        def write(self, text):
            assert "logged in" not in text or self.free.wait(20)
            return super().write(text)
    window, lines = Window(), ""
    monkeypatch.setattr(sys, "stderr", window)
    service([[quote(25100.0, 25100.5), DROP], [quote(25101.0, 25101.5), trade(25101.5, 1, 0), BYE]])
    t = threading.Thread(target=feed.main, args=(["NQH7", "--own-device"],), daemon=True)
    t.start()
    for _ in range(1000):
        lines += capsys.readouterr().out
        if lines.count("\n") == 3:
            break
        nap(.01)
    held = window.getvalue()
    window.free.set()
    t.join(20)
    said = window.getvalue()
    assert lines.count("\n") == 3 and "logged in" not in held and not t.is_alive()
    assert 0 < said.index("logged in") < said.index("connection lost") < said.index("ended this login")


def test_a_missing_library_is_named_in_one_line():
    p = subprocess.run([sys.executable, "-c", "import sys; sys.modules['websockets'] = None; import feed.topstepx"], capture_output=True, text=True, cwd=ROOT)
    assert p.returncode == 1 and p.stderr.count("\n") == 1 and "pip install -r requirements-feed.txt" in p.stderr


def test_an_answer_without_a_readable_date_is_no_reason_to_stop(service, capsys):
    service([[quote(25100.0, 25100.5), BYE]], off="yesterday")
    assert len(run(capsys)[1]) == 1


def test_it_can_only_read():
    """This folder names no other address, and no request about orders, accounts or positions."""
    with pytest.raises(PermissionError):
        feed.ask("/api/Order/place", {})
    texts, names, http = [], set(), set()
    for f in (Path(feed.__file__).parent).glob("*.py"):
        tree = ast.parse(f.read_text())
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)}
        texts += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]
        names |= {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        http |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module.startswith("http") for a in n.names}
    assert sorted(x for x in texts if "://" in x) == ["https://api.topstepx.com", "wss://rtc.topstepx.com/hubs/market"]
    assert sorted(x for x in texts if "/api/" in x) == ["/api/Auth/loginKey", "/api/Contract/available"] == sorted(feed.CALLS)
    assert sorted(x for x in texts if re.match("Subscribe|Unsubscribe", x)) == ["SubscribeContractQuotes", "SubscribeContractTrades"]
    assert not [x for x in texts if re.search(r"\border|position|hubs/user|/account", x, re.I)]
    assert http == {"HTTPException"} and names <= {"__future__", "argparse", "datetime", "email", "getpass", "http", "json", "logging", "math", "os", "queue",
                                                    "re", "sys", "threading", "time", "urllib", "websockets", "amtflow"}
