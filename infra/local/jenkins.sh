#!/usr/bin/env bash
# Run the Jenkins controller on this machine with the same JCasC file and plugin list
# as the AWS host (infra/aws/jenkins), and expose it to GitHub with a cloudflared tunnel
# so the push webhook still triggers the pipeline.
#
#   DOCKERHUB_USER=<user> infra/local/jenkins.sh start   # install plugins, start Jenkins + tunnel, set webhook
#   infra/local/jenkins.sh stop
#   infra/local/jenkins.sh url                           # public tunnel URL
#
# Used because the AWS account available for the project blocks EC2 (organisation SCP).
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BASE=${JENKINS_BASE:-$HOME/bookverse-jenkins}
HOME_DIR="$BASE/home"; BIN="$BASE/bin"; RUN="$BASE/run"
mkdir -p "$HOME_DIR/plugins" "$BIN" "$RUN"; chmod 700 "$BASE"
TOKEN_FILE=${DOCKERHUB_TOKEN_FILE:-$HOME/.dockerhub_token}
REPO=$(git -C "$REPO_ROOT" remote get-url origin | sed -E 's#(git@github.com:|https://github.com/)##; s#\.git$##')

tunnel_url() { grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$RUN/tunnel.log" 2>/dev/null | grep -v '//api\.' | head -1; }

case "${1:-start}" in
start)
  : "${DOCKERHUB_USER:?set DOCKERHUB_USER}"
  [ -f "$BIN/jenkins.war" ] || curl -fsSL --retry 3 -o "$BIN/jenkins.war" https://get.jenkins.io/war-stable/latest/jenkins.war
  [ -f "$RUN/admin-password" ] || (openssl rand -base64 18 | tr -d '/+=' > "$RUN/admin-password"; chmod 600 "$RUN/admin-password")
  [ -f "$RUN/grafana-password" ] || (openssl rand -base64 12 | tr -d '/+=' > "$RUN/grafana-password"; chmod 600 "$RUN/grafana-password")
  echo "--- plugins"
  # optional faster mirror, e.g. JENKINS_UC_DOWNLOAD=https://mirror.twds.com.tw/jenkins
  [ -n "${JENKINS_UC_DOWNLOAD:-}" ] && export JENKINS_UC_DOWNLOAD
  java -jar "$BIN/plugin-manager.jar" --war "$BIN/jenkins.war" --plugin-download-directory "$HOME_DIR/plugins" \
       --plugin-file "$REPO_ROOT/infra/aws/jenkins/plugins.txt" >/dev/null
  echo "--- tunnel"
  pkill -f "cloudflared tunnel .*--url http://localhost:8080" 2>/dev/null || true
  for attempt in 1 2 3 4 5; do   # quick-tunnel creation sometimes times out on slow links
    nohup cloudflared tunnel --no-autoupdate --url http://localhost:8080 > "$RUN/tunnel.log" 2>&1 &
    for _ in $(seq 1 30); do [ -n "$(tunnel_url)" ] && break; sleep 2; done
    [ -n "$(tunnel_url)" ] && break
    echo "tunnel attempt $attempt failed, retrying"; pkill -f "cloudflared tunnel .*--url http://localhost:8080" 2>/dev/null || true
  done
  URL=$(tunnel_url); [ -n "$URL" ] || { echo "tunnel did not start"; exit 1; }
  cp "$REPO_ROOT/infra/aws/jenkins/casc.yaml" "$HOME_DIR/casc.yaml"
  echo "--- jenkins ($URL)"
  pkill -f "$BIN/jenkins.war" 2>/dev/null || true; sleep 2
  (
    export JENKINS_HOME="$HOME_DIR" CASC_JENKINS_CONFIG="$HOME_DIR/casc.yaml"
    export JENKINS_ADMIN_PASSWORD="$(cat "$RUN/admin-password")" GRAFANA_ADMIN_PASSWORD="$(cat "$RUN/grafana-password")"
    export DOCKERHUB_USER DOCKERHUB_TOKEN="$(tr -d '\n' < "$TOKEN_FILE")"
    export GITHUB_REPO_URL="https://github.com/$REPO" JENKINS_URL="$URL/" MINIKUBE_MEMORY=${MINIKUBE_MEMORY:-4096}
    export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    # withDockerRegistry uses a temporary DOCKER_CONFIG without Docker Desktop's "desktop-linux"
    # context, so point the CLI at the socket directly
    [ -S "$HOME/.docker/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.docker/run/docker.sock"
    nohup java -Xmx1g -Djava.awt.headless=true -Djenkins.install.runSetupWizard=false \
      -Dhudson.model.DirectoryBrowserSupport.CSP= -jar "$BIN/jenkins.war" --httpPort=8080 \
      --enable-future-java > "$RUN/jenkins.log" 2>&1 &
    echo $! > "$RUN/jenkins.pid"
  )
  for _ in $(seq 1 90); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8080/login)" = 200 ] && break; sleep 3
  done
  echo "Jenkins HTTP $(curl -s -o /dev/null -w '%{http_code}' http://localhost:8080/login)"
  echo "--- GitHub webhook -> $URL/github-webhook/"
  HOOK_ID=$(gh api "repos/$REPO/hooks" --jq '.[] | select(.config.url | test("/github-webhook/$")) | .id' | head -1)
  if [ -n "$HOOK_ID" ]; then
    gh api -X PATCH "repos/$REPO/hooks/$HOOK_ID" -f "config[url]=$URL/github-webhook/" -f "config[content_type]=json" \
       -F active=true -f "events[]=push" --jq '"updated webhook \(.id)"'
  else
    gh api -X POST "repos/$REPO/hooks" -f name=web -f "config[url]=$URL/github-webhook/" -f "config[content_type]=json" \
       -F active=true -f "events[]=push" --jq '"created webhook \(.id)"'
  fi
  echo "Jenkins: http://localhost:8080 (public: $URL)  user admin  password: $RUN/admin-password"
  ;;
stop)
  [ -f "$RUN/jenkins.pid" ] && kill "$(cat "$RUN/jenkins.pid")" 2>/dev/null || true
  pkill -f "cloudflared tunnel .*--url http://localhost:8080" 2>/dev/null || true
  echo stopped
  ;;
url) tunnel_url ;;
*) echo "usage: $0 start|stop|url"; exit 1 ;;
esac
