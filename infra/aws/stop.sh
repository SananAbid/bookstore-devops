#!/usr/bin/env bash
# Stop the instance: compute billing stops (only the 30 GB volume remains, within the free tier).
source "$(dirname "$0")/lib.sh"
aws ec2 stop-instances --instance-ids "$INSTANCE_ID" --query 'StoppingInstances[0].CurrentState.Name' --output text
aws ec2 wait instance-stopped --instance-ids "$INSTANCE_ID" && echo "stopped"
