"""propbot is research only (2026-12-19 safety audit): it backtests and simulates, and has no broker,
account or order-placing code path. These tests keep it that way. If a live path is ever added, it must
first get the same hard account pin as Copy-Cat (Robinhood account 955800222 only) and Carter's written
"go live", and these tests must be replaced on purpose, not loosened."""
import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "propbot"

# Every top-level module propbot may import: the standard library pieces it uses, pandas and numpy.
ALLOWED_IMPORTS = {
    "__future__", "argparse", "csv", "dataclasses", "datetime", "hashlib", "itertools", "json", "math",
    "pathlib", "sys", "tomllib", "numpy", "pandas",
}
# Fragments of names that would mean an order, broker or network path.
BANNED_NAME_PARTS = (
    "place_order", "submit_order", "order_buy", "order_sell", "send_order", "cancel_order", "broker",
    "robin_stocks", "robinhood", "alpaca", "ib_insync", "tradovate", "rithmic", "ninjatrader", "webhook",
)


def _sources():
    files = sorted(PKG.glob("*.py"))
    assert files, "propbot package not found"
    return [(f, ast.parse(f.read_text(), filename=str(f))) for f in files]


def test_propbot_imports_no_network_or_broker_library():
    for f, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:          # relative import inside propbot
                    continue
                mods = [(node.module or "").split(".")[0]]
            else:
                continue
            bad = [m for m in mods if m not in ALLOWED_IMPORTS]
            assert not bad, f"{f.name} imports {bad}; propbot is research only (no network/broker code)"


def test_propbot_has_no_order_placing_names():
    for f, tree in _sources():
        for node in ast.walk(tree):
            name = (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
                    else node.name if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else None)
            if name:
                low = name.lower()
                hit = [b for b in BANNED_NAME_PARTS if b in low]
                assert not hit, f"{f.name}: '{name}' looks like an order/broker path; propbot is research only"


def test_cli_has_no_live_command():
    src = (PKG / "__main__.py").read_text().lower()
    for word in ("live", "order", "broker"):
        assert f'"{word}' not in src and f"'{word}" not in src, f"propbot CLI exposes a '{word}' command"
