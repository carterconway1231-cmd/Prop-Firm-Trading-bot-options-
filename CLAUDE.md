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

## Working rules (Carter, every session)

- Never apologize for a mistake, just fix it.
- When something is needed from Carter, give simple numbered step-by-step directions.
- Never compact. Never keep working above 300-400k tokens: as a chat gets long (about 300k), use the `handoff`
  skill without being asked, then continue in a fresh task from that handoff.
- Large or complicated work: plan mode first, without being asked (`plan-first` skill).
- Use the fewest skills, connectors, MCP servers and plugins the task needs.
- Keep this file concise and descriptive, 50-100 lines.

## Layout

| Path | What |
|---|---|
| `topstep_sim/rules.py`, `engine.py` | Topstep rules with their source files; the simulated account |
| `topstep_sim/inputs.py`, `optimize.py`, `report.py` | trade inputs, sizing search, report pages |
| `propbot/data.py`, `engine.py`, `strategies.py` | bars, backtest engine, strategies |
| `propbot/research.py`, `lifecycle.py`, `overfit/` | grid, validation and holdout steps; evaluation Monte Carlo; overfitting gate |
| `protocol.toml` | the pre-registered research protocol |
| `examples/` | sample trade logs and reports |

## Where things go (Carter's vault, repo `Stock-Bots-Brain`)

- Handoffs: `Manager/Handoff <date> <topic>.md`. Read the newest one on your topic before starting.
- Carter's decisions: `Decision log.md`. Things only Carter can do: `Carter to-do.md`, as numbered steps.
