# Global agent rules (sog)

These apply in every repo, for every agent and every model. Repo-level AGENTS.md / CLAUDE.md add to them.

## Use `sog` instead of reinventing things
- Before writing a helper or throwaway script, run `sog scripts <keyword>`. If one fits, `sog run <name> [args]`.
- If you wrote a script you would plausibly need again, save it: `sog save <name> <file> -d "what it does"`
  (saved to this repo by default; add `--global` for every repo).

## No built-in subagents
- Do not use the built-in subagent / Task / Agent tool. To explore or parallelise, launch a worker over the CLI:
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

## Learned rules (from your complaints)
<!-- sog:learned:begin -->
- After a sog guard or permission block, do not run any variant of the command. Report the exact command and why you needed it, then stop. Run it again only after the user approves that exact command; an answer about scope or direction does not count as approval.
- Never read more than 200 lines of a file in one call, and never `cat` a whole source file. Find the symbols with `grep -n` (or `git ls-files | grep` for paths), then read ±20–40 lines around each hit with Read offset/limit or `sed -n`.
- Hand mapping work that spans 3 or more files to `sog explore`/`sog fanout` with tight `-c path:lines` context. The same goes for open-ended "how/where does X work" questions, research on third-party apps or docs, and inventories. Keep only the worker's answer and its file:line citations in main context.
- Delegate runtime/API probing that needs more than 2 probe-edit-run cycles, and any trace or log analysis, to a `sog agent` worker. Keep only its conclusion.
- Send independent read-only lookups (grep/sed/Read/gh) in one parallel batch, not one per turn. After two wrong guesses at a symbol, switch to `sog explore`.
- Never print raw bulk output into context. Write CI logs and large tool results to `.context/` and grep them. Filter listings with jq/`head -15`. Print at most 1,500 chars per generated artifact.
- For long reference documents (PDFs, specs, legal text), extract the text once to scratch and grep the headings. Print only the sections you will cite, never more than 100 lines at a time, or query them with `sog explore`.
- Before writing any helper, mock, fetch pipeline or extraction script, run `sog scripts <keyword>`. Once an ad-hoc script works and the task could recur, `sog save` it before using it again.
- Make source edits with the Edit tool, not sed, Python string replacement or line-number scripts. Scripted edits are fine only for mechanical renames across many files.
- Before the first edit, run `git status --short | head -20` and `git rev-parse -q --verify MERGE_HEAD`, and record HEAD. If the tree holds work you didn't create or a merge is in progress, edit in your own worktree. Put debug instrumentation only in a scratch worktree or untracked file.
- To compare against a baseline, use `git show HEAD:<path>` into a temp file or a separate `git worktree`. Never use `git stash` in a worktree, and never keep the only copy of a fix in untracked files.
- After the last code edit, rerun typecheck/build and the touched tests. If any edit came after sog verify's verdict, run `sog verify` again before committing.
- Run `sog verify -m "..."` once before every commit or PR that follows non-trivial edits. Call it directly, in the foreground with the Bash timeout set to 600000 or in the background while you wait for its notification. Quote its verdict in the report and the PR body.
- Before committing, check that HEAD still equals the HEAD you recorded at session start, and review `git status --short` and `git diff --cached --stat` path by path. If HEAD moved, stop and report.
- Never chain `git commit && git push`. Push in a separate call, only after `git show --stat HEAD` lists exactly your files, and only when the current prompt asks for a push. Otherwise report that the branch is unpushed.
- When a failure or review comment names a platform or configuration, build or test that exact configuration. If you change build config or routing, run the production build and check that the output files exist before opening a PR.
- Run the owning test class or suite of every new test; find it by grepping the enclosing struct/@Suite. Treat a run that executed 0 tests as a failure. Show each regression test failing without the fix, or state which platforms were not checked red.
- Only claim a flaky test is fixed after rerunning the same load repro that reproduced it, and report the pass count.
- Never edit source files while a build or test run is in progress. Rerun the owning tests for any edit made after a suite started.
- Before measuring a perf baseline, fetch the PR's target branch and rebase if it has commits that touch the same paths. Run benchmarks with any opt-in flag or env var the repo's AGENTS.md requires; a run without it does not count.
- For PR comment triage, first query reviewThreads (isResolved, isOutdated, path, line, body trimmed to about 300 chars). Fetch full bodies only for unresolved threads, and read only the cited range ±20 lines.
- Do not use the `timeout` shell command on macOS; use the Bash tool's timeout parameter. Wait for background work through its completion notification or a PID/sentinel file. Never poll with `sleep` or with a `pgrep -f` pattern that matches your own command. Report the result in the turn where it arrives.
- In shell commands: append `; echo EXIT=$?` when piping test or build output through tail/grep. Use `(cd dir && ...)` or absolute paths instead of a persistent `cd`. Quote globs, since the shell is zsh. When a script starts long-lived processes, give each run its own `mktemp -d` assigned in a separate statement.
- When the user asks a diagnostic "why" question, answer it and offer options without editing files. When the requested feature or branch isn't on the current checkout, fetch, check origin/main, then ask rather than surveying every branch.
- State every deviation in the final report: changes to shared infrastructure outside the task, substitute skills or tools, generated files patched by hand, videos rendered by a test host instead of recorded from the app, and bugs you found but left unfixed.
<!-- sog:learned:end -->
