#!/usr/bin/env bash
# Forward the NodePorts inside Minikube to your laptop (nothing but SSH/Jenkins is public):
#   http://localhost:30080 app   http://localhost:30030 Grafana   http://localhost:30090 Prometheus
source "$(dirname "$0")/lib.sh"
NODE=$(ssh_ec2 "sudo -u jenkins -H minikube ip")
echo "Tunnelling via $(public_ip) to Minikube node $NODE - Ctrl+C to close"
ssh -i "$KEY_FILE" -o UserKnownHostsFile="$STATE/known_hosts" -N \
  -L 30080:"$NODE":30080 -L 30030:"$NODE":30030 -L 30090:"$NODE":30090 "ubuntu@$(public_ip)"
