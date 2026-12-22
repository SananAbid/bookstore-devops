# BookVerse – Automated, Scalable & Resilient Microservices Deployment

DevOps lab project: a microservices bookstore delivered through a **Jenkins** CI/CD pipeline
(GitHub webhook → build → unit tests → Docker images → Selenium functional tests →
**Kubernetes/Minikube** deployment with HPA, rolling updates and self-healing →
**Prometheus/Grafana** monitoring with **Locust** load evaluation → cleanup), hosted on one **AWS EC2** instance.

## Architecture

```
                         ┌──────────────── Minikube (namespace: bookstore) ────────────────┐
 Browser / Locust ──► NodePort :30080 ─► frontend (x2) ──► catalog-service (HPA 2-5) ──┐    │
                         │                   │                     ▲                     ├─► postgres (PV/PVC)
                         │                   └──► order-service (x2) ─┘ (reserve stock)  ┘    │
                         └──────────── /metrics scraped by Prometheus ─► Grafana ─────────────┘
```

| Service | Port | Responsibility |
|---|---|---|
| `frontend` | 5000 | Web UI; orchestrates calls to the backends |
| `catalog-service` | 5001 | Books, prices, stock (`/reserve`), CPU-heavy recommendations |
| `order-service` | 5002 | Places orders: looks up price & reserves stock in catalog-service, persists orders |
| `postgres` | 5432 | Persistent storage (`books`, `orders` tables) on a PersistentVolume |

All services are Python 3.12 / Flask / gunicorn, expose `/health`, `/ready` and Prometheus `/metrics`.

## Repository layout

| Path | Contents |
|---|---|
| `services/*/` | source, `Dockerfile`, pytest unit tests of each microservice |
| `tests/functional/` | Selenium WebDriver end-to-end tests (screenshots on failure) |
| `docker-compose.yml` | stack used by the functional-test stage |
| `Jenkinsfile` | the CI/CD pipeline (8 stages) |
| `k8s/` | Namespace, ConfigMap/Secret, PV, PVC, Deployments, Services, HPA |
| `monitoring/` | Prometheus (+RBAC, scrape config, alerts), kube-state-metrics, Grafana (+provisioned dashboard) |
| `load-testing/` | Locust workload, before/after-scaling evaluation, HPA load generator |
| `scripts/` | deploy, demo (rolling update / fault tolerance / HPA) and cleanup scripts used by Jenkins |
| `infra/aws/` | EC2 provisioning with cost guard-rails, Jenkins-as-code (JCasC), webhook automation |

## Quick start

```bash
# AWS (one instance runs Jenkins + Docker + Minikube)
aws login                                   # or aws configure
echo "<dockerhub-access-token>" > ~/.dockerhub_token && chmod 600 ~/.dockerhub_token
infra/aws/preflight.sh                      # checks plan/credits, eligible types, vCPU quota
DOCKERHUB_USER=<user> infra/aws/provision.sh
infra/aws/stop.sh | start.sh | status.sh | tunnel.sh | destroy.sh

# Local (Docker Desktop + Minikube)
docker compose build && scripts/run-functional-tests.sh
DOCKERHUB_USER=<user> IMAGE_TAG=<tag> scripts/deploy-k8s.sh
scripts/deploy-monitoring.sh && scripts/demo-hpa.sh && load-testing/run-evaluation.sh
scripts/cleanup.sh
```

## Staying inside AWS account limits

`infra/aws/preflight.sh` runs before anything is created and checks:
the account plan and remaining free credits (`aws freetier get-account-plan-state`),
which instance types the account is allowed to launch (`free-tier-eligible`),
and the On-Demand vCPU quota (`L-1216C47A`) against what is already running.
It then picks the first type from `m7i-flex.large → t3.large → c7i-flex.large → t3.medium → t3.small` that fits.
`provision.sh` adds cost guard-rails: one instance, no Elastic IP/NAT/load balancer, 30 GB gp3,
`CpuCredits=standard` on burstable types, CloudWatch auto-stop when idle, optional budget e-mail alerts.
