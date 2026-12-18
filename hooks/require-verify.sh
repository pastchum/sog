#!/usr/bin/env bash
# PreToolUse(Bash): block `git commit` when no `sog verify` ran for this repo after the last edit.
# shortcut: matches the repo by its path in the verify-judge brief, and misses `git -C <dir> commit`.
in=$(cat)
cmd=$(jq -r '.tool_input.command // ""' <<<"$in")
grep -qE '(^|[;&|(] *)git( -c [^ ]+)* commit\b' <<<"$cmd" || exit 0
cwd=$(jq -r '.cwd // "."' <<<"$in")
top=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || exit 0

# Newest mtime among the files this commit would carry (staged + unstaged vs HEAD).
newest_edit=0
while IFS= read -r f; do
  [ -f "$top/$f" ] || continue
  m=$(stat -f %m "$top/$f")
  [ "$m" -gt "$newest_edit" ] && newest_edit=$m
done < <(git -C "$top" diff --name-only HEAD 2>/dev/null; git -C "$top" ls-files --others --exclude-standard)
[ "$newest_edit" -eq 0 ] && exit 0

runs="${SOG_RUNS_DIR:-$HOME/.local/state/sog/runs}"
last_verify=$(grep -lF "$top" "$runs"/*-verify-judge-*.brief.md 2>/dev/null | xargs ls -t 2>/dev/null | head -1)
if [ -n "$last_verify" ] && [ "$(stat -f %m "$last_verify")" -ge "$newest_edit" ]; then
  exit 0
fi
echo "Blocked: no sog verify run in $top since your last edit. Run sog verify -m \"<what the change should do>\" after your last edit, then commit." >&2
exit 2
