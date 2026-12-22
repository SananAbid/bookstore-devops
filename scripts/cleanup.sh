#!/usr/bin/env bash
# Remove everything the pipeline created:
#   - Kubernetes: app namespace (Deployments, Services, HPA, PVC, ConfigMap, Secret),
#     the PersistentVolume (+ its data on the node), monitoring namespace and cluster RBAC
#   - Docker: compose stacks, containers labelled app=bookstore, locally built app images
# Usage: DOCKERHUB_USER=<user> scripts/cleanup.sh
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
PREFIX=${DOCKERHUB_USER:-bookstore}

log "Kubernetes: application resources"
kubectl -n bookstore delete deploy,svc,hpa,configmap,secret --all --ignore-not-found --wait=true
kubectl -n bookstore delete pvc --all --ignore-not-found --wait=true
kubectl delete pv bookstore-postgres-pv --ignore-not-found --wait=true
kubectl delete namespace bookstore --ignore-not-found --wait=true
# wipe the hostPath data so the next deployment starts from a clean database
command -v minikube >/dev/null && minikube ssh -- sudo rm -rf /data/bookstore-postgres 2>/dev/null || true

log "Kubernetes: monitoring (Prometheus, Grafana, kube-state-metrics)"
kubectl delete namespace monitoring --ignore-not-found --wait=true
kubectl delete clusterrolebinding bookstore-prometheus bookstore-kube-state-metrics --ignore-not-found
kubectl delete clusterrole bookstore-prometheus bookstore-kube-state-metrics --ignore-not-found

log "Docker: containers"
for p in bookstore-ft bookstore; do COMPOSE_PROJECT_NAME=$p docker compose --profile test down -v --remove-orphans 2>/dev/null || true; done
ids=$(docker ps -aq --filter label=app=bookstore); [ -n "$ids" ] && docker rm -f $ids
pkill -f "port-forward svc/frontend" 2>/dev/null || true

log "Docker: locally generated application images ($PREFIX/bookstore-*)"
imgs=$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -E "^(docker.io/)?${PREFIX}/bookstore-|^bookstore-(catalog|orders|frontend):" || true)
[ -n "$imgs" ] && echo "$imgs" | xargs docker rmi -f
docker image prune -f >/dev/null

log "Remaining state"
kubectl get ns
kubectl get pv
docker ps -a
docker images | grep -i bookstore || echo "no bookstore images left"
