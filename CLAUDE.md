# Prop-Firm-Trading-bot-options-

Research and simulation for futures prop-firm accounts. Nothing here trades: no broker code, no orders, no keys.

- `topstep_sim/`: Topstep 50K Combine + XFA Monte Carlo simulator (README section, spec in `docs/topstep-50k-spec.md`).
- `propbot/`: pre-registered research harness for an intraday futures strategy (PR #1, `propbot-research-harness`).
- `docs/topstep-rules-2026-12-18/`: Topstep help-center copies the rules come from. When Topstep changes a rule,
  fetch the page again into a new dated folder, update `topstep_sim/rules.py` with the file name in the comment, and
  add or change the test that pins the rule.
- Tests: `python -m pytest -q tests` (about 1 min; with `pytest-xdist` add `-n 4`). They also run on every pull request.

## Rules
- Simulation only. Every Topstep number lives in `topstep_sim/rules.py` with its source file; every modelling
  assumption goes in `ASSUMPTIONS` so it prints with each report.
- Conservative by default: unknown worst-open-loss is filled pessimistically; DLL/MLL ties count as an MLL touch;
  accounts still open at the end of the horizon can turn a PASS into `n/a`, never the other way round.
- `looks/access_log.csv` counts every look at a validation or holdout year: commit it, never delete a line.
- Dates need a four-digit year; anything else is refused, because a short year can slip past the lock.
- Backtests use 2021-2024 only; 2025-2026 is locked (vault rule). propbot refuses an `--end` in 2025+ and
  topstep_sim refuses trade logs with 2025+ trades; both open only with `--exam` (Python `exam=True`), Carter's OK only.
- Carter's gate: first-attempt pass > 70% and funded breach before the 2nd payout < 30%. Report, never auto-buy.
- $0 spend without Carter's OK. Decisions and results go to the Stock-Bots-Brain vault (`Research/Prop firm/`).
