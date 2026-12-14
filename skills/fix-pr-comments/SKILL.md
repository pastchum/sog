---
name: fix-pr-comments
description: Triage the unresolved review threads on the current branch's PR, fix every valid one, run the owning tests, sog verify, commit, show the commit, push, then reply to and resolve the fixed threads. One prompt end to end. Use for /fix-pr-comments, "address the PR comments", "fix the review feedback and push". For explanation only, use triage-pr-comments instead.
---

# Fix PR comments (triage → fix → test → commit → push → resolve)

Invoking this skill is the user's approval to edit, commit, push this PR's branch, and reply to/resolve the
threads it fixes. Nothing beyond that: no force push, no rebase, no merge, no new PR, no other branches.

Arguments (optional): PR number, `--no-push` (stop after commit), `--only <n,...>` (thread numbers to fix).

## 1. Start state (one parallel batch)
- `git status --short | head -20`, `git rev-parse -q --verify MERGE_HEAD`, record `HEAD`.
- `sog run pr-threads [PR]` (saved global script, `~/.sog/scripts/pr-threads.sh`) — fetches the PR head and prints local/origin divergence plus unresolved threads
  (bodies trimmed to 300 chars). Origin is authoritative: if local is behind, `git pull --ff-only`; if it
  diverged, or the tree is dirty with work you didn't make, stop and report.
- Fetch a full comment body only for a thread whose trimmed body isn't enough.

## 2. Triage
For each unresolved thread, read the cited range ±20–40 lines in the current tree and classify:
`Valid` · `Partially valid` · `Invalid` · `Outdated/already addressed`, with a `path:line` reason.
Print a short table (`# | path:line | verdict | planned fix`) and continue without waiting.
Hand mapping that spans 3+ files to `sog explore` with tight `-c` context.

## 3. Fix
- Fix every `Valid` / `Partially valid` thread (or only `--only`), with the Edit tool. Smallest change that
  resolves it; apply it on every surface the concept lives on (per the repo's AGENTS.md), not just the
  commented file.
- Don't touch Invalid/Outdated threads' code.

## 4. Test and verify
- Find the owning test suite of each touched file (grep the enclosing `@Suite`/struct/class/describe) and
  run it. A run that executes 0 tests is a failure. Pipe through tail with `; echo EXIT=$?`.
- Add a regression test when a thread reports a bug; show it red without the fix if feasible.
- Typecheck/build, then `sog verify -m "<what the fixes should do>"` (Bash timeout 600000). Fix what fails.
  If you edit after the verdict, run it again.

## 5. Commit and push
- Confirm HEAD still equals the recorded HEAD (plus nothing else). Review `git status --short` and
  `git diff --cached --stat` path by path; stage only your files.
- One commit: `Address review: <summary>` with a bullet per thread, plus the attribution lines.
- Run `git show --stat HEAD` and include it in the report. If it lists exactly your files and not
  `--no-push`, push in a separate call (`git push`, never force). If anything is off, stop and report.

## 6. Reply and resolve
For each thread fixed and pushed:
- reply: `gh api repos/{owner}/{repo}/pulls/<PR>/comments/<root>/replies -f body="Fixed in <sha>: <one line>"`
- resolve: `gh api graphql -f query='mutation{resolveReviewThread(input:{threadId:"<THREAD id>"}){thread{isResolved}}}'`
Invalid/Outdated threads: reply with the `path:line` reason, but leave them unresolved for the reviewer.

## 7. Report
Triage table, commit sha + `git show --stat HEAD`, tests run with pass counts, sog verify verdict verbatim,
threads resolved / replied-only / skipped, and any deviation (e.g. a fix left out, a platform not tested).
