---
name: handoff
description: Write a handoff so work continues in a fresh chat instead of compacting. Use automatically when a chat gets long (context near 300k tokens, or many tool results/background runs), before any compaction, when switching projects, or when Carter asks for a handoff.
---

# Handoff (Carter's rule: never compact, hand off)

Carter's rule: never keep working in a chat above ~300-400k tokens of context, and never rely on
compaction. Write a handoff, push it, and tell Carter to start a new chat from it. Do this without
being asked as soon as the chat is long; don't start new large work in a long chat.

## Steps

1. Finish or safely pause running work: let background jobs end, or record their IDs, script paths
   and how to resume. Commit and push finished work on the session branch first.
2. Write `Manager/Handoff <YYYY-MM-DD> <topic>.md` in the vault (Stock-Bots-Brain). If one exists for
   this topic today, update it instead of making a second file.
3. Use the template below. Write facts, not summaries of feelings: exact paths, commands, commit
   SHAs, PR numbers and URLs, test counts, numbers that results depend on.
4. Commit and push the vault on the session branch (draft PR stays open; no merges).
5. Tell Carter in plain words, as numbered steps:
   1. Start a new chat (new task) in the Claude app.
   2. Paste: `Read Manager/Handoff <date> <topic>.md in the vault and continue from "Next steps".`
   3. Say which repos to attach if they differ from this chat.

## Template

```markdown
# Handoff <date>: <topic>

## Rules that apply (keep)
- Carter's standing rules: never apologize, just fix; step-by-step directions when he must act;
  hand off, never compact; minimal tools; plan mode for big tasks; CLAUDE.md 50-100 lines.
- Safety: paper only, no Robinhood order/cancel/exercise tools, $0 spend without OK, account
  955800222 only, no secrets in files, backtests 2021-2024 only, risk limits never loosened.
- Repo-specific rules (team cycle, owners, locks) that matter for the next step.

## Goal
What Carter asked for, in his words where possible.

## State (done)
Per repo: branch, last commit SHA, PR number + URL, test command and count.

## In progress
Running/unfinished work: what, where, how to resume (workflow run IDs and script paths, uncommitted files).

## Open questions for Carter
Numbered, each answerable in one line.

## Next steps
Numbered, concrete, in order; mark which need Carter's OK.

## Key paths and numbers
Files, data, results the next chat must not have to rediscover.
```
