#!/usr/bin/env bash
# Delete EVERYTHING this project created in AWS (instance + volume, security group,
# key pair, idle alarm, budget) and the GitHub webhook. Run when the project is graded.
source "$(dirname "$0")/lib.sh"
read -r -p "Terminate $INSTANCE_ID and delete all project resources? [y/N] " ok; [ "$ok" = y ] || exit 1
REPO=$(github_repo)
for id in $(gh api "repos/$REPO/hooks" --jq '.[] | select(.config.url | test("/github-webhook/$")) | .id'); do
  gh api -X DELETE "repos/$REPO/hooks/$id" && echo "deleted webhook $id"
done
aws cloudwatch delete-alarms --alarm-names "$PROJECT-idle-stop" || true
ACC=$(aws sts get-caller-identity --query Account --output text)
aws budgets delete-budget --account-id "$ACC" --budget-name "$PROJECT" 2>/dev/null || true
aws ec2 terminate-instances --instance-ids "$INSTANCE_ID" >/dev/null && aws ec2 wait instance-terminated --instance-ids "$INSTANCE_ID"
echo "instance terminated (its volume is deleted with it)"
for _ in 1 2 3 4 5 6; do aws ec2 delete-security-group --group-id "$SG_ID" 2>/dev/null && break; sleep 10; done
aws ec2 delete-key-pair --key-name "$KEY_NAME"
rm -f "$STATE/instance.env" "$KEY_FILE" "$STATE/known_hosts"
echo "All AWS resources removed."
