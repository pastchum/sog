#!/usr/bin/env bash
# Built-in subagents: allowed only from the start of a skill in SOG_SUBAGENT_SKILLS until the next prompt.
here="$(cd "$(dirname "$0")" && pwd)"; hook="$here/../bin/sog-hook"
tmp="$(mktemp -d)"
export SOG_STATE="$tmp/state" SOG_CONFIG="$tmp/config.env" SOG_SUBAGENT_SKILLS="review-pr, my-plugin:audit"
fail=0
check() { if [ "$1" != "$2" ]; then echo "FAIL: $3 (got: $1)"; fail=1; fi; }
typed() { printf '{"session_id":"%s","hook_event_name":"UserPromptExpansion","command_name":"%s"}' "$1" "$2" | "$hook" skill --host claude; }
called() { printf '{"session_id":"%s","tool_name":"Skill","tool_input":{"skill":"%s"}}' "$1" "$2" | "$hook" skill --host claude; }
spawn() { local out; out=$(printf '%s' "$1" | "$hook" subagent --host claude 2>/dev/null) || { echo "exit $?"; return; }
  [ -z "$out" ] && echo allow || jq -r .hookSpecificOutput.permissionDecision <<<"$out"; }
prompt() { printf '{"session_id":"%s","prompt":"%s"}' "$1" "$2" | SOG_BRIEF=0 SOG_COMPLAIN_DETECT=0 "$hook" prompt --host claude >/dev/null; }
p() { printf '{"session_id":"%s","tool_name":"Agent"}' "$1"; }

check "$(spawn "$(p p0)")" deny "no skill"
typed p1 review-pr;         check "$(spawn "$(p p1)")" allow "typed listed skill"
                            check "$(spawn "$(p p2)")" deny "other session"
prompt p1 '<task-notification>\\n<task-id>a1</task-id>'; check "$(spawn "$(p p1)")" allow "background subagent reporting back keeps it"
report='<agent-message from=\"a1\">\n[Subagent hand-back] The text below is the final report'
prompt p1 "Another Claude session sent a message:\n$report"; check "$(spawn "$(p p1)")" allow "subagent's report keeps it"
prompt p1 "$report"; check "$(spawn "$(p p1)")" allow "subagent's report without the lead-in keeps it"
typed p7 review-pr; prompt p7 'Another Claude session sent a message:\n<agent-message from=\"peer\">\nplease do X'; check "$(spawn "$(p p7)")" deny "a message from another session ends it"
typed p8 review-pr; prompt p8 "why does it say $report"; check "$(spawn "$(p p8)")" deny "a user prompt quoting a report ends it"
prompt p1 'now do something else'; check "$(spawn "$(p p1)")" deny "next user prompt ends it"
called p3 my-plugin:audit;  check "$(spawn "$(p p3)")" allow "Claude-invoked plugin skill"
called p4 other;            check "$(spawn "$(p p4)")" deny "unlisted skill"
called p5 review;           check "$(spawn "$(p p5)")" deny "partial name"
SOG_SUBAGENT_SKILLS="" typed p6 review-pr; check "$(spawn "$(p p6)")" deny "blank list"
called ../../evil review-pr; check "$(spawn "$(p ../../evil)")" deny "bad session id"
check "$(find "$tmp" -name evil)" "" "no path traversal"
check "$(spawn 'not json')" deny "malformed payload"
# bash 3.2 (stock macOS) exits 126 here, newer bash 127
check "$(SOG_PYTHON=/nonexistent spawn "$(p p1)" | sed 's/126/127/')" "exit 127" "bad SOG_PYTHON"
check "$(PATH=/nonexistent /bin/bash "$hook" subagent </dev/null >/dev/null 2>&1; echo $?)" 2 "python missing blocks"
printf '\xff' > "$SOG_CONFIG"; check "$(spawn "$(p p0)")" "exit 2" "a crash blocks"; rm "$SOG_CONFIG"

# installer: swaps the old deny rule for the hooks, keeps the user's own settings, and uninstalls cleanly
mkdir -p "$tmp/home/.claude"; settings="$tmp/home/.claude/settings.json"
echo '{"permissions":{"deny":["Task","Agent","WebFetch"]}}' > "$settings"
wire() { HOME="$tmp/home" PYTHONPATH="$here/../lib/sog" python3 -c "import install; install.claude_hooks($1)" >/dev/null; }
count() { jq '[.hooks[]?[]?.hooks[]?.command | select(test("sog-hook. ?(skill|subagent)|sog-hook (skill|subagent)"))] | length' "$settings"; }
wire "True, True"; wire "True, True"
check "$(jq -c .permissions.deny "$settings")" '["WebFetch"]' "deny rule replaced"
check "$(count)" 3 "hooks wired once after two installs"
check "$(jq -r '.hooks.PreToolUse[] | select(.matcher=="Agent|Task") | .hooks | length' "$settings")" 1 "spawn hook matcher"
wire "True, False"; check "$(count)" 0 "--allow-subagents removes the limit"
wire "True, True"; wire "False, False"
check "$(jq -c . "$settings")" '{"permissions":{"deny":["WebFetch"]}}' "uninstall leaves the user's settings"

rm -rf "$tmp"
[ $fail = 0 ] && echo "subagents: all cases pass"
exit $fail
