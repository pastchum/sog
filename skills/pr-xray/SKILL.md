---
name: pr-xray
description: Produce a visual PR report (why it was created, how it works, who needs it, mermaid diagrams, pictures, regressions checked, verification tests, impact, Halstead complexity delta, and a 2-line TL;DR) as a local HTML page. Use whenever the user asks to review, explain, summarise or xray a pull request or branch.
---

# PR xray

```bash
sog xray 123                          # PR #123 in the current repo
sog xray https://github.com/o/r/pull/123
sog xray                              # PR for the current branch (or local commits vs base if none)
sog xray 123 -R owner/repo            # another repo (no worktree, so no Halstead or verification)
sog xray 123 --no-verify              # faster: skip the worker-agent checks
sog xray 123 --shot http://localhost:3000/settings   # add screenshots (needs: npx playwright install chromium)
```

It fetches the PR head into a temporary git worktree (your checkout is untouched) and runs
`sog verify` there, so regressions and tests are actually executed. It computes Halstead volume
before/after per file, has the smart model write the analysis, and renders
`~/.local/state/sog/xray/<repo>-pr<N>-<time>/index.html`, which opens in the browser.

The terminal prints the 2-line TL;DR, risk level and verification verdict. Relay those to the user,
plus the path to the page. Re-render a saved report with `sog xray --from-json <report.json>`.

Needs `gh` (authenticated) for PR mode. Diagrams use Mermaid from a CDN; offline, the page shows the
diagram source instead.

When reviewing, use the report's "Where to look" and "Regressions" sections to decide what to read
yourself. Don't restate the whole report in chat.
