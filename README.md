# sog

Skills, hooks and a CLI for coding agents that work the same way in **Claude Code, Codex, opencode and
Cursor**, whichever model is behind them. It's one git repo: clone it on every machine, run
`./install.sh`, and use `sog sync` to share what you add.

```
safety      guard hook blocks risky commands · `sog unlock 15m` (human only) · `sog yolo <agent>`
scripts     `sog scripts` / `sog run` / `sog save`, so agents stop rewriting the same helpers
delegate    `sog explore` / `sog fanout` / `sog agent`, workers launched over the CLI instead of subagents
verify      `sog verify`: a smart model plans checks, cheap models run them, the smart model judges
pr xray     `sog xray 123`: local HTML page (why/how/who/diagrams/pictures/regressions/tests/impact + 2-line TL;DR)
halstead    `sog halstead src/` · `sog halstead --diff`
review      SessionEnd hook reviews each session in the background → `sog todo` = ranked list of what to change
complaints  prompt hook logs your complaints → `sog complaints distill --apply` → rules in learned/rules.md (gitignored)
```

## Install (every machine)

```bash
# once: push this folder to a private repo of yours, then on each machine:
git clone git@github.com:<you>/sog.git ~/.sog
~/.sog/install.sh                     # wires up the agents it finds
~/.sog/install.sh --hosts claude,codex,opencode,cursor   # or pick explicitly
export PATH="$HOME/.local/bin:$PATH"  # if the installer tells you to
sog status
```

Requirements: `python3` ≥ 3.8 and `git`. Optional: `gh` (for `sog xray`), `npx` + Playwright (for xray screenshots).
Uninstall with `sog uninstall`. Every config file it edits is backed up first as `*.sog-bak-<time>`.

**After installing**
- **Codex**: open Codex and run `/hooks` once to trust the two sog hooks (Codex requires this).
- **Cursor**: there's no global rules file. Paste `AGENTS.md` into *Settings → Rules → User Rules* once.
  Skills and hooks are installed automatically.
- Restart any agent sessions that are already open.

### What goes where

| | Claude Code | Codex | opencode | Cursor |
|---|---|---|---|---|
| skills | `~/.claude/skills/` | `~/.codex/skills/`, `~/.agents/skills/` | `~/.config/opencode/skills/` | `~/.cursor/skills/` |
| global rules | `~/.claude/CLAUDE.md` → `@~/.sog/AGENTS.md` | `~/.codex/AGENTS.md` (managed block) | `~/.config/opencode/AGENTS.md` | manual (see above) |
| guard hook | `PreToolUse` | `PreToolUse` | plugin `tool.execute.before` | `beforeShellExecution` |
| complaint hook | `UserPromptSubmit` | `UserPromptSubmit` | plugin `chat.message` | `beforeSubmitPrompt` |
| built-in subagents | only while a skill in `SOG_SUBAGENT_SKILLS` runs (`PreToolUse`) | rule in AGENTS.md | rule in AGENTS.md | rule |

Skills are symlinks, so `git pull` in `~/.sog` updates them. The managed AGENTS.md copies for Codex and
opencode are refreshed by re-running `sog install`.

## Models (model-agnostic)

Roles are `agent[:model]` specs. Defaults are in `config/defaults.env`. Override per machine in
`~/.config/sog/config.env`, per repo in `<repo>/.sog/config.env`, or with env vars:

```bash
SOG_SMART=claude:opus          # director: plans checks, judges, writes xrays, distills complaints
SOG_FAST=codex:gpt-5-mini      # the "stupid" workers that run checks
SOG_EXPLORE=claude:haiku       # read-only explorers
```

How each CLI is launched headless (flags for read-only / exec / write / yolo) lives in
`config/agents.json`. When a CLI changes its flags, edit that one file. To add another agent (Gemini CLI,
Amp, Goose…), add an entry there.

## Safety: guard + unlock + yolo

The guard runs before every shell command and file edit and blocks:
`rm -r` of broad or absolute paths · force-push / pushes to main · `reset --hard`, `clean -f`,
`checkout .`, `branch -D` · `sudo` · `curl | sh` · DROP/TRUNCATE · `npm/cargo publish`, `gh pr merge`,
`gh release` · terraform/kubectl/helm changes · touching `~/.ssh`, `~/.aws` · editing the guard itself.

```bash
sog unlock                 # 15 min, all rules except "self"
sog unlock 1h git-force-push --repo   # just one rule, just this repo
sog unlock 10m self        # let an agent edit sog itself
sog lock                   # end early
sog guard-test "git push -f origin main"   # see what the guard says
sog guard-log              # recent blocks
sog yolo claude            # also: codex | opencode | cursor. No permission prompts, but the guard stays on
```

`sog unlock` refuses to run without a real terminal, or from inside an agent, and the guard blocks
agents from calling it. Unlocks expire on their own (max 8h). This is a **seatbelt, not a sandbox**: a
determined agent can obfuscate a command past regexes. Keep each agent's own sandbox on for anything
that matters. If sog itself crashes, the hook lets the action through and logs to
`~/.local/state/sog/hook-errors.log`.

## Script registry

