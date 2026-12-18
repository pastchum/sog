#!/usr/bin/env bash
# PreToolUse(Read|Bash): block whole-file reads of files over 200 lines (AGENTS.md rule).
in=$(cat)
tool=$(jq -r '.tool_name' <<<"$in")
cwd=$(jq -r '.cwd // "."' <<<"$in")
max=200

block() {
  echo "Blocked: $1 has $2 lines. grep -n the symbols you need, then Read with offset/limit (±40 lines around each hit)." >&2
  exit 2
}
lines_of() { case "$1" in /*) p=$1 ;; *) p="$cwd/$1" ;; esac; [ -f "$p" ] && wc -l <"$p" | tr -d ' '; }

if [ "$tool" = Read ]; then
  [ "$(jq -r '.tool_input.limit // empty' <<<"$in")" ] && exit 0
  [ "$(jq -r '.tool_input.allow_large // false' <<<"$in")" = true ] && exit 0
  f=$(jq -r '.tool_input.file_path' <<<"$in")
  case "$f" in *.png|*.jpg|*.jpeg|*.gif|*.webp|*.pdf|*.ipynb) exit 0 ;; esac
  n=$(lines_of "$f"); [ "${n:-0}" -gt $max ] && block "$f" "$n"
  exit 0
fi

# Bash: a bare `cat <file>` whose output is not piped or redirected.
cmd=$(jq -r '.tool_input.command // ""' <<<"$in")
for f in $(grep -oE '(^|[;&(] *)cat +[^|<>;&)]+($|[;&)])' <<<"$cmd" | sed -E 's/^.*cat +//; s/[;&)]$//'); do
  case "$f" in -*) continue ;; esac
  n=$(lines_of "$f"); [ "${n:-0}" -gt $max ] && block "$f" "$n"
done
exit 0
