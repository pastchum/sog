---
name: sog-delegate
description: Launch other agents as CLI processes (sog explore / sog fanout / sog agent) instead of built-in subagents or the Task tool. Use whenever you would spawn a subagent, need to search or understand a large part of the codebase, want parallel research, or want a cheaper model to do a bounded job.
---

# Delegate over the CLI, not with subagents

Built-in subagents are off, except while a skill listed in `SOG_SUBAGENT_SKILLS` runs. Launch workers as separate CLI processes instead. You choose exactly what
context they get and which model runs them, and only their final answer comes back into your context.

## Pick the command

| situation | command |
|---|---|
| one question about the code | `sog explore "Where is auth token refresh handled and what calls it?"` |
| several independent questions | `sog fanout "q1" "q2" "q3"` (run in parallel) |
| a bounded job that runs commands | `sog agent "run the db migration tests and summarise failures" --mode exec` |
| a bounded edit you'll review | `sog agent "add a --json flag to cmd/export.go" --mode write -r smart` |

## Pass context explicitly (this is the point)

```bash
sog explore "Does parseConfig handle missing keys?" -c src/config.ts:40-120 -c src/defaults.ts
sog agent "Write unit tests for the diff below" --diff -c tests/helpers.ts --mode write
```

- `-c path`, `-c path:START-END`, `-c 'src/**/*.go'`: give it what you already know so it doesn't re-explore.
- `--diff` attaches the current git diff.
- `-r fast|smart|explore` or `-r agent:model` (`-r codex:gpt-5-mini`, `-r claude:sonnet`). The roles are set in config.
- `--mode readonly` (default) / `exec` (may run commands, no edits) / `write`.

## Rules

- Write the task as if for a capable stranger. Say what you need back and in what form ("list file:line refs", "max 10 bullets").
- Don't delegate what you can do in one or two reads; process startup costs a few seconds.
- Treat worker output as evidence to check, not as truth. Re-read any line it cites before you rely on it.
- Briefs and outputs are logged in `~/.local/state/sog/runs/` if you need to debug a worker.
