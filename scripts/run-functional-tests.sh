#!/usr/bin/env bash
# Spin up the freshly built images with docker compose, run the Selenium suite
# against them in a throw-away Python container, and leave reports in
# tests/functional/reports (JUnit XML, HTML report, failure screenshots).
#
# Usage: IMAGE_PREFIX=user/bookstore IMAGE_TAG=42-abc123 scripts/run-functional-tests.sh
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-bookstore-ft}
export IMAGE_PREFIX=${IMAGE_PREFIX:-bookstore} IMAGE_TAG=${IMAGE_TAG:-latest}
export FRONTEND_PORT=${FRONTEND_PORT:-18000}
REPORT_DIR=tests/functional/reports
rm -rf "$REPORT_DIR" && mkdir -p "$REPORT_DIR/screenshots"

cleanup() {
  echo "--- collecting container logs"
  docker compose --profile test logs --no-color > "$REPORT_DIR/compose-logs.txt" 2>&1 || true
  docker compose --profile test down -v --remove-orphans || true
}
trap cleanup EXIT

echo "--- starting application stack ($IMAGE_PREFIX-*:$IMAGE_TAG) + Selenium"
docker compose --profile test up -d --no-build --wait --wait-timeout 240

echo "--- running Selenium functional tests"
set +e
docker run --rm --network "${COMPOSE_PROJECT_NAME}_default" \
  -v "$PWD/tests/functional:/tests" -w /tests \
  -e APP_URL=http://frontend:5000 \
  -e SELENIUM_URL=http://selenium:4444/wd/hub \
  -e PIP_ROOT_USER_ACTION=ignore -e PIP_DISABLE_PIP_VERSION_CHECK=1 \
  python:3.12-slim sh -c "pip install -q -r requirements.txt && \
    pytest -v -p no:cacheprovider --junitxml=reports/functional-junit.xml \
      --html=reports/functional-report.html --self-contained-html ."
STATUS=$?
set -e
# files created inside the container are root-owned; let the Jenkins user clean them
docker run --rm -v "$PWD/tests/functional:/tests" alpine chmod -R a+rwX /tests/reports >/dev/null 2>&1 || true
exit $STATUS
