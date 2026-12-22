#!/usr/bin/env bash
# Instance state + free-tier usage/credits, so you can see how close you are to the limits.
source "$(dirname "$0")/lib.sh"
aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].[InstanceId,InstanceType,State.Name,PublicIpAddress,LaunchTime]' --output table
aws freetier get-account-plan-state --region us-east-1 --output table 2>/dev/null || true
echo "Free-tier usage this month (EC2/EBS):"
aws freetier get-free-tier-usage --region us-east-1 \
  --filter '{"Dimensions":{"Key":"SERVICE","Values":["Amazon Elastic Compute Cloud - Compute","EC2 - Other"],"MatchOptions":["EQUALS"]}}' \
  --query 'freeTierUsages[].[service,usageType,actualUsageAmount,limit,unit]' --output table 2>/dev/null || echo "  (not available for this account type)"
