#!/usr/bin/env bash
# Print one line per new comment, review comment, issue, pull request or push
# in the repository by anyone except the maintainer. Meant for Claude Code's
# Monitor tool (each line is an event); runs until stopped.
#
#   ./scripts/watch-repo.sh [SECONDS]   # poll interval, default 60
set -u

REPO=repos/tomwellnitz/Webasto-Next-Modbus
OWNER=tomwellnitz
INTERVAL=${1:-60}

heads() {
  gh api "$REPO/pulls?state=open" --jq '.[]|"\(.number) \(.head.sha[0:7]) \(.user.login)"' 2>/dev/null
}

prev=$(heads)
last=$(date -u +%Y-%m-%dT%H:%M:%SZ)
while true; do
  sleep "$INTERVAL"
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  new=".user.login!=\"$OWNER\" and .created_at > \"$last\""
  gh api "$REPO/issues/comments?since=$last" \
    --jq ".[]|select($new)|\"comment #\(.issue_url|split(\"/\")|last) by \(.user.login): \(.body[0:150]|gsub(\"\n\";\" \"))\"" 2>/dev/null || true
  gh api "$REPO/pulls/comments?since=$last" \
    --jq ".[]|select($new)|\"review comment #\(.pull_request_url|split(\"/\")|last) by \(.user.login)\"" 2>/dev/null || true
  gh api "$REPO/issues?state=all&since=$last" \
    --jq ".[]|select($new)|\"new \(if .pull_request then \"PR\" else \"issue\" end) #\(.number) by \(.user.login): \(.title)\"" 2>/dev/null || true
  cur=$(heads)
  # An empty list is usually a failed request; keep the old one then.
  if [ -n "$cur" ] || [ -z "$prev" ]; then
    comm -13 <(echo "$prev" | sort) <(echo "$cur" | sort) |
      awk -v owner="$OWNER" '$3!=owner{print "PR #"$1" new push (head "$2")"; fflush()}'
    prev=$cur
  fi
  last=$now
done
