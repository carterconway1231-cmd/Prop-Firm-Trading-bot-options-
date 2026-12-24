"""Read-only TopstepX feed: live quotes and trades of one contract, as event lines for the observer.

    python -m feed.topstepx NQH7 --own-device | python -m amtflow observe NQH7 2026-12-29 levels/ --out day.json --tape day.npz

Written from the official documentation (https://gateway.docs.projectx.com, read 2026-12-24) and tried only against a pretend server that
follows it. It has never talked to the real service.

It can log in, list contracts and subscribe to quotes and trades. It cannot see an account or send an order. The key could: one TopstepX key
opens every account. So the key is typed in on your own computer, stays in memory, and goes to TopstepX and nowhere else.
Anything the documentation does not describe stops the program, because half a day of data is worse than none.
"""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import math
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException

from amtflow import calendar as cal
from amtflow.config import instrument

try:
    from websockets.exceptions import InvalidStatus, WebSocketException
    from websockets.sync import client as hub
except ImportError:
    sys.exit("The feed needs one more library. Type: .venv\\Scripts\\pip install -r requirements-feed.txt")

API, HUB = "https://api.topstepx.com", "wss://rtc.topstepx.com/hubs/market"
CALLS = ("/api/Auth/loginKey", "/api/Contract/available")
SUBSCRIBE = ("SubscribeContractQuotes", "SubscribeContractTrades")
END = "\x1e"                            # SignalR puts this after every message
PING, SILENT = 15, 15                   # seconds. The real days never went a full second without a quote
WAIT, TRIES = 5, 8                      # the first pause before a new connection. Over 2 seconds, so the observer always sees the hole
CLOCK = 3                               # seconds this computer's clock may be off
REFUSED = {3: "user name or key not accepted. The name is the TopstepX login name, not the e-mail address, and the key must be copied whole",
           7: "open TopstepX in the browser and accept the new agreements first", 9: "there is no active API subscription",
           10: "logging in with a key is switched off"}
S = 10 ** 9
ODD = (KeyError, TypeError, ValueError, AttributeError, OverflowError)      # what reading something undocumented runs into
MUTE = logging.getLogger("feed.topstepx")
MUTE.disabled = True                    # the library's own log shows the address, which holds the token, and long error texts
hub.MAX_REDIRECTS = 1                   # one address is tried and none is followed: the token would travel along


class Stop(Exception):
    """Trying again would not help, or would hide a problem."""


class Lost(Exception):
    """The connection broke. A new one may work."""


class Done(Exception):
    """The day is over."""


class Writer(threading.Thread):
    """Writes lines to the screen or to the observer. A click into a Windows console holds all output until a key is pressed, and receiving data
    must not wait for that."""

    def __init__(self, out: str):
        super().__init__(daemon=True)
        self.out, self.lines, self.written, self.gone = out, queue.SimpleQueue(), 0, False
        self.start()

    def run(self) -> None:
        while (text := self.lines.get()) is not None:
            try:
                print(text, file=getattr(sys, self.out), flush=True)
                self.written += 1
            except OSError:                                             # nobody reads any more
                self.gone = True
                if self.out == "stdout":                                # or Python complains once more when it ends
                    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
                return

    def say(self, text: str) -> None:
        self.lines.put(f"{datetime.now():%H:%M:%S} {text}")

    def close(self) -> None:
        self.lines.put(None)
        self.join()


class Straight(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        """Never follow one: the token would travel along."""


def ask(path: str, body: dict, token: str = "") -> tuple[dict, str | None]:
    """One request, straight to TopstepX: no proxy, no detour, and nothing that is not in CALLS."""
    if path not in CALLS:
        raise PermissionError(f"{path} is not one of the two requests this program may send")
    head = {"Content-Type": "application/json", "Accept": "text/plain", "User-Agent": "read-only-observer"}
    q = urllib.request.Request(API + path, json.dumps(body).encode(), head | ({"Authorization": f"Bearer {token}"} if token else {}))
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), Straight).open(q, timeout=20) as r:
            return dict(json.load(r)), r.headers["Date"]
    except urllib.error.HTTPError as e:
        raise Stop(f"TopstepX answered {e.code} to {path}") from None
    except (OSError, HTTPException) as e:
        raise Stop(f"TopstepX cannot be reached ({type(getattr(e, 'reason', e)).__name__}). Is this computer online?") from None
    except ODD:
        raise Stop(f"the answer to {path} is not the one in the documentation") from None


def login(user: str, key: str) -> str:
    r, date = ask(CALLS[0], {"userName": user, "apiKey": key})
    if not r.get("success") or r.get("errorCode") or not r.get("token"):
        raise Stop("no login: " + REFUSED.get(r.get("errorCode"), f"error {r.get('errorCode')}, see the page Authenticate in the documentation"))
    try:
        off = (datetime.now(timezone.utc) - parsedate_to_datetime(date).replace(tzinfo=timezone.utc)).total_seconds()
    except ODD:
        off = 0                                                         # no readable date. The observer still measures the delay of the trades
    if abs(off) > CLOCK:
        raise Stop(f"this computer's clock is {off:+.0f} seconds off. Set it (Windows: Settings, Time & language, Date & time, Sync now)")
    return r["token"]


