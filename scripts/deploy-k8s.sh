#!/usr/bin/env bash
# Deploy the BookVerse microservices to the current Kubernetes context (Minikube).
# Usage: DOCKERHUB_USER=<user> IMAGE_TAG=<tag> scripts/deploy-k8s.sh
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
: "${DOCKERHUB_USER:?set DOCKERHUB_USER}" "${IMAGE_TAG:?set IMAGE_TAG}"

log "Deploying images ${DOCKERHUB_USER}/bookstore-{catalog,orders,frontend}:${IMAGE_TAG}"
kubectl apply -f k8s/00-namespace.yaml
kubectl apply -f k8s/01-config.yaml

# Authenticated DockerHub pulls inside the cluster (anonymous pulls are rate-limited per IP).
# Uses the host's `docker login` credentials when they are stored inline (Linux/EC2).
if grep -q '"auth"' "$HOME/.docker/config.json" 2>/dev/null; then
  kubectl -n "$NS" create secret generic dockerhub-pull --type=kubernetes.io/dockerconfigjson \
    --from-file=.dockerconfigjson="$HOME/.docker/config.json" --dry-run=client -o yaml | kubectl apply -f -
  for _ in $(seq 1 15); do kubectl -n "$NS" get serviceaccount default >/dev/null 2>&1 && break; sleep 1; done
  kubectl -n "$NS" patch serviceaccount default -p '{"imagePullSecrets":[{"name":"dockerhub-pull"}]}'
fi

log "Database: PersistentVolume, PersistentVolumeClaim, PostgreSQL"
kubectl apply -f k8s/database/
kubectl -n "$NS" wait --for=jsonpath='{.status.phase}'=Bound pvc/postgres-pvc --timeout=60s
kubectl -n "$NS" rollout status deploy/postgres --timeout=240s

log "Microservices: Deployments, Services, HPA"
for svc in catalog orders frontend; do
  for f in k8s/$svc/*.yaml; do render "$f" | kubectl apply -f -; done
done
for d in catalog-service order-service frontend; do
  kubectl -n "$NS" rollout status deploy/$d --timeout=300s
done

log "Cluster state"
kubectl -n "$NS" get deploy,rs,pods,svc,hpa,pvc -o wide
kubectl get pv bookstore-postgres-pv

log "Images used by the deployments"
kubectl -n "$NS" get deploy -o custom-columns='DEPLOYMENT:.metadata.name,IMAGE:.spec.template.spec.containers[0].image'

log "Verifying services are reachable"
URL=$(app_url)
echo "Frontend URL: $URL"
for path in /health /status /; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "$URL$path")
  echo "GET $path -> $code"; [ "$code" = 200 ] || { echo "FAILED"; exit 1; }
done
# service-to-service checks from inside the cluster (frontend pod -> backends)
FE=$(kubectl -n "$NS" get pod -l app=frontend -o jsonpath='{.items[0].metadata.name}')
for target in catalog-service:5001/ready order-service:5002/ready catalog-service:5001/api/books; do
  kubectl -n "$NS" exec "$FE" -- python -c "import urllib.request as u; r=u.urlopen('http://$target', timeout=5); print('$target ->', r.status)"
done
echo "Deployment verified."
