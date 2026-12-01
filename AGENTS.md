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

## Learned rules (from your complaints)
<!-- sog:learned:begin -->
<!-- sog:learned:end -->
