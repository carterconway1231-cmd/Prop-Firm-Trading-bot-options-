# Prop-Firm-Trading-bot-options-

Research and simulation for futures prop-firm accounts. Nothing here trades: no broker code, no orders, no keys.

- `topstep_sim/`: Topstep 50K Combine + XFA Monte Carlo simulator (README section, spec in `docs/topstep-50k-spec.md`).
- `propbot/`: pre-registered research harness for an intraday futures strategy (PR #1, `propbot-research-harness`).
- `docs/topstep-rules-2026-12-18/`: Topstep help-center copies the rules come from. When Topstep changes a rule, quote only the
  changed lines with a link in a new dated folder, update `topstep_sim/rules.py` with the file name in the comment, and
  add or change the test that pins the rule.
- `amtflow/`: Auction Market Theory / volume profile / order-flow research (NQ first). Read `docs/amtflow/JOURNAL.md` before any new
  test and `docs/amtflow/SPEC.md` before touching a rule. Needs `requirements-research.txt` (it pulls in `requirements.txt`).
- `feed/topstepx.py`: read-only TopstepX market data for `amtflow observe`, the only network code here (needs `requirements-feed.txt`). Only Carter runs it, on
  their own computer, never a cloud session. Two requests and two subscriptions; no account, order or position call may be added.
- `docs/topstep-rules-2026-12-24/automation-rules.md`: what a bot may do at Topstep and what its API offers, in short quotes with links. This repo is public: no full page
  copies, no account details, no vault results. The manual playbook is in the vault (`Research/Prop firm/`).
- Tests: `python -m pytest -q tests`. Run `tests/amtflow` and the rest side by side; each part takes about a minute.

## Rules
- Simulation only. Every Topstep number lives in `topstep_sim/rules.py` with its source file; every modelling
  assumption goes in `ASSUMPTIONS` so it prints with each report.
- Conservative by default: unknown worst-open-loss is filled pessimistically; DLL/MLL ties count as an MLL touch.
- Backtests use 2021-2024 only; 2025-2026 is locked (vault rule). propbot refuses an `--end` in 2025+ and
  topstep_sim refuses trade logs with 2025+ trades; both open only with `--exam` (Python `exam=True`), Carter's OK only.
- Carter's gate: first-attempt pass > 70% and funded breach before the 2nd payout < 30%. Report, never auto-buy.
- `amtflow` baseline is frozen (`amtflow/config/baseline.toml`, SHA-256 pinned by a test). A new idea is a new one-change file in
  `config/experiments/`. The first question (setup B, Price, NQ) and the sealed final 20% (`--final`) are asked once; `looks.jsonl` logs it.
- `amtflow` never gets a connected order adapter, a network call or a key without Carter's written OK for one named account and one risk
  file (Practice included). Orders may only come from the owner's own device; Topstep Live Funded accounts have no API.
- The 2026 tick tapes are for software checks and signal counts only, never profit. Synthetic results are never evidence.
- Licensed tick data stays outside the repo (ticksstart: research use only, no re-upload).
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