def contract(symbol: str, token: str) -> str:
    """TopstepX's own name for a dated contract: NQH7 is CON.F.US.ENQ.H27."""
    r, _ = ask(CALLS[1], {"live": False}, token)
    if not r.get("success") or r.get("errorCode"):
        raise Stop(f"TopstepX did not list its contracts: error {r.get('errorCode')}, {r.get('errorMessage') or 'no reason given'}")
    try:
        found = [(c["id"], c["tickSize"]) for c in r["contracts"] if c["name"] == symbol]
    except ODD:
        raise Stop("the list of contracts does not look like the one in the documentation") from None
    if len(found) != 1:
        raise Stop(f"TopstepX lists {len(found)} contracts named {symbol}")
    if found[0][1] != instrument(symbol[:-2]).tick:
        raise Stop(f"TopstepX gives {symbol} a tick of {found[0][1]}")
    return found[0][0]


def ns(text: str) -> int:
    """2024-07-21T13:45:00.1234567Z in nanoseconds."""
    day, part, zone = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", text).groups()
    return int(datetime.fromisoformat(day + zone.replace("Z", "+00:00")).timestamp()) * S + int((part or "0").ljust(9, "0"))


class Market:
    """Turns the hub's quotes and trades into event lines, over all connections of a day."""

    def __init__(self, symbol: str, cid: str, tick: float):
        self.symbol, self.cid, self.tick, self.last = symbol, cid, tick, 0
        self.quotes = self.trades = self.old = self.delay = 0

    def connected(self, now: int) -> None:
        """Quotes start from nothing. Trades from before the connection are not news, and none is written twice."""
        self.best, self.since = {"bestBid": None, "bestAsk": None}, max(now - WAIT * S, self.last + 1)

    def ticks(self, price: float) -> int:
        n = round(price / self.tick)
        if abs(price / self.tick - n) > 1e-6:
            raise ValueError(price)
        return n

    def lines(self, target: str, arguments: list, rx: int) -> list[dict]:
        read = {"GatewayQuote": self.quote, "GatewayTrade": self.trade}.get(target)
        if not read:
            return []
        try:
            cid, data = arguments
            if cid != self.cid:
                raise ValueError(cid)
            return [e for d in (data if isinstance(data, list) else [data]) if (e := read(d, rx))]
        except ODD:
            raise Stop(f"TopstepX sent something the documentation does not describe: {target} {json.dumps(arguments)[:400]}") from None

    def quote(self, d: dict, rx: int) -> dict | None:
        new = {k: self.ticks(d[k]) or None for k in self.best if d.get(k) is not None}     # left out: not changed. 0: there is no price
        self.best |= new
        bid, offer = self.best.values()
        if None in (bid, offer) or len(new) < 2 and bid >= offer:       # one side has moved and the message about the other is still to come
            return None
        self.quotes += 1
        try:
            ts = ns(d["timestamp"])
        except ODD:                                                     # only trades need the exchange's time
            ts = rx
        return {"c": self.symbol, "k": "q", "ts": ts, "rx": rx, "bid": bid, "ask": offer}

    def trade(self, d: dict, rx: int) -> dict | None:
        ts, size = ns(d["timestamp"]), int(d["volume"])
        if ts < self.since:
            self.old += 1
            return None
        if size != d["volume"] or size <= 0:
            raise ValueError(d["volume"])
        # Buy and Sell are taken as the aggressor. The documentation does not say so; amtflow's data check compares them with the price moves.
        e = {"c": self.symbol, "k": "t", "ts": ts, "rx": rx, "px": self.ticks(d["price"]), "sz": size, "side": {0: 1, 1: -1}[d["type"]]}
        self.trades, self.last, self.delay = self.trades + 1, max(self.last, ts), rx - ts
        return e

    def state(self) -> str:
        return (f"{self.quotes:,} quotes and {self.trades:,} trades so far"
                + (f", the last trade {self.delay / S:.1f} seconds after its exchange time" if self.trades else "")
                + (f", {self.old:,} older trades left out" if self.old else ""))


def arrivals():
    """This computer's time, never twice the same and never backwards. A Windows clock can move in steps of 16 ms: without this, quotes and
    trades would share one time and lose their order. If the clock is set back, the observer sees it in the delay of the trades."""
    last = 0
    while True:
        last = max(last + 1, time.time_ns())
        yield last


def messages(ws, now, end: float):
    """(arrival time, message) for everything the hub sends."""
    pinged = news = time.monotonic()
    while True:
        if next(now) > end:
            raise Done("the session is over")
        if time.monotonic() - news > SILENT:                            # its pings do not count: the line can live while the data stands still
            raise Lost(f"no quote or trade for {SILENT} seconds")
        if time.monotonic() - pinged >= PING:
            ws.send(json.dumps({"type": 6}) + END)
            pinged = time.monotonic()
        try:
            frame = ws.recv(timeout=min(1, PING), decode=True)
        except TimeoutError:
            continue
        *whole, rest = frame.split(END)
        if rest:
            raise Stop("TopstepX sent an incomplete message")
        for text in whole:
            try:
                m = dict(json.loads(text))
            except ODD:
                raise Stop("TopstepX sent something that is not a SignalR message") from None
            if m.get("target") in ("GatewayQuote", "GatewayTrade"):
                news = time.monotonic()
            yield next(now), m


