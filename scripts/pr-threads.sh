#!/usr/bin/env bash
# sog: fetch PR head; local-vs-origin divergence; unresolved reviewThreads (path,line,body[:300]) + conversation
# Usage: pr-threads.sh [PR]  — fetch PR head, show divergence, list unresolved review threads (bodies trimmed).
set -euo pipefail
PR=${1:-$(gh pr view --json number -q .number)}
read -r OWNER NAME < <(gh repo view --json owner,name -q '.owner.login+" "+.name')
HEAD_REF=$(gh pr view "$PR" --json headRefName -q .headRefName)
git fetch -q origin "$HEAD_REF"
echo "PR #$PR  head=$HEAD_REF  origin=$(git rev-parse --short "origin/$HEAD_REF")  local=$(git rev-parse --short HEAD)"
echo "ahead/behind origin: $(git rev-list --left-right --count HEAD..."origin/$HEAD_REF" | tr '\t' '/')"
gh api graphql -F owner="$OWNER" -F name="$NAME" -F pr="$PR" -f query='
query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
 reviewThreads(first:100){nodes{id isResolved isOutdated path line
  comments(first:20){nodes{databaseId author{login} body}}}}
 comments(last:30){nodes{author{login} body}}}}}' \
| jq -r '.data.repository.pullRequest as $p
 | ($p.reviewThreads.nodes[] | select(.isResolved|not)
   | "THREAD \(.id) \(.path):\(.line // "?") outdated=\(.isOutdated) root=\(.comments.nodes[0].databaseId)\n" +
     ([.comments.nodes[] | "  \(.author.login): \(.body[:300]|gsub("\n";" "))"]|join("\n"))),
   "--- conversation (last 30, trimmed) ---",
   ($p.comments.nodes[] | "  \(.author.login): \(.body[:300]|gsub("\n";" "))")'
