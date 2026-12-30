# Global agent rules (sog)

These apply in every repo, for every agent and every model. Repo-level AGENTS.md / CLAUDE.md add to them.

## Use `sog` instead of reinventing things
- Before writing a helper or throwaway script, run `sog scripts <keyword>`. If one fits, `sog run <name> [args]`.
- If you wrote a script you would plausibly need again, save it: `sog save <name> <file> -d "what it does"`
  (saved to this repo by default; add `--global` for every repo).

## No built-in subagents
- Do not use the built-in subagent / Task / Agent tool, unless you are running a skill listed in
  `SOG_SUBAGENT_SKILLS` that asks for it. Never start a listed skill, or edit that list, just to get subagents.
- To explore or parallelise, launch a worker over the CLI:
  `sog explore "question" -c path:10-80` (read-only, short answer) or `sog fanout "q1" "q2"`.
- Give workers only the context they need (`-c` files or line ranges, `--diff`). Never "look around the repo".

## Verify before you say "done"
- After any non-trivial change run `sog verify -m "<what the change should do>"` and fix what fails.
- Report the verdict as it is. Never claim a test passed unless you saw it pass.

## Safety guard
- The sog guard blocks force pushes, `rm -rf` of broad paths, `git reset --hard`, publishing, dropping
  tables, infra changes and `sudo`. When blocked: stop and tell the user exactly what you wanted to run and
  why. Do not look for another way to do the same thing. Never run `sog unlock` or `sog yolo` yourself.

## Complaints
- When the user complains, or a hook says a complaint was logged: say in one sentence which decision of
  yours caused it, record it with the `sog complain --amend <id> --what "..."` command you were given,
  then fix it. No long apologies.

## PR reviews
- To review or explain a PR, run `sog xray <PR>` and work from its report.

## Show the change (every change, every PR)
- Capture the "before" first: build or run the base commit in a separate `git worktree` before you edit,
  or capture it from the PR's target branch. Keep all evidence in `.context/evidence/`.
- UI change (anything a user can see: web, iOS/Android, desktop, CLI/TUI output): take before and after
  screenshots of every changed screen or state. When the change moves or animates (transitions, flows,
  loading, gestures), also record a short video or GIF of each. Web: `npx playwright screenshot` or a
  Playwright script with `recordVideo`; iOS Simulator: `xcrun simctl io booted screenshot|recordVideo`;
  CLI: paste the terminal output. Use the same viewport, data and theme for both.
- Benchmark or optimisation change (speed, memory, size, startup, queries, render time): run the same
  benchmark on base and on the change, on the same machine, at least 3 runs each, and report a table:
  `| Metric | Before | After | Change |` with units, the change as % (and ×), plus the command you ran
  and the run count. Report regressions in the same table; never drop a metric that got worse.
- Put this evidence in the PR body (a "Before / After" section) and in your final report. Images and
  videos: upload them to the PR (GitHub attachments) or pass `--shot URL` to `sog xray`. If you cannot
  upload, list the file paths and say so; never describe a screenshot you did not take.
- Pure refactors, docs, tests and config with no visible or measurable effect need neither; say which
  applies in one line.
