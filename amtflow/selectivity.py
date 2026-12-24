"""How selective is each confirmation on a real tape? Outcome-blind: no later price is ever read.

Every minute is treated as if a contact had just happened at a random moment in it, on both sides. Among windows that
pass the common 3-tick price rule, the pass rate of each order-flow variation says how much it can filter at all.
"""
from __future__ import annotations

import numpy as np

from .orderflow import MIN
from .signals import VARIATIONS, candidates, confirmations
from .tape import Tape


def measure(t: Tape, cfg: dict, per_minute: int = 3, seed: int = 0) -> dict:
    rng, c = np.random.default_rng(seed), cfg["confirm"]
    cuts = np.flatnonzero(np.diff(t.t_ts // MIN)) + 1
    n = passed = 0
    hits = dict.fromkeys((*VARIATIONS, "reward_delta", "time_exhaustion"), 0)
    for idx in np.split(np.arange(len(t.t_ts)), cuts):
        a, b = int(idx[0]), int(idx[-1]) + 1
        for k in rng.integers(a, b, per_minute):
            for m in (1, -1):
                px = (m * t.t_px[k:b]).tolist()
                n += 1
                if max(px) - px[-1] < c["response_ticks"]:
                    continue
                passed += 1
                top = max(m * int(t.t_px[a]), px[-1])
                sz, sd, ts = t.t_sz[k:b].tolist(), (m * t.t_side[k:b]).tolist(), t.t_ts[k:b].tolist()
                sig, _ = confirmations(px, sz, sd, ts, top, c)
                sig |= candidates(px, sz, sd, ts, sig, c)
                for v in hits:
                    hits[v] += sig[v]
    return {"windows": n, "price_rule_passes": passed / n,
            "pass_rate_given_price": {v: hits[v] / max(passed, 1) for v in hits},
            "passed": passed, "hits": hits}
