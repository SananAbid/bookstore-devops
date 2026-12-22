#!/usr/bin/env bash
# Create the single EC2 instance that hosts Jenkins + Docker + Minikube, then configure it.
#
#   DOCKERHUB_USER=<user> DOCKERHUB_TOKEN_FILE=~/.dockerhub_token infra/aws/provision.sh
#
# The DockerHub token is read from a file (never echoed, never stored in git) and sent
# to the instance over SSH. A random Jenkins admin password is generated and kept in
# infra/aws/.state/jenkins-admin-password.
source "$(dirname "$0")/lib.sh"
: "${DOCKERHUB_USER:?set DOCKERHUB_USER}"
TOKEN_FILE=${DOCKERHUB_TOKEN_FILE:-$HOME/.dockerhub_token}
[ -s "$TOKEN_FILE" ] || die "DockerHub token file $TOKEN_FILE missing (create an access token at hub.docker.com > Account settings > Personal access tokens)"
REPO=$(github_repo); REPO_URL="https://github.com/$REPO"

if [ "$HOST_KIND" = lightsail ]; then
  "$AWS_DIR/lightsail.sh" create
  source "$STATE/instance.env"
else
[ -n "${INSTANCE_TYPE:-}" ] || "$AWS_DIR/preflight.sh"
source "$STATE/instance.env"

if [ -n "${INSTANCE_ID:-}" ] && [ "$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].State.Name' --output text 2>/dev/null)" != terminated ]; then
  say "Instance $INSTANCE_ID already exists - reusing it (run destroy.sh to start over)"
else
  say "Key pair $KEY_NAME"
  if [ ! -f "$KEY_FILE" ]; then
    aws ec2 delete-key-pair --key-name "$KEY_NAME" >/dev/null 2>&1 || true
    aws ec2 create-key-pair --key-name "$KEY_NAME" --key-type ed25519 --query KeyMaterial --output text > "$KEY_FILE"
    chmod 600 "$KEY_FILE"
  fi

  say "Security group $SG_NAME (SSH from your IP only; Jenkins from your IP + GitHub webhook ranges)"
  VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)
  [ "$VPC" != None ] || die "No default VPC in $AWS_REGION"
  SG_ID=$(aws ec2 describe-security-groups --filters Name=group-name,Values="$SG_NAME" Name=vpc-id,Values="$VPC" \
          --query 'SecurityGroups[0].GroupId' --output text)
  if [ "$SG_ID" = None ]; then
    SG_ID=$(aws ec2 create-security-group --group-name "$SG_NAME" --description "BookVerse Jenkins host" \
            --vpc-id "$VPC" --query GroupId --output text)
  fi
  save_state SG_ID "$SG_ID"
  "$AWS_DIR/update-access.sh"

  say "Ubuntu 24.04 AMI"
  AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
        --query Parameter.Value --output text)
  echo "$AMI"

  say "Launching $INSTANCE_TYPE"
  EXTRA=()
  # t3 defaults to "unlimited" CPU credits, which bills extra when the CPU stays busy - force standard.
  case "$INSTANCE_TYPE" in t3.*|t3a.*|t4g.*) EXTRA=(--credit-specification CpuCredits=standard);; esac
  INSTANCE_ID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$INSTANCE_TYPE" \
    --key-name "$KEY_NAME" --security-group-ids "$SG_ID" "${EXTRA[@]}" \
    --block-device-mappings "DeviceName=/dev/sda1,Ebs={VolumeSize=$VOLUME_GB,VolumeType=gp3,DeleteOnTermination=true}" \
    --metadata-options HttpTokens=required,HttpEndpoint=enabled \
    --instance-initiated-shutdown-behavior stop \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$PROJECT-jenkins},{Key=Project,Value=$PROJECT}]" \
                         "ResourceType=volume,Tags=[{Key=Project,Value=$PROJECT}]" \
    --query 'Instances[0].InstanceId' --output text) || die "run-instances failed (see message above: quota / free-plan restrictions are checked by preflight.sh)"
  save_state INSTANCE_ID "$INSTANCE_ID"
  aws ec2 wait instance-running --instance-ids "$INSTANCE_ID"
fi
echo "Instance $INSTANCE_ID at $(public_ip)"

