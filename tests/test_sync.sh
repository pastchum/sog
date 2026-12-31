#!/usr/bin/env bash
# `sog sync` opens a PR and never touches main. Runs on a throwaway repo with a local "GitHub" and a stub `gh`.
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
export SOG_HOME="$tmp/home" SOG_STATE="$tmp/state" SOG_CONFIG="$tmp/config.env" FAKE="$tmp"
export GIT_CONFIG_GLOBAL="$tmp/gitconfig" GIT_CONFIG_NOSYSTEM=1
unset EMAIL GIT_AUTHOR_EMAIL GIT_COMMITTER_EMAIL
git config --global user.name t; git config --global user.email t@example.invalid
fail=0
check() { if [ "$1" != "$2" ]; then echo "FAIL: $3 (got: $1, want: $2)"; fail=1; fi; }
has() { case "$1" in *"$2"*) ;; *) echo "FAIL: $3 (got: $1)"; fail=1;; esac; }

mkdir "$tmp/bin"
cat > "$tmp/bin/gh" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "$FAKE/gh.log"
case "$1 $2" in
  "pr list") cat "$FAKE/open" 2>/dev/null || true;;
  "pr create") echo "https://github.com/t/sog/pull/1" | tee "$FAKE/open";;
esac
EOF
chmod +x "$tmp/bin/gh"; export PATH="$tmp/bin:$PATH"

server="$tmp/github.com/t/sog"  # not bare, so the test can merge PRs in it the way GitHub does
git init -q "$server"; git -C "$server" symbolic-ref HEAD refs/heads/main
mkdir "$server/scripts" "$server/skills"; touch "$server/scripts/s" "$server/skills/s" "$server/AGENTS.md"
echo data/ > "$server/.gitignore"
git -C "$server" add -A; git -C "$server" commit -qm init
git clone -q "$server" "$SOG_HOME"; cd "$SOG_HOME" || exit 1
mkdir data; echo private > data/log

sync() { python3 "$here/../lib/sog/cli.py" sync 2>&1; }
main() { git -C "$server" rev-parse main; }
pr() { git -C "$server" for-each-ref --format='%(refname:short)' refs/heads/sog-sync; }
merge() { # merge|squash: merge the PR on the server, then close it
  if [ "$1" = squash ]; then git -C "$server" merge -q --squash "$(pr)" >/dev/null; git -C "$server" commit -qm "sog sync (#1)"
  else git -C "$server" merge -q --no-ff -m merged "$(pr)"; fi
  rm "$tmp/open"; }
ahead() { git rev-list --count origin/main..HEAD; }

before="$(main)"
echo 1 > scripts/a
printf '#!/bin/sh\nexit 1\n' > .git/hooks/pre-commit; chmod +x .git/hooks/pre-commit
has "$(sync)" "commit failed" "stops when the commit fails"
check "$(pr)" "" "a failed commit sends nothing"
rm .git/hooks/pre-commit
has "$(sync)" "opened https://github.com/t/sog/pull/1" "first sync opens a PR"
check "$(main)" "$before" "sync leaves main alone"
check "$(git -C "$server" show "$(pr):scripts/a")" 1 "the PR has the change"
check "$(git -C "$server" ls-tree -r --name-only "$(pr)" | grep -c '^data/')" 0 "no personal data in the PR"
has "$(cat "$tmp/gh.log")" "--repo t/sog" "the PR goes to origin"
host="$(python3 -c 'import socket; print(socket.gethostname().split(".")[0])')"
check "$(pr | grep -Ec '^sog-sync/[0-9a-f]{8}$')" 1 "random branch id"
check "$( (pr; cat "$tmp/gh.log"; git log --format=%B "$before"..HEAD) | grep -cF -- "$host")" 0 "no hostname in the PR"

echo 2 > scripts/a
# main moves on, so without the check the rebase would rewrite the unmerged sync with a hostname email
git -C "$server" commit -q --allow-empty -m "main moves on"
head="$(git rev-parse HEAD)"; sent="$(git -C "$server" rev-parse "$(pr)")"
git config --global --unset user.email
has "$(sync)" "no name or email" "stops without a git email"
check "$(git rev-parse HEAD) $(git -C "$server" rev-parse "$(pr)")" "$head $sent" "changes and sends nothing without a git email"
git config --global user.email t@example.invalid
has "$(sync)" "updated https://github.com/t/sog/pull/1" "second sync updates the open PR"
check "$(git -C "$server" show "$(pr):scripts/a")" 2 "the open PR has the second change"
check "$(grep -c '^pr create' "$tmp/gh.log")" 1 "no second PR"

merge squash; echo 3 > scripts/a  # same file again: conflicts if the squashed syncs were replayed
has "$(sync)" "opened" "sync after a squash merge"
check "$(ahead)" 1 "squash-merged syncs are not sent again"
check "$(git -C "$server" show "$(pr):scripts/a")" 3 "new change after a squash merge"

merge merge; git -C "$server" branch -qD "$(pr)"  # GitHub can delete the branch on merge
has "$(sync)" "up to date" "nothing to send after a merge"
check "$(git rev-parse HEAD)" "$(main)" "local main matches after a merge"
echo 4 > scripts/a
has "$(sync)" "opened" "sync after the merged branch was deleted"

git commit -q --allow-empty -m "my own commit"; echo 5 > scripts/a; sync >/dev/null
has "$(git log --format=%s origin/main..HEAD)" "my own commit" "hand-written commits keep their message"

git -C "$server" checkout -q "$(pr)"; git -C "$server" commit -q --allow-empty -m "edited on GitHub"
git -C "$server" checkout -q main; edited="$(git -C "$server" rev-parse "$(pr)")"
echo 6 > scripts/a
has "$(sync)" "failed" "refuses to overwrite a PR edited on GitHub"
check "$(git -C "$server" rev-parse "$(pr)")" "$edited" "the edit survives"

git switch -qc wip; echo 7 > scripts/a; head="$(git rev-parse HEAD)"
has "$(sync)" "only runs on main" "stops on another branch"
check "$(git rev-parse HEAD)" "$head" "commits nothing on another branch"
git switch -q main

head="$(git rev-parse HEAD)"; git remote set-url origin https://gitlab.com/t/sog.git
has "$(sync)" "origin is https://gitlab.com/t/sog.git" "stops when origin is not GitHub"
check "$(git rev-parse HEAD)" "$head" "commits nothing when origin is not GitHub"

cd /; rm -rf "$tmp"
[ $fail = 0 ] && echo "sync: all cases pass"
exit $fail
