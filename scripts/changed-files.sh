#!/usr/bin/env bash
# sog: list files changed vs the base branch (committed + uncommitted + untracked), one per line
# usage: sog run changed-files [BASE] [--ext py,ts]
set -euo pipefail
base="${1:-}"; ext=""
[ "${base:-}" = "--ext" ] && { ext="$2"; base=""; }
[ "${2:-}" = "--ext" ] && ext="${3:-}"
[ -z "$base" ] && base=$(bash "$(dirname "$0")/base-branch.sh")
mb=$(git merge-base "$base" HEAD 2>/dev/null || echo "$base")
{ git diff --name-only "$mb"; git ls-files --others --exclude-standard; } | sort -u | while read -r f; do
  [ -e "$f" ] || continue
  if [ -n "$ext" ]; then
    case ",$ext," in *",${f##*.},"*) echo "$f";; esac
  else echo "$f"; fi
done
