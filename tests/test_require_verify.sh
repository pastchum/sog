#!/usr/bin/env bash
# Commit hook: a finished `sog verify` of this exact repo, started after the last edit, unblocks the commit.
here="$(cd "$(dirname "$0")" && pwd)"; hook="$here/../hooks/require-verify.sh"
tmp=$(mktemp -d); export SOG_STATE="$tmp/my state"  # the space is deliberate
for r in app app-v1 .dot; do
  git init -q "$tmp/$r"; echo a > "$tmp/$r/f"; git -C "$tmp/$r" add f
  git -C "$tmp/$r" -c user.name=t -c user.email=t@t commit -qm init; echo b >> "$tmp/$r/f"
done
fail=0
check() { # expected exit, repo, description
  # run from inside the repo, as the agent's hooks do
  (cd "$tmp/$2" && jq -n --arg d "$tmp/$2" '{cwd:$d,tool_input:{command:"git add f && git commit -m x"}}' | "$hook" 2>/dev/null); code=$?
  if [ "$code" != "$1" ]; then echo "FAIL: $3 (exit $code, wanted $1)"; fail=1; fi
}
# Runs the real cmd_verify with the agents stubbed out. $2: pipeline result, $3: file "edited" mid-run.
verify() {
  (cd "$tmp/$1" && PYTHONPATH="$here/../lib/sog" python3 -c '
import json, os, sys, time, verify
def stub(*a, **k):
    if sys.argv[2]:
        os.utime(sys.argv[2], (time.time() + 5,) * 2)
    return json.loads(sys.argv[1])
verify.run_pipeline = stub
verify.cmd_verify(None, False, "", None, "smart", "fast", True, False)' "$2" "${3:-}" >/dev/null) \
    || { echo "FAIL: cmd_verify crashed"; fail=1; }
}
pass='{"checks":[],"results":[],"judgment":{"verdict":"pass"}}'
failed='{"checks":[],"results":[],"judgment":{"verdict":"fail"}}'

check 2 app "never verified blocks"
verify app '{"error":"director returned no checks","checks":[],"results":[]}'
check 2 app "a run that errored does not count"
verify app-v1 "$pass"
check 0 app-v1 "verified repo commits"
check 2 app "a repo whose path only starts the same does not count"
check 2 .dot "never verified dot-folder repo blocks"
verify .dot "$pass"
check 0 .dot "a repo in a dot-folder (such as ~/.sog) commits"
verify app "$failed"
check 0 app "verdict is ignored"
touch -t 203001010000 "$tmp/app/f"
check 2 app "edit after verify blocks"
verify app-v1 "$pass" "$tmp/app-v1/f"
check 2 app-v1 "edit during verify blocks"
[ $fail = 0 ] && echo "require-verify: all cases pass"
exit $fail
