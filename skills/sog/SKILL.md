---
name: sog
description: Use the sog CLI and its reusable script registry. Use before writing any helper, one-off or throwaway script (check `sog scripts` first), after writing a script worth keeping (`sog save`), when a command is blocked by the sog guard, or when the user mentions sog, unlock or yolo.
---

# sog

`sog` is the user's CLI for every coding agent. It's on PATH on every machine they use.

## Before writing a script: check the registry

```bash
sog scripts            # list everything (repo scripts first, then global)
sog scripts test       # filter by keyword
sog run <name> [args]  # run one
```

Seed scripts you can rely on: `changed-files`, `base-branch`, `test-changed`, `repo-map`, `ctx-pack`.

## After writing a script you'd need again: save it

```bash
sog save <name> ./tmp/script.py -d "one line: what it does" -u "sog run <name> <args>"
sog save <name> ./tmp/script.sh -d "..." --global   # useful in every repo, synced to all machines
```

Save it if it's general (parsing logs, finding call sites, seeding test data, bumping versions). Don't save
one-off edits. Names: lowercase-with-dashes. Always give `-d`, because that's how the next agent finds it.

## When the guard blocks you

You'll see `[sog guard] Blocked (<rule>) …`. Stop. Tell the user the exact command and why you need it.
Don't rephrase the command, split it up, or use another tool to get the same effect. Only the user can run
`sog unlock` (in their own terminal). Never run `sog unlock` or `sog yolo` yourself.

## Other commands (each has its own skill)

| need | command |
|---|---|
| explore / parallel research | `sog explore`, `sog fanout`, `sog agent` (skill: sog-delegate) |
| check your work | `sog verify` (skill: sog-verify) |
| understand a PR | `sog xray` (skill: pr-xray) |
| complexity numbers | `sog halstead` (skill: halstead) |
| user complaint | `sog complain` (skill: complain) |
