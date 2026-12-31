#!/usr/bin/env bash
# First-prompt brief: fires once per session, only under SOG_BRIEF_PATHS, only for missing items.
here="$(cd "$(dirname "$0")" && pwd)"; hook="$here/../bin/sog-hook"
st=$(mktemp -d); ws=$(mktemp -d)
mkdir -p "$ws/w/repo" && git -C "$ws/w/repo" init -q && git -C "$ws/w/repo" -c user.name=t -c user.email=t@t commit -q --allow-empty -m init
unset SOG_CHILD SOG_BRIEF   # sog workers set SOG_CHILD, which silences prompt hooks on purpose
mkdir -p "$ws/other/repo2" "$ws/w/empty" && git -C "$ws/other/repo2" init -q && git -C "$ws/w/empty" init -q
export SOG_STATE="$st" SOG_DATA="$st/data" SOG_BRIEF_PATHS="$ws/nope:$ws/w:$ws/other" SOG_COMPLAIN_DETECT=0
fail=0
run() { printf '{"cwd":"%s","session_id":"%s","prompt":"%s"}' "$1" "$2" "$3" | "$hook" prompt --host claude; }
check() { if [ "$1" != "$2" ]; then echo "FAIL: $3 (got: $1)"; fail=1; fi; }

out=$(run "$ws/w/repo" s1 "fix the link derivation issue in the canvas")
check "$(grep -c 'leaves unstated: delivery base files' <<<"$out")" 1 "vague first prompt briefs all three"
check "$(grep -c systemMessage <<<"$out")" 1 "user sees a note"
check "$(run "$ws/w/repo" s1 "and also fix the other thing please")" "" "second prompt is silent"
check "$(run "$ws/w/repo" s2 "Fix #922 off origin/staging in CanvasState.swift, commit don't push")" "" "complete prompt is silent"
check "$(run "$ws/w/repo" s3 "/fix-pr-comments do the thing now please")" "" "slash command is silent"
check "$(run "$ws" s4 "fix the link derivation issue in the canvas")" "" "outside SOG_BRIEF_PATHS is silent"
check "$(SOG_BRIEF=0 run "$ws/w/repo" s5 "fix the link derivation issue in the canvas")" "" "SOG_BRIEF=0 is silent"
out=$(run "$ws/w/repo" s6 "fix the link derivation in CanvasState.swift and push")
check "$(grep -c 'leaves unstated: base\.' <<<"$out")" 1 "only base missing"
check "$(run "$ws/other/repo2" s7 "fix the link derivation issue in the canvas" | grep -c 'sog brief')" 1 "third entry of SOG_BRIEF_PATHS matches"
check "$(run "$ws/w/empty" s8 "fix the link derivation issue in the canvas" | grep -c 'behind/ahead\|unknown')" 1 "unborn repo still briefs"
check "$(SOG_CHILD=1 run "$ws/w/repo" s9 "fix the link derivation issue in the canvas")" "" "sog workers (SOG_CHILD) are silent"
out=$(SOG_COMPLAIN_DETECT=1 run "$ws/w/repo" s10 "why did you ignore me, fix the link derivation issue in the canvas")
check "$(jq -r .hookSpecificOutput.additionalContext <<<"$out" | grep -c 'sog brief')" 1 "brief merges with complaint context in one JSON"
check "$(jq -e . <<<"$out" >/dev/null && echo ok)" ok "output is one valid JSON object"
check "$(ls "$st/brief" | grep -c '\.\.')" 0 "session ids are sanitised"
SOG_COMPLAIN_DETECT=0 run "$ws/w/repo" '../../evil' "fix the link derivation issue in the canvas" >/dev/null
check "$([ -e "$ws/evil" ] || [ -e "$st/evil" ] && echo leaked)" "" "no path traversal via session id"

rm -rf "$st" "$ws"
[ $fail = 0 ] && echo "brief: all cases pass"
exit $fail
