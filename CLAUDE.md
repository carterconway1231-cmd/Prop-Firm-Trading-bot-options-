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
