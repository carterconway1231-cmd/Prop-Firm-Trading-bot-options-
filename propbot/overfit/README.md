# propbot/overfit (vendored, 2026-12-21)

Byte-identical copies of the Stock-Bots-Brain vault files; nothing here was edited.

| File | Vault source |
|---|---|
| `gate.py` | `Tools/quant-library/gate.py` |
| `validation.py` | `Tools/quant-library/validation.py` |
| `book_methods.py` | `Tools/book-methods/book_methods.py` |

`__init__.py` is the only prop-side file: it puts this folder on `sys.path` so the vault's own
`import validation` / `from book_methods import ...` lines resolve here (validation.py's path to
`../book-methods` points at a folder that does not exist in prop; harmless).

`tests/test_overfit_vendor.py` pins each file's sha256. To refresh: copy the three files from the vault
and update the hashes in that test.

Report only: `python -m propbot grid` writes `results/grid_daily.csv` (T days x N variants, dev split) and
`results/grid_overfit.json` (PBO, DSR, SPA, MinTRL per market and overall). It never changes `passed`,
`candidates.json` or the gate.
