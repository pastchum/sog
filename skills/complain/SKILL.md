---
name: complain
description: Handle the user's complaints about agent decisions. Use when the user types /complain, starts a message with "complain:", is clearly frustrated with something you did (e.g. "why did you…", "I told you…", "stop doing…"), or when a hook message says a complaint was logged. Also for reviewing complaints or turning them into rules.
---

# Complaints

The user's complaints are the best signal for what agents keep getting wrong. A prompt hook logs them
automatically (`/complain …`, `complain: …`, or messages that read like complaints) to
`$SOG_HOME/data/complaints/<machine>.jsonl`, together with the repo, branch and your last tool calls.

## When a complaint comes in

1. In **one sentence**, name the decision you made that caused it, e.g. "I rewrote the config loader
   instead of adding the one missing key." No apology essay, no defending it.
2. Record that sentence on the logged complaint (the hook message gives you the id):
   ```bash
   sog complain --amend <id> --what "<that sentence>"
   ```
   If there was no hook message (some agents have no prompt hook), log it yourself:
   ```bash
   sog complain "<the user's complaint, in their words>" --what "<your decision>" --agent <your-agent-name>
   ```
3. Fix it, then continue the task.

## Reviewing complaints (when the user asks)

```bash
sog complaints                 # recent list
sog complaints --since 7d --repo myrepo
sog complaints stats           # by agent, repo, phrase
sog complaints distill         # smart model proposes rules for AGENTS.md (dry run)
sog complaints distill --apply # writes them into the "Learned rules" section
sog sync                       # commit + push so every machine gets them
```
