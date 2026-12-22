#!/usr/bin/env bash
# Runs ON the EC2 instance (as root, via provision.sh). Idempotent - safe to re-run.
# Installs Docker, Java 21, Jenkins (+plugins, JCasC), kubectl, Minikube and starts
# Minikube as the jenkins user so pipeline stages can use kubectl directly.
#
# Expects /tmp/bookstore-setup/ (jenkins/ config files) and /tmp/bookstore-setup/secrets.env
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
SETUP=/tmp/bookstore-setup
log() { printf '\n\033[1;32m### %s\033[0m\n' "$*"; }

MEM_MIB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$MEM_MIB" -ge 7000 ]; then SWAP_GB=2; MK_MEM=4096; else SWAP_GB=4; MK_MEM=2600; fi

log "Swap (${SWAP_GB} GiB) - cushions memory peaks during Docker builds + Selenium"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l ${SWAP_GB}G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

log "Base packages + Java 21"
apt-get update -qq
apt-get install -y -qq ca-certificates curl git jq unzip fontconfig openjdk-21-jre-headless \
  gettext-base conntrack python3 python3-venv >/dev/null

log "Docker Engine + compose plugin"
if ! command -v docker >/dev/null; then curl -fsSL https://get.docker.com | sh >/dev/null; fi
systemctl enable --now docker
# keep Docker's disk usage bounded on a 30 GB volume
cat > /etc/docker/daemon.json <<'JSON'
{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }
JSON
systemctl restart docker

log "kubectl + Minikube"
if ! command -v kubectl >/dev/null; then
  KV=$(curl -Ls https://dl.k8s.io/release/stable.txt)
  curl -fsSLo /usr/local/bin/kubectl "https://dl.k8s.io/release/${KV}/bin/linux/amd64/kubectl" && chmod +x /usr/local/bin/kubectl
fi
if ! command -v minikube >/dev/null; then
  curl -fsSLo /usr/local/bin/minikube https://storage.googleapis.com/minikube/releases/latest/minikube-linux-amd64 && chmod +x /usr/local/bin/minikube
fi

log "Jenkins user, WAR and plugins"
id jenkins >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/jenkins --shell /bin/bash jenkins
usermod -aG docker jenkins
mkdir -p /opt/jenkins /etc/jenkins
[ -f /opt/jenkins/jenkins.war ] || curl -fsSLo /opt/jenkins/jenkins.war https://get.jenkins.io/war-stable/latest/jenkins.war
if [ ! -f /opt/jenkins/jenkins-plugin-manager.jar ]; then
  URL=$(curl -fsSL https://api.github.com/repos/jenkinsci/plugin-installation-manager-tool/releases/latest \
        | jq -r '.assets[] | select(.name | test("jenkins-plugin-manager-.*\\.jar$")) | .browser_download_url' | head -1)
  curl -fsSLo /opt/jenkins/jenkins-plugin-manager.jar "$URL"
fi
install -o root -g root -m 600 "$SETUP/secrets.env" /etc/jenkins/secrets.env
sed -i "s/^MINIKUBE_MEMORY=.*//" /etc/jenkins/secrets.env && echo "MINIKUBE_MEMORY=$MK_MEM" >> /etc/jenkins/secrets.env
install -o jenkins -g jenkins -m 644 "$SETUP/jenkins/casc.yaml" /var/lib/jenkins/casc.yaml
sudo -u jenkins mkdir -p /var/lib/jenkins/plugins
sudo -u jenkins java -jar /opt/jenkins/jenkins-plugin-manager.jar --war /opt/jenkins/jenkins.war \
  --plugin-download-directory /var/lib/jenkins/plugins --plugin-file "$SETUP/jenkins/plugins.txt" >/dev/null
echo "$(ls /var/lib/jenkins/plugins | wc -l) plugin files installed"

log "Authenticated DockerHub pulls for the jenkins user (avoids anonymous rate limits)"
set -a; . /etc/jenkins/secrets.env; set +a
echo "$DOCKERHUB_TOKEN" | sudo -u jenkins -H docker login -u "$DOCKERHUB_USER" --password-stdin >/dev/null && echo "docker login OK"

log "Minikube (docker driver, ${MK_MEM} MiB) as the jenkins user"
sudo -u jenkins -H minikube config set driver docker >/dev/null
sudo -u jenkins -H minikube config set cpus 2 >/dev/null
sudo -u jenkins -H minikube config set memory "$MK_MEM" >/dev/null
sudo -u jenkins -H minikube config set disk-size 15g >/dev/null
install -m 644 "$SETUP/jenkins/minikube.service" /etc/systemd/system/minikube.service
systemctl daemon-reload
systemctl enable minikube >/dev/null
systemctl start minikube
sudo -u jenkins -H minikube addons enable metrics-server >/dev/null
sudo -u jenkins -H kubectl get nodes -o wide
# convenience for interactive SSH sessions: run cluster tools as the jenkins user
grep -q "bookstore aliases" /home/ubuntu/.bashrc || cat >> /home/ubuntu/.bashrc <<'RC'
# bookstore aliases
alias kubectl='sudo -u jenkins -H kubectl'
alias minikube='sudo -u jenkins -H minikube'
RC

log "Jenkins service"
install -m 644 "$SETUP/jenkins/jenkins.service" /etc/systemd/system/jenkins.service
systemctl daemon-reload
systemctl enable jenkins >/dev/null
systemctl restart jenkins
for _ in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8080/login || true)
  [ "$code" = 200 ] && break; sleep 5
done
echo "Jenkins HTTP status: $code"
journalctl -u jenkins --no-pager | grep -iE "configuration as code|SEVERE|Jenkins is fully up" | tail -5 || true
rm -f "$SETUP/secrets.env"
log "Remote setup complete"
