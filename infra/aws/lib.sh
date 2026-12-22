#!/usr/bin/env bash
# Shared helpers for the AWS scripts. State lives in infra/aws/.state (git-ignored).
set -euo pipefail
AWS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$AWS_DIR/../.." && pwd)"
STATE="$AWS_DIR/.state"
mkdir -p "$STATE"; chmod 700 "$STATE"
source "$AWS_DIR/config.env"
[ -f "$STATE/instance.env" ] && source "$STATE/instance.env"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION" AWS_PAGER=""
KEY_NAME="${PROJECT}-key"
KEY_FILE="$STATE/${KEY_NAME}.pem"
SG_NAME="${PROJECT}-sg"

say()  { printf '\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[!] %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m[x] %s\033[0m\n' "$*" >&2; exit 1; }

save_state() { # key value
  touch "$STATE/instance.env"
  grep -v "^$1=" "$STATE/instance.env" > "$STATE/instance.env.tmp" || true
  echo "$1=$2" >> "$STATE/instance.env.tmp"; mv "$STATE/instance.env.tmp" "$STATE/instance.env"
  export "$1=$2"
}

# HOST_KIND=lightsail is used on accounts whose organisation policy blocks EC2 itself
# (e.g. AWS "Proof of Concept" project accounts) - Lightsail runs the same Ubuntu VM.
HOST_KIND=${HOST_KIND:-ec2}
LS_NAME="${PROJECT}-jenkins"

public_ip() {
  if [ "$HOST_KIND" = lightsail ]; then
    aws lightsail get-instance --instance-name "$LS_NAME" --query 'instance.publicIpAddress' --output text
  else
    aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
      --query 'Reservations[0].Instances[0].PublicIpAddress' --output text
  fi
}

my_ip() { curl -s https://checkip.amazonaws.com | tr -d '\n'; }

github_repo() {
  if [ -n "${GITHUB_REPO:-}" ]; then echo "$GITHUB_REPO"; return; fi
  git -C "$REPO_ROOT" remote get-url origin | sed -E 's#(git@github.com:|https://github.com/)##; s#\.git$##'
}

ssh_ec2() {
  ssh -i "$KEY_FILE" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$STATE/known_hosts" \
      -o ServerAliveInterval=30 -o ConnectTimeout=10 "ubuntu@$(public_ip)" "$@"
}

wait_ssh() {
  say "Waiting for SSH on $(public_ip)"
  for _ in $(seq 1 60); do ssh_ec2 true 2>/dev/null && return 0; sleep 5; done
  die "SSH did not come up"
}
