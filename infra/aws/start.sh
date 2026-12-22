#!/usr/bin/env bash
# Start the instance after a stop, refresh firewall + webhook for the new public IP.
source "$(dirname "$0")/lib.sh"
aws ec2 start-instances --instance-ids "$INSTANCE_ID" >/dev/null
aws ec2 wait instance-running --instance-ids "$INSTANCE_ID"
IP=$(public_ip)
"$(dirname "$0")/update-access.sh"
"$(dirname "$0")/webhook.sh"
wait_ssh
# Jenkins' own URL setting follows the IP too
ssh_ec2 "sudo sed -i 's#^JENKINS_URL=.*#JENKINS_URL=http://$IP:8080/#' /etc/jenkins/secrets.env && sudo systemctl restart jenkins"
echo "Jenkins: http://$IP:8080/  (Minikube starts automatically via systemd; give it ~2 min)"