def stream(ws, market: Market, now, end: float, say):
    """The event lines of one connection, until it breaks."""
    market.connected(next(now))
    told = time.monotonic() - 840                                       # the first report after a minute, then every 15
    ws.send(json.dumps({"protocol": "json", "version": 1}) + END)
    inbox = messages(ws, now, end)
    if error := next(inbox)[1].get("error"):
        raise Stop(f"TopstepX refused the connection: {error}")
    for i, name in enumerate(SUBSCRIBE):
        ws.send(json.dumps({"type": 1, "invocationId": str(i), "target": name, "arguments": [market.cid]}) + END)
    for rx, m in inbox:
        kind, target, result = m.get("type"), m.get("target"), m.get("result")
        no = kind == 3 and (m.get("error") or type(result) is int and result)
        if target == "GatewayMarketDataReplaced" or no == 4:
            raise Stop("another program with your key took over the market data. Only one can have it")
        if target == "GatewayLogout":
            raise Stop("TopstepX ended this login")
        if no:
            raise Stop(f"TopstepX refused the subscription: {no}")
        if kind == 3 and result:
            say(f"TopstepX answered the subscription with {json.dumps(result)[:200]}. If no data follows, that is why")
        if kind == 7:
            raise (Lost if m.get("allowReconnect") else Stop)(f"TopstepX closed the connection: {m.get('error') or 'no reason given'}")
        if kind == 1:
            yield from market.lines(target, m.get("arguments"), rx)
        if time.monotonic() - told > 900:
            told = time.monotonic()
            say(market.state())


def run(symbol: str, user: str, key: str, say, out: Writer) -> None:
    now, tick = arrivals(), instrument(symbol[:-2]).tick
    close = cal.ns(cal.day_of(start := next(now)), "16:00")
    end = close + 5 * S if start < close else math.inf                  # normally the observer ends first, with the first event after 16:00
    token = login(user, key)
    market, fails = Market(symbol, contract(symbol, token), tick), 0
    say(f"logged in, {symbol} is {market.cid}")
    while True:
        try:                                                            # errors are named, never printed whole: the address holds the token
            with hub.connect(f"{HUB}?access_token={token}", open_timeout=10, close_timeout=2, max_size=2 ** 24, proxy=None, logger=MUTE) as ws:
                for e in stream(ws, market, now, end, say):
                    fails = 0
                    if out.gone and not out.written:
                        raise Stop("the observer is not running. Its own message stands above")
                    if out.gone:
                        raise Done("the observer takes no more lines. Its report, or what went wrong, stands above")
                    out.lines.put(json.dumps(e))
        except InvalidStatus as e:
            why = f"answer {e.response.status_code}"
            if e.response.status_code in (401, 403):
                raise Stop("TopstepX no longer accepts this login") from None
        except Lost as e:
            why = str(e)
        except (WebSocketException, OSError) as e:
            why = type(e).__name__
        fails += 1
        if fails > TRIES:
            raise Stop(f"no connection after {TRIES} tries ({why})")
        wait = min(WAIT * 2 ** (fails - 1), 60)
        say(f"connection lost ({why}). Trying again in {wait} seconds; the observer will notice the hole")
        time.sleep(wait)


def typed() -> tuple[str, str]:
    """User name and key, from the person at the keyboard."""
    print("Type your TopstepX user name and press Enter:", file=sys.stderr, flush=True)
    user = sys.stdin.readline().strip()
    while True:
        key = getpass.getpass("Paste your API key (it stays invisible) and press Enter: ").strip()
        if key.isprintable() and key:
            return user, key
        print("No usable key arrived. In the Command Prompt a right click pastes.", file=sys.stderr, flush=True)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="feed.topstepx", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbol", help="dated contract, for example NQH7")
    p.add_argument("--own-device", action="store_true", help="yes, this is my own computer")
    a = p.parse_args(argv)
    if a.symbol[:-2] not in ("NQ", "ES", "MNQ", "MES"):
        p.error("the contract must be dated and one of NQ, ES, MNQ or MES, for example NQH7")
    if not a.own_device:
        p.error("Topstep allows its API only from your own device: no VPS, no VPN, no remote server. If this is your computer, add --own-device")
    screen, out, code = Writer("stderr"), Writer("stdout"), 0
    try:
        run(a.symbol, *typed(), screen.say, out)
    except Done as e:
        screen.say(f"finished: {e}")
    except (KeyboardInterrupt, EOFError):
        screen.say("stopped by hand")
    except Stop as e:
        screen.say(f"stopped: {e}")
        code = 1
    finally:
        out.close()                                                     # the observer gets every line before the feed ends
        screen.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
