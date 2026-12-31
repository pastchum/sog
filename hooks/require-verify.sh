#!/usr/bin/env bash
# PreToolUse(Bash): block `git commit` when no `sog verify` ran for this repo after the last edit.
# Matches the repo by the verified_repo file each finished run writes; the verdict is not checked.
# shortcut: misses `git -C <dir> commit`, fix if agents start using it.
in=$(cat)
cmd=$(jq -r '.tool_input.command // ""' <<<"$in")
grep -qE '(^|[;&|(] *)git( -c [^ ]+)* commit\b' <<<"$cmd" || exit 0
cwd=$(jq -r '.cwd // "."' <<<"$in")
top=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || exit 0

# GNU stat first: on Linux, macOS's `stat -f` means something else and prints junk.
mtime() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1"; }

# Newest mtime among the files this commit would carry (staged + unstaged vs HEAD).
newest_edit=0
while IFS= read -r f; do
  [ -f "$top/$f" ] || continue
  m=$(mtime "$top/$f")
  [ "$m" -gt "$newest_edit" ] && newest_edit=$m
done < <(git -C "$top" diff --name-only HEAD 2>/dev/null; git -C "$top" ls-files --others --exclude-standard)
[ "$newest_edit" -eq 0 ] && exit 0

state="${SOG_STATE:-${XDG_STATE_HOME:-$HOME/.local/state}/sog}"
# xargs -r: with no match, GNU xargs would otherwise run ls on the current folder.
# grep -r, not a glob: run folders are named after the repo, and * skips dot-folders such as .sog-<time>.
last_verify=$(grep -rlxF --null --include=verified_repo "$top" "$state/verify" 2>/dev/null | xargs -0 -r ls -t 2>/dev/null | head -1)
if [ -n "$last_verify" ] && [ "$(mtime "$last_verify")" -ge "$newest_edit" ]; then
  exit 0
fi
echo "Blocked: no sog verify run in $top since your last edit. Run sog verify -m \"<what the change should do>\" after your last edit, then commit." >&2
exit 2
