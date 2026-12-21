"""Vendored vault overfitting report (2026-12-21). Report only: never a pass/fail, never changes the gate.

gate.py, validation.py and book_methods.py are byte-identical copies of the Stock-Bots-Brain vault's
Tools/quant-library/{gate,validation}.py and Tools/book-methods/book_methods.py (prop can't import the vault).
They import each other as top-level modules via sys.path hacks; putting this folder on sys.path keeps that
working without editing them. tests/test_overfit_vendor.py pins their sha256.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from gate import LockedDataError, format_report, overfit_report  # noqa: E402

__all__ = ["LockedDataError", "format_report", "overfit_report"]
