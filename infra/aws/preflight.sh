#!/usr/bin/env bash
# Pre-flight checks that prevent the usual "AWS account limit reached" failures
# BEFORE anything is created:
#   1. credentials work
#   2. account plan (Free plan vs Paid) + remaining free credits
#   3. which instance types the account may launch (free-tier / free-plan eligible)
#   4. On-Demand vCPU quota vs vCPUs already running
#   5. leftovers that silently burn credits (idle Elastic IPs, other running instances)
# Picks the best instance type and writes it to .state/instance.env.
source "$(dirname "$0")/lib.sh"

say "1/5 Credentials"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text) || die "AWS CLI not configured - run 'aws configure' (or 'aws login') first"
echo "Account $ACCOUNT, region $AWS_REGION"

say "2/5 Account plan / free credits"
PLAN_JSON=$(aws freetier get-account-plan-state --region us-east-1 --output json 2>/dev/null || echo '{}')
PLAN_TYPE=$(echo "$PLAN_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("accountPlanType","UNKNOWN"))')
PLAN_JSON="$PLAN_JSON" python3 - <<'PY' || true
import json, os
d = json.loads(os.environ["PLAN_JSON"])
if not d:
    print("Plan state API not available (legacy free tier or paid account).")
else:
    c = d.get("accountPlanRemainingCredits") or {}
    print("Plan:", d.get("accountPlanType"), " status:", d.get("accountPlanStatus"),
          " expires:", d.get("accountPlanExpirationDate", "-"))
    if c:
        print("Remaining credits:", c.get("amount"), c.get("unit"))
        if float(c.get("amount") or 0) < 10:
            print("WARNING: less than $10 of credits left - keep the instance stopped when not in use!")
PY

say "3/5 Launchable instance types"
ELIGIBLE=$(aws ec2 describe-instance-types --filters Name=free-tier-eligible,Values=true \
  --query 'InstanceTypes[].InstanceType' --output text 2>/dev/null || true)
echo "Free-tier eligible here: ${ELIGIBLE:-<none reported>}"

say "4/5 vCPU quota (Running On-Demand Standard instances, L-1216C47A)"
QUOTA=$(aws service-quotas get-service-quota --service-code ec2 --quota-code L-1216C47A \
  --query 'Quota.Value' --output text 2>/dev/null || echo 0)
QUOTA=${QUOTA%.*}; [ "$QUOTA" -gt 0 ] 2>/dev/null || QUOTA=5
USED=$(aws ec2 describe-instances --filters Name=instance-state-name,Values=pending,running \
  --query 'sum(Reservations[].Instances[].CpuOptions.CoreCount)' --output text 2>/dev/null || echo 0)
# CoreCount x 2 threads for the x86 types used here
USED_VCPU=$(( ${USED%.*} * 2 )); [ "$USED" = None ] && USED_VCPU=0
FREE_VCPU=$(( QUOTA - USED_VCPU ))
echo "Quota $QUOTA vCPU, in use $USED_VCPU, available $FREE_VCPU"

say "5/5 Credit-burning leftovers"
IDLE_EIPS=$(aws ec2 describe-addresses --query 'Addresses[?AssociationId==null].PublicIp' --output text)
[ -n "$IDLE_EIPS" ] && warn "Unattached Elastic IPs cost money every hour: $IDLE_EIPS (release them)"
aws ec2 describe-instances --filters Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].[InstanceId,InstanceType,Tags[?Key==`Name`]|[0].Value]' --output text | \
  sed 's/^/running: /' || true

say "Choosing instance type"
declare_vcpu() { aws ec2 describe-instance-types --instance-types "$1" --query 'InstanceTypes[0].VCpuInfo.DefaultVCpus' --output text 2>/dev/null; }
CHOSEN=""
for t in $INSTANCE_TYPE_PREFERENCE; do
  v=$(declare_vcpu "$t") || continue
  if [ -n "$ELIGIBLE" ] && ! echo " $ELIGIBLE " | grep -q " $t "; then
    # On a Free-plan account only eligible types can be launched at all.
    if [ "$PLAN_TYPE" = FREE ]; then echo "skip $t (not eligible on the Free plan)"; continue; fi
  fi
  if [ "$v" -gt "$FREE_VCPU" ]; then echo "skip $t ($v vCPU > $FREE_VCPU available)"; continue; fi
  CHOSEN=$t; break
done
[ -n "$CHOSEN" ] || die "No instance type fits. Stop other instances or request a vCPU quota increase (Service Quotas > EC2 > L-1216C47A)."
MEM=$(aws ec2 describe-instance-types --instance-types "$CHOSEN" --query 'InstanceTypes[0].MemoryInfo.SizeInMiB' --output text)
echo "Selected: $CHOSEN ($(declare_vcpu "$CHOSEN") vCPU, $MEM MiB)"
[ "$MEM" -lt 7000 ] && warn "Under 8 GiB RAM: remote-setup will add swap and shrink Minikube; demos run slower."
save_state INSTANCE_TYPE "$CHOSEN"
save_state INSTANCE_MEM_MIB "$MEM"
echo
echo "Cost guard-rails that provision.sh adds: no Elastic IP / NAT / load balancer, one ${VOLUME_GB} GB gp3 volume,"
echo "auto-stop after ${IDLE_STOP_MINUTES} min idle, optional \$${BUDGET_USD} budget alert. Use stop.sh when you finish working."
