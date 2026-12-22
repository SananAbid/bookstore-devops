#!/usr/bin/env bash
# Create or update the GitHub push webhook to point at the instance's current public IP.
# (The IP changes after every stop/start because no Elastic IP is used - EIPs bill while stopped.)
source "$(dirname "$0")/lib.sh"
REPO=$(github_repo)
URL="http://$(public_ip):8080/github-webhook/"
HOOK_ID=$(gh api "repos/$REPO/hooks" --jq '.[] | select(.config.url | test("/github-webhook/$")) | .id' | head -1)
if [ -n "$HOOK_ID" ]; then
  gh api -X PATCH "repos/$REPO/hooks/$HOOK_ID" -f "config[url]=$URL" -f "config[content_type]=json" \
     -F active=true -f "events[]=push" --jq '"updated webhook \(.id) -> \(.config.url)"'
else
  gh api -X POST "repos/$REPO/hooks" -f name=web -f "config[url]=$URL" -f "config[content_type]=json" \
     -f "config[insecure_ssl]=0" -F active=true -f "events[]=push" --jq '"created webhook \(.id) -> \(.config.url)"'
fi
