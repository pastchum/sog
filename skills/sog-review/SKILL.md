---
name: sog-review
description: Review finished agent sessions for token waste, delegation, prompting and quality, and turn the results into a ranked to-do list. Use when the user asks to review a session, asks how to cut tokens or cost, asks why a session was slow or expensive, asks how to prompt or delegate better, mentions `sog review` / `sog todo`, or asks what to improve in their agent workflow.
---

# sog review

Each session gets reviewed after it ends, and the reviews add up to one list of things to change.

```bash
sog review                    # latest session (not this one): metrics + reviewer findings
sog review 7742aa35           # a specific session (id prefix or transcript path)
sog review --no-llm           # metrics and automatic flags only. Free and instant
sog review --batch --since 7d # every session in the last week (add --no-llm for a cheap sweep)
sog reviews                   # list reviewed sessions      sog reviews stats   # aggregate numbers
sog todo                      # ranked list of what to change   sog todo done 2   sog todo --refresh
sog reviews distill --apply   # recurring findings → AGENTS.md learned rules
```

## What it measures (no model call)
Tokens (input / cache read / cache write / output), cache hit rate, peak context, compactions, tool outputs
≥20k chars, files read 3 or more times, failed calls and near-verbatim retries, read/search calls made one per turn
that could have gone out as one parallel batch, built-in subagents vs `sog` workers, edits without `sog verify`,
ad-hoc scripts written without checking `sog scripts`, and user corrections.

## Then the reviewer (SOG_REVIEWER, default smart)
The reviewer gets only the metrics, the flags and a compressed timeline, never the raw transcript. It returns
findings with evidence (tool call numbers), a concrete "better", estimated savings, prompting tips for the
user, proposed rules and scripts worth saving.

## Automatic (Claude Code, via `sog install`)
- `SessionEnd` → `sog review --hook claude`: checks the session size, then reviews it in a detached
  background process. Sessions under `SOG_REVIEW_MIN_CALLS` tool calls and sog's own worker sessions
  are skipped.
- After every `SOG_TODO_EVERY` new reviews, the to-do list is rebuilt.
- `SessionStart` → `sog todo --hook claude`: shows *you* a one-line notice when a new list is ready. It
  costs no model tokens.
- Turn it off with `SOG_REVIEW_AUTO=0`. For desktop notifications, set `SOG_REVIEW_NOTIFY=1` (macOS).
- Codex / others: run `sog review --batch --since 1d` yourself, or from cron.

## When you (the agent) are asked to review
Run the command and report its findings as they are. Don't re-review the transcript by hand; that
costs the tokens this tool is meant to save. Act on a finding only if the user asks.
