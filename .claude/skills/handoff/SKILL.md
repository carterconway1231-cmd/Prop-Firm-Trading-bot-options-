---
name: handoff
description: "Long chat (about 300k tokens), switching chats or topics, before compaction, or Carter says handoff: saves all work and writes the vault note a fresh chat continues from. Do it without being asked."
---

# Handoff (Carter's rule: never compact, hand off)

Never keep working in a chat above about 300-400k tokens, and never rely on compaction. Don't start new large work in a long chat.

## Steps
1. **Finish or pause.** Let running jobs end, or write down their ids, script paths and how to resume. Stop nothing you didn't start. Turn off
   the check-ins this chat scheduled for itself, or they wake it next to the new chat.
2. **Save the work.** Commit and push every repo on its session branch, half-finished work too (start that commit with "WIP, not tested").
   Unpushed work disappears with the chat's machine.
3. **Write the note** `Manager/Handoff <YYYY-MM-DD> <topic>.md` in the vault, from the template. One note per topic and day: update it
   if it exists. Facts, not feelings: exact paths, commands, commits, pull request numbers, test counts, the numbers results depend on.
4. **Check the note.** Could a chat that knows nothing continue from it? Every claim marked checked or not checked. No keys, account
   numbers or private data.
5. **Decisions** go into `Decision log.md`, things only Carter can do into `Carter to-do.md` (`needs-carter` skill).
6. **Commit and push the vault**, draft pull request open. Nothing gets merged.
7. **Tell Carter**, as numbered steps, with the branch and pull request filled in, because a new chat looks at main first:
   1. Start a new chat in the Claude app with these repos: ...
   2. Paste this:
   ```text
   Read "Manager/Handoff <date> <topic>.md" in the vault (branch <branch>, pull request #<n>) and continue from "Next steps".
   ```

## Template
```markdown
# Handoff <date>: <topic>

## Goal
What Carter asked for, in Carter's words where possible.

## Rules that apply
Only the ones that matter for the next step: paper only, no order tools, $0, data lock, files or pull requests not to touch.

## Done
Per repo: branch, last commit, pull request number, the exact test command and its count.

## In progress
What, where, how to resume: job ids, script paths, uncommitted files. Is the old chat or another one still working on it?

## Decided
What was settled and why, so nobody asks again.

## Open questions for Carter
Numbered, each answerable in one line.

## Next steps
Numbered, concrete, in order. Mark the ones that need Carter's OK.

## Key paths and numbers
What the next chat must not have to find again.
```
