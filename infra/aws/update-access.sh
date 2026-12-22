#!/usr/bin/env bash
# (Re)write the security group: SSH + Jenkins from your current public IP,
# Jenkins also from GitHub's webhook delivery ranges (api.github.com/meta "hooks").
# Re-run if your own IP changes.
source "$(dirname "$0")/lib.sh"
: "${SG_ID:?no security group yet - run provision.sh}"
ME="$(my_ip)/32"
HOOKS=$(curl -fsSL https://api.github.com/meta | python3 -c 'import json,sys; print(" ".join(c for c in json.load(sys.stdin)["hooks"] if ":" not in c))')
# drop existing ingress rules, then add the current set
OLD=$(aws ec2 describe-security-groups --group-ids "$SG_ID" --query 'SecurityGroups[0].IpPermissions' --output json)
[ "$OLD" != "[]" ] && aws ec2 revoke-security-group-ingress --group-id "$SG_ID" --ip-permissions "$OLD" >/dev/null
perm() { printf '{"IpProtocol":"tcp","FromPort":%s,"ToPort":%s,"IpRanges":[%s]}' "$1" "$1" "$2"; }
ranges() { local out=""; for c in "$@"; do out+="${out:+,}{\"CidrIp\":\"$c\",\"Description\":\"$DESC\"}"; done; echo "$out"; }
DESC="admin"; MINE=$(ranges "$ME")
DESC="github-webhooks"; GH=$(ranges $HOOKS)
aws ec2 authorize-security-group-ingress --group-id "$SG_ID" \
  --ip-permissions "[$(perm 22 "$MINE"),$(perm 8080 "$MINE,$GH")]" >/dev/null
echo "Security group $SG_ID: 22 <- $ME ; 8080 <- $ME + GitHub hooks ($HOOKS)"
