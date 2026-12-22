#!/usr/bin/env bash
# CI unit-test step for one microservice: pytest + JUnit XML + coverage report.
set -euo pipefail
SVC=${1:?usage: ci-test.sh <service>}
cd "$(dirname "$0")/../services/$SVC"
. .venv/bin/activate
python -m pytest tests -v -p no:cacheprovider \
  --junitxml=reports/unit-junit.xml -o junit_suite_name="$SVC" \
  --cov=. --cov-report=term --cov-report=html:reports/coverage --cov-report=xml:reports/coverage.xml