```bash
sog scripts [keyword]      # repo scripts (.sog/scripts/) then global (scripts/)
sog run test-changed       # seeds: base-branch, changed-files, test-changed, repo-map, ctx-pack
sog save find-callers ./tmp/fc.py -d "list call sites of a function" --global
```

The `sog` skill and AGENTS.md tell agents to check the registry before writing throwaway scripts, and to save
the ones worth keeping.

## Delegation instead of subagents

```bash
sog explore "where is retry logic for webhooks?" -c src/webhooks/*.ts
sog fanout "how is auth tested?" "what calls BillingService.charge?" "where are feature flags read?"
sog agent "write tests for the diff" --diff --mode write -r smart
```

Each worker is a fresh headless CLI process. You decide exactly which files or line ranges it sees, which
model runs it, and whether it may write. Only its final answer comes back.

Honest trade-off: a CLI worker is *not* faster per task than a built-in subagent. It pays process
startup, and there's no shared prompt cache. What you gain is control: a smaller parent context, the
model you choose per job (cheap models for grunt work), and the same mechanism in every agent.
Briefs and outputs are logged under `~/.local/state/sog/runs/`.

In Claude Code, skills listed in `SOG_SUBAGENT_SKILLS` may still use built-in subagents. The permission
covers everything from the start of the skill until your next prompt.

## Verification

```bash
sog verify -m "adds CSV export to the reports page"
```
The director plans ≤6 mechanical checks (does it do what it claims, caller regressions, existing tests,
edge cases). Fast workers run them in parallel; they can run commands but not edit. The director then
judges the evidence and treats a pass without evidence as unclear. Exit code `0` pass, `1` fail,
`3` needs attention. The report is saved under `~/.local/state/sog/verify/`.

## PR xray

```bash
sog xray 123            # or a URL, or nothing for the current branch's PR
sog xray 123 --no-verify --shot http://localhost:3000/page
```
It fetches the PR head into a temporary worktree (your checkout is untouched), runs `sog verify` there,
computes the Halstead delta, and has the smart model write the analysis. The result is one
self-contained HTML page under `~/.local/state/sog/xray/`, opened in your browser, with a 2-line TL;DR in the
terminal. Diagrams use Mermaid from a CDN; offline you get the diagram source instead.

## Halstead

```bash
sog halstead src/ --top 20
sog halstead --diff                 # changed files: merge-base vs working tree
sog halstead --diff --max-delta 800 # exit 1 if total volume grows more (CI, pre-push)
```

## Complaints

Type `/complain the tests you wrote mock the thing under test` (or `complain: …`) in any agent. Messages
that just *sound* like complaints ("why did you…", "I told you…") are caught too; set
`SOG_COMPLAIN_DETECT=0` to turn that off. Each complaint is stored with repo, branch, commit, session and
the agent's last tool calls in `data/complaints/<machine>.jsonl`. In Claude Code and Codex the agent is
told to add one sentence naming the decision it made.

```bash
sog complaints              # list        sog complaints stats
sog complaints distill      # proposed rules (dry run)
sog complaints distill --apply && sog install   # rules → learned/rules.md → every agent on this machine
```

## Session reviews

```bash
sog review                      # latest session: metrics + reviewer findings with evidence
sog review --batch --since 7d --no-llm   # free sweep: tokens, cache, bloat, retries, delegation
sog reviews stats               # aggregate numbers across reviewed sessions
sog todo                        # ranked, deduped to-do built from the reviews · `sog todo done 2`
sog reviews distill --apply     # recurring findings → AGENTS.md learned rules
```
In Claude Code, `sog install` wires a `SessionEnd` hook that reviews sessions with at least
`SOG_REVIEW_MIN_CALLS` tool calls in a detached process, and rebuilds the to-do after every
`SOG_TODO_EVERY` reviews. A `SessionStart` hook shows you a one-line notice when a new list is ready. It
never enters the model's context. Turn it off with `SOG_REVIEW_AUTO=0`. Set `SOG_REVIEW_NOTIFY=1` for macOS
notifications, and `SOG_REVIEWER=claude:sonnet` for cheaper reviews.

## Sync across machines

```bash
sog sync     # on main: commits scripts, AGENTS.md, skills; pulls main; opens or updates a PR (needs `gh`)
```
Sync never pushes to main. Each machine gets its own `sog-sync/<random id>` branch; after its PR merges, run
`sog sync` again on every machine. Complaints, reviews and learned rules stay local (gitignored), as do unlock
state, logs and run transcripts (`~/.local/state/sog`).

## Layout

```
bin/sog, bin/sog-hook     entrypoints (bash → python, stdlib only)
lib/sog/                  cli, agents (adapter), guard, hookio, complain, delegate, verify, xray, halstead, install
config/                   defaults.env (roles), agents.json (CLI flags)
skills/                   SKILL.md per feature (Agent Skills standard)
scripts/                  global script registry
templates/xray.html       PR report page
hooks/opencode-sog.js     opencode plugin template
data/complaints/          complaint logs (gitignored, per machine)
AGENTS.md                 global rules (shared)
learned/rules.md          your learned rules (gitignored, per machine; installed next to AGENTS.md)
```
