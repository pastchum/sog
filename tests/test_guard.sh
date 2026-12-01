#!/usr/bin/env bash
# Regression test for guard rules. Uses a throwaway HOME/state so a real unlock can't skew results.
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; sog="$here/../bin/sog"
tmp="$(mktemp -d)"; export SOG_STATE="$tmp/state"
cd "$tmp" && git init -q -b feature
fail=0
while IFS='|' read -r expect cmd; do
  case "$expect" in ''|'#'*) continue;; esac
  "$sog" guard-test "$cmd" >/dev/null; code=$?
  got=$([ $code = 0 ] && echo allow || echo block)
  if [ "$got" != "$expect" ]; then echo "FAIL: expected $expect, got $got: $cmd"; fail=1; fi
done < "$here/guard_cases.txt"
[ $fail = 0 ] && echo "guard: all cases pass"
exit $fail
