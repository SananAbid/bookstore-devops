#!/usr/bin/env bash
# Lightsail variant of the Jenkins host, for accounts whose organisation policy (SCP)
# denies EC2 API calls. Same Ubuntu 24.04 VM, same remote-setup.sh and JCasC.
#
#   infra/aws/lightsail.sh create     # key pair, instance, firewall (called by provision.sh)
#   infra/aws/lightsail.sh access     # re-apply firewall for your current IP
#   infra/aws/lightsail.sh stop|start # stop billing compute / resume (refreshes webhook)
#   infra/aws/lightsail.sh destroy    # delete instance + key pair
#   infra/aws/lightsail.sh status
#
# Full setup:  HOST_KIND=lightsail DOCKERHUB_USER=<user> infra/aws/provision.sh
source "$(dirname "$0")/lib.sh"
HOST_KIND=lightsail
# compute-optimised 4 vCPU / 8 GB (not burstable, so the HPA and load tests are not
# throttled by CPU credits); falls back to the 2 vCPU / 8 GB general-purpose plan
BUNDLES=${LS_BUNDLES:-"c_xlarge_1_0 large_3_0"}
ZONE=${LS_ZONE:-${AWS_REGION}a}

state_of() { aws lightsail get-instance --instance-name "$LS_NAME" --query 'instance.state.name' --output text 2>/dev/null || echo none; }

firewall() {
  local me hooks cidrs
  me="$(my_ip)/32"
  hooks=$(curl -fsSL https://api.github.com/meta | python3 -c 'import json,sys; print(",".join("\""+c+"\"" for c in json.load(sys.stdin)["hooks"] if ":" not in c))')
  cidrs="\"$me\",$hooks"
  aws lightsail put-instance-public-ports --instance-name "$LS_NAME" --port-infos \
    "[{\"fromPort\":22,\"toPort\":22,\"protocol\":\"tcp\",\"cidrs\":[\"$me\"]},{\"fromPort\":8080,\"toPort\":8080,\"protocol\":\"tcp\",\"cidrs\":[$cidrs]}]" >/dev/null
  echo "Firewall: 22 <- $me ; 8080 <- $me + GitHub hooks"
}

case "${1:-status}" in
create)
  save_state HOST_KIND lightsail
  if [ "$(state_of)" != none ]; then
    say "Lightsail instance $LS_NAME exists ($(state_of)) - reusing it"
  else
    say "Key pair $KEY_NAME"
    if [ ! -f "$KEY_FILE" ]; then
      aws lightsail delete-key-pair --key-pair-name "$KEY_NAME" >/dev/null 2>&1 || true
      aws lightsail create-key-pair --key-pair-name "$KEY_NAME" --query privateKeyBase64 --output text > "$KEY_FILE"
      chmod 600 "$KEY_FILE"
    fi
    for b in $BUNDLES; do
      say "Creating $LS_NAME ($b, ubuntu_24_04, $ZONE)"
      if aws lightsail create-instances --instance-names "$LS_NAME" --availability-zone "$ZONE" \
           --blueprint-id ubuntu_24_04 --bundle-id "$b" --key-pair-name "$KEY_NAME" \
           --tags key=Project,value="$PROJECT" >/dev/null; then
        save_state INSTANCE_TYPE "lightsail:$b"; break
      fi
      warn "bundle $b refused - trying the next one"
    done
    [ "$(state_of)" != none ] || die "Lightsail refused every bundle ($BUNDLES)"
  fi
  for _ in $(seq 1 60); do [ "$(state_of)" = running ] && break; sleep 5; done
  [ "$(state_of)" = running ] || die "instance did not reach running"
  firewall
  echo "Instance $LS_NAME at $(public_ip)"
  ;;
access) firewall ;;
stop)
  aws lightsail stop-instance --instance-name "$LS_NAME" >/dev/null
  for _ in $(seq 1 60); do [ "$(state_of)" = stopped ] && break; sleep 5; done
  echo "$(state_of) (a stopped Lightsail instance still bills for its disk; destroy when finished)"
  ;;
start)
  aws lightsail start-instance --instance-name "$LS_NAME" >/dev/null
  for _ in $(seq 1 60); do [ "$(state_of)" = running ] && break; sleep 5; done
  firewall; "$AWS_DIR/webhook.sh"; wait_ssh
  IP=$(public_ip)
  ssh_ec2 "sudo sed -i 's#^JENKINS_URL=.*#JENKINS_URL=http://$IP:8080/#' /etc/jenkins/secrets.env && sudo systemctl restart jenkins"
  echo "Jenkins: http://$IP:8080/"
  ;;
destroy)
  aws lightsail delete-instance --instance-name "$LS_NAME" --force-delete-add-ons >/dev/null 2>&1 && echo "deleted $LS_NAME" || echo "no instance"
  aws lightsail delete-key-pair --key-pair-name "$KEY_NAME" >/dev/null 2>&1 || true
  rm -f "$KEY_FILE" "$STATE/known_hosts"
  ;;
status)
  aws lightsail get-instance --instance-name "$LS_NAME" \
    --query 'instance.[name,bundleId,state.name,publicIpAddress]' --output text 2>/dev/null || echo "no instance"
  ;;
*) die "usage: $0 create|access|stop|start|destroy|status" ;;
esac
