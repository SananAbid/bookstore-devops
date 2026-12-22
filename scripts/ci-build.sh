#!/usr/bin/env bash
# CI build step for one microservice (runs inside the python:3.12-slim build agent).
# Creates an isolated virtualenv, resolves/installs dependencies, byte-compiles the
# sources and checks the application factory imports cleanly.
set -euo pipefail
SVC=${1:?usage: ci-build.sh <service>}
cd "$(dirname "$0")/../services/$SVC"
echo "=== Building $SVC with $(python --version)"
rm -rf .venv reports && mkdir -p reports
python -m venv .venv
. .venv/bin/activate
pip install --quiet --upgrade pip
pip install --quiet -r requirements-dev.txt
pip freeze > reports/resolved-dependencies.txt
echo "Resolved $(wc -l < reports/resolved-dependencies.txt) packages"
python -m compileall -q app.py metrics.py
python -c "import app; assert callable(app.create_app); print('import check OK')"
echo "=== $SVC build OK"