say "Cost guard-rail: auto-stop after ${IDLE_STOP_MINUTES} idle minutes"
PERIODS=$(( IDLE_STOP_MINUTES / 15 )); [ "$PERIODS" -ge 1 ] || PERIODS=1
aws cloudwatch put-metric-alarm --alarm-name "$PROJECT-idle-stop" \
  --alarm-description "Stop the Jenkins host when idle to save free-tier hours / credits" \
  --namespace AWS/EC2 --metric-name CPUUtilization --dimensions Name=InstanceId,Value="$INSTANCE_ID" \
  --statistic Average --period 900 --evaluation-periods "$PERIODS" --threshold 12 \
  --comparison-operator LessThanThreshold --treat-missing-data notBreaching \
  --alarm-actions "arn:aws:automate:${AWS_REGION}:ec2:stop"
fi  # ec2

if [ -n "$BUDGET_EMAIL" ]; then
  say "Cost guard-rail: \$${BUDGET_USD}/month budget alerts to $BUDGET_EMAIL"
  ACC=$(aws sts get-caller-identity --query Account --output text)
  aws budgets create-budget --account-id "$ACC" \
    --budget "{\"BudgetName\":\"$PROJECT\",\"BudgetLimit\":{\"Amount\":\"$BUDGET_USD\",\"Unit\":\"USD\"},\"TimeUnit\":\"MONTHLY\",\"BudgetType\":\"COST\"}" \
    --notifications-with-subscribers "[{\"Notification\":{\"NotificationType\":\"ACTUAL\",\"ComparisonOperator\":\"GREATER_THAN\",\"Threshold\":50,\"ThresholdType\":\"PERCENTAGE\"},\"Subscribers\":[{\"SubscriptionType\":\"EMAIL\",\"Address\":\"$BUDGET_EMAIL\"}]},{\"Notification\":{\"NotificationType\":\"FORECASTED\",\"ComparisonOperator\":\"GREATER_THAN\",\"Threshold\":100,\"ThresholdType\":\"PERCENTAGE\"},\"Subscribers\":[{\"SubscriptionType\":\"EMAIL\",\"Address\":\"$BUDGET_EMAIL\"}]}]" \
    2>/dev/null || echo "(budget already exists)"
fi

wait_ssh
say "Uploading setup files + secrets"
[ -f "$STATE/jenkins-admin-password" ] || (openssl rand -base64 18 | tr -d '/+=' > "$STATE/jenkins-admin-password"; chmod 600 "$STATE/jenkins-admin-password")
[ -f "$STATE/grafana-admin-password" ] || (openssl rand -base64 12 | tr -d '/+=' > "$STATE/grafana-admin-password"; chmod 600 "$STATE/grafana-admin-password")
IP=$(public_ip)
ssh_ec2 "rm -rf /tmp/bookstore-setup && mkdir -p /tmp/bookstore-setup && chmod 700 /tmp/bookstore-setup"
scp -q -i "$KEY_FILE" -o UserKnownHostsFile="$STATE/known_hosts" -r "$AWS_DIR/jenkins" "$AWS_DIR/remote-setup.sh" "ubuntu@$IP:/tmp/bookstore-setup/"
{
  echo "JENKINS_ADMIN_PASSWORD=$(cat "$STATE/jenkins-admin-password")"
  echo "GRAFANA_ADMIN_PASSWORD=$(cat "$STATE/grafana-admin-password")"
  echo "DOCKERHUB_USER=$DOCKERHUB_USER"
  echo "DOCKERHUB_TOKEN=$(tr -d '\n' < "$TOKEN_FILE")"
  echo "GITHUB_REPO_URL=$REPO_URL"
  echo "JENKINS_URL=http://$IP:8080/"
} | ssh_ec2 "umask 077; cat > /tmp/bookstore-setup/secrets.env"

say "Running remote setup (Docker, Jenkins, plugins, JCasC, Minikube) - ~10 minutes"
ssh_ec2 "sudo bash /tmp/bookstore-setup/remote-setup.sh" 2>&1 | tee "$STATE/remote-setup.log"

"$AWS_DIR/webhook.sh"
save_state DOCKERHUB_USER "$DOCKERHUB_USER"
cat <<EOF

Jenkins : http://$IP:8080/   user: admin   password: infra/aws/.state/jenkins-admin-password
Job     : bookstore-pipeline (pulls $REPO_URL, triggered by the GitHub webhook)
SSH     : infra/aws/ssh.sh        Tunnel to app/Grafana/Prometheus: infra/aws/tunnel.sh
Stop    : infra/aws/stop.sh  (do this whenever you are not working - saves credits)
EOF
