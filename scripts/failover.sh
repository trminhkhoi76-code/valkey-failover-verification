#!/usr/bin/env bash
set -euo pipefail
account="${1:?usage: scripts/failover.sh SANDBOX_ACCOUNT_ID REGION}"
region="${2:-ap-southeast-2}"
group=valkey-failover-lab
actual=$(aws sts get-caller-identity --query Account --output text)
[[ "$account" =~ ^[0-9]{12}$ && "$actual" == "$account" ]] || { echo "Account mismatch" >&2; exit 1; }
dir="evidence/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$dir"
aws elasticache describe-replication-groups --region "$region" --replication-group-id "$group" > "$dir/before.json"
python3 - "$dir/before.json" <<'PY'
import json, sys
group = json.load(open(sys.argv[1]))["ReplicationGroups"][0]
assert group["Status"] == "available", "Wait until group available"
assert group["AutomaticFailover"] == "enabled", "Automatic failover required"
assert len(group["NodeGroups"]) == 1, "Expected cluster mode disabled"
assert len(group["NodeGroups"][0]["NodeGroupMembers"]) == 2, "Expected two nodes"
assert group["Description"] == "Disposable failover test only", "Not the lab"
PY
shard=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["ReplicationGroups"][0]["NodeGroups"][0]["NodeGroupId"])' "$dir/before.json")
echo "Account $actual, region $region, replication group $group, shard $shard"
read -r -p "Type FAILOVER-LAB after both Java clients have a stable baseline: " confirm
[[ "$confirm" == FAILOVER-LAB ]] || exit 1
date -u +%FT%TZ | tee "$dir/trigger-utc.txt"
aws elasticache test-failover --region "$region" --replication-group-id "$group" --node-group-id "$shard" | tee "$dir/trigger.json"
for i in $(seq 1 60); do
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  aws elasticache describe-replication-groups --region "$region" --replication-group-id "$group" > "$dir/topology-$stamp.json" || echo "Topology read failed at $stamp" >&2
  sleep 5
done
aws elasticache describe-events --region "$region" --source-type replication-group --source-identifier "$group" --duration 60 > "$dir/events.json"
echo "Evidence: $dir. Keep Java running at least 5 minutes after the direct endpoint recovers."
