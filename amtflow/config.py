"""Load frozen configuration. Every run records the config hash."""
from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

DIR = Path(__file__).parent / "config"
BASELINE = DIR / "baseline.toml"


@dataclass(frozen=True)
class Instrument:
    symbol: str
    tick: float
    tick_value: float
    fee_rt: float
    calibrated: bool
    micro_of: str


def load(path: str | Path = BASELINE) -> dict:
    """Read a config. An experiment file only lists what it changes; the rest comes from the baseline.

    Switches the baseline does not mention come from options.toml, where every one of them is off."""
    raw = Path(path).read_bytes()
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
    cfg["meta"]["sha256"] = hashlib.sha256(raw).hexdigest()
    return cfg


def evaluation() -> dict:
    return tomllib.loads((DIR / "evaluation.toml").read_text())


def instrument(symbol: str) -> Instrument:
    d = tomllib.loads((DIR / "instruments.toml").read_text())
    if symbol not in d:
        raise KeyError(f"no verified contract specification for {symbol!r}")
    return Instrument(symbol=symbol, **d[symbol])
