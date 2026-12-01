---
name: sog-verify
description: Verify a change with a director/worker pipeline (a smart model plans concrete checks, cheap models execute them in parallel, the smart model judges the evidence). Use after finishing any non-trivial code change, before saying a task is done, before committing or opening a PR, or when the user asks to verify, test or double-check work.
---

# sog verify

Don't grade your own work. Run:

```bash
sog verify -m "what the change is supposed to do, in one or two sentences"
```

What happens:
1. The director (config `SOG_SMART`, e.g. Opus) reads the diff and plans ≤6 small, mechanical checks:
   does it do what it claims, regressions in callers, the existing tests, edge cases.
2. Workers (config `SOG_FAST`, e.g. Haiku) run one check each, in parallel. They may run commands but not edit.
3. The director judges the evidence and treats a "pass" with no evidence as unclear.

Exit codes: `0` pass · `1` fail · `3` needs attention. Report: `~/.local/state/sog/verify/<repo>-<time>/report.md`.

Options: `--staged` (only staged changes), `--base origin/develop`, `-n 10` (more checks),
`--fast codex:gpt-5-mini --smart claude:opus` (override models), `--json`.

## After it runs

- **fail**: fix the cause, then re-run. Don't weaken or delete the check's test to get a pass.
- **needs_attention / unclear**: do what the judge says under "Unclear" (often a missing command or dependency), or check it yourself.
- **gaps**: mention them to the user. These were not verified.
- Quote the verdict line to the user as it is.
