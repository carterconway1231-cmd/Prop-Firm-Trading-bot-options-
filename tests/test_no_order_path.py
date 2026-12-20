"""propbot is research only (2026-12-19 safety audit): it backtests and simulates, and has no broker,
account or order-placing code path. These tests keep it that way. If a live path is ever added, it must
first get the same hard account pin as Copy-Cat (Robinhood account 955800222 only) and Carter's written
"go live", and these tests must be replaced on purpose, not loosened.
topstep_sim (the Topstep 50K simulator) is held to the same rules."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "propbot"

# Every top-level module propbot may import: the standard library pieces it uses, pandas and numpy.
ALLOWED_IMPORTS = {
    "__future__", "argparse", "csv", "dataclasses", "datetime", "hashlib", "itertools", "json", "math",
    "pathlib", "sys", "tomllib", "numpy", "pandas",
}
# topstep_sim also uses html and time, and plotly to draw its offline HTML page (no network calls).
PACKAGES = {
    "propbot": ALLOWED_IMPORTS,
    "topstep_sim": ALLOWED_IMPORTS | {"html", "time", "plotly"},
}
# Fragments of names that would mean an order, broker or network path.
BANNED_NAME_PARTS = (
    "place_order", "submit_order", "order_buy", "order_sell", "send_order", "cancel_order", "broker",
    "robin_stocks", "robinhood", "alpaca", "ib_insync", "tradovate", "rithmic", "ninjatrader", "webhook",
)


def _sources(pkg="propbot"):
    files = sorted((ROOT / pkg).glob("*.py"))
    assert files, f"{pkg} package not found"
    return [(f, ast.parse(f.read_text(encoding="utf-8"), filename=str(f))) for f in files]


@pytest.mark.parametrize("pkg", sorted(PACKAGES))
def test_imports_no_network_or_broker_library(pkg):
    for f, tree in _sources(pkg):
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:          # relative import inside the package
                    continue
                mods = [(node.module or "").split(".")[0]]
            else:
                continue
            bad = [m for m in mods if m not in PACKAGES[pkg]]
            assert not bad, f"{pkg}/{f.name} imports {bad}; {pkg} is research only (no network/broker code)"


@pytest.mark.parametrize("pkg", sorted(PACKAGES))
def test_has_no_order_placing_names(pkg):
    for f, tree in _sources(pkg):
        for node in ast.walk(tree):
            name = (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
                    else node.name if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else None)
            if name:
                low = name.lower()
                hit = [b for b in BANNED_NAME_PARTS if b in low]
                assert not hit, f"{pkg}/{f.name}: '{name}' looks like an order/broker path; {pkg} is research only"


@pytest.mark.parametrize("pkg", sorted(PACKAGES))
def test_cli_has_no_live_command(pkg):
    src = (ROOT / pkg / "__main__.py").read_text(encoding="utf-8").lower()
    for word in ("live", "order", "broker"):
        assert f'"{word}' not in src and f"'{word}" not in src, f"{pkg} CLI exposes a '{word}' command"
