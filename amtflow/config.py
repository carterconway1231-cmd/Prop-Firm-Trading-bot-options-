"""Load frozen configuration. Every run records the config hash."""
from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

DIR = Path(__file__).parent / "config"
BASELINE = DIR / "baseline.toml"
COUNTS = ("baseline.toml", "evaluation.toml", "events.csv", "instruments.toml", "options.toml")      # a file of account limits next to them changes no result


@dataclass(frozen=True)
class Instrument:
    symbol: str
    tick: float
    tick_value: float
    fee_rt: float
    calibrated: bool
    micro_of: str


def read(path: str | Path) -> bytes:
    """File contents with Unix line ends, so that a Windows checkout has the same hashes."""
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def load(path: str | Path = BASELINE) -> dict:
    """Read a config. An experiment file only lists what it changes; the rest comes from the baseline.

    Switches the baseline does not mention come from options.toml, where every one of them is off."""
    raw = read(path)
    cfg = tomllib.loads(raw.decode())
    if cfg["meta"].get("parent") != "baseline":
        for s, v in tomllib.loads((DIR / "options.toml").read_text()).items():
            cfg[s] = {**v, **cfg[s]}
    else:
        base = load()
        changed = [(s, k) for s, v in cfg.items() if s != "meta" for k in v]
        for s, k in changed:
            if s not in base or k not in base[s]:
                raise KeyError(f"unknown setting [{s}] {k}")
            base[s][k] = cfg[s][k]
        base["meta"] = {**cfg["meta"], "changed": [f"{s}.{k}" for s, k in changed]}
        cfg = base
    cfg["meta"] |= {"sha256": hashlib.sha256(raw).hexdigest(), "fingerprint": fingerprint(raw)}
    return cfg


@cache
def fingerprint(raw: bytes) -> str:
    """One hash over everything that can change a result: this configuration, the judging criteria, fees, events and the code."""
    h, root = hashlib.sha256(raw), Path(__file__).parent
    for f in sorted([*(DIR / x for x in COUNTS), *root.rglob("*.py")], key=lambda f: f.relative_to(root).as_posix()):
        h.update(f.relative_to(root).as_posix().encode() + read(f))
    return h.hexdigest()


def evaluation() -> dict:
    return tomllib.loads((DIR / "evaluation.toml").read_text())


def forward() -> dict:
    return tomllib.loads((DIR / "forward.toml").read_text())


def instruments() -> dict:
    return tomllib.loads((DIR / "instruments.toml").read_text())


def instrument(symbol: str) -> Instrument:
    d = instruments()
    if symbol not in d:
        raise KeyError(f"no verified contract specification for {symbol!r}")
    return Instrument(symbol=symbol, **d[symbol])


def limits(path: str | Path):
    """Account limits written down by the account's owner. There are no defaults to fall back on."""
    from .risk import AccountLimits
    return AccountLimits(**tomllib.loads(Path(path).read_text()))
