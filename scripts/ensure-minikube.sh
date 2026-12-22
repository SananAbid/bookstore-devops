#!/usr/bin/env bash
# Make sure the Minikube cluster is running with the add-ons the pipeline needs.
set -euo pipefail
if ! minikube status >/dev/null 2>&1; then
  echo "Minikube not running - starting it"
  minikube start --driver=docker --cpus="${MINIKUBE_CPUS:-2}" --memory="${MINIKUBE_MEMORY:-4096}" \
    --disk-size="${MINIKUBE_DISK:-15g}" --kubernetes-version=stable
fi
minikube addons list -o json | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin)["metrics-server"]["Status"]=="enabled" else 1)' \
  || minikube addons enable metrics-server
kubectl -n kube-system rollout status deploy/metrics-server --timeout=180s
minikube status
kubectl get nodes -o wide
