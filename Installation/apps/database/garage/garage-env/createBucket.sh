#!/bin/bash
# Provision a Garage bucket + access key + Kubernetes Secret with creds.
# Idempotent: re-runs are safe.
set -Eeuo pipefail
IFS=$'\n\t'

help() {
    echo "Usage: createBucket.sh <bucketName> <namespace>"
}

BUCKET_NAME="${1:-}"
NAMESPACE="${2:-}"

[ -z "$BUCKET_NAME" ] || [ -z "$NAMESPACE" ] && { help; exit 1; }

# Anchored prefix-strip parser: tolerates Garage CLI variants that emit extra
# "Secret key (...)" lines, embedded colons, or trailing whitespace.
parse_field() {
    local label="$1"
    awk -v lbl="^${label}:[[:space:]]+" '$0 ~ lbl { sub(lbl, ""); print; exit }'
}

createBucket() {
    local bucketName="$1"

    garagePod=$(kubectl get pods -n "$NAMESPACE" -l app.kubernetes.io/name=garage -o jsonpath='{.items[0].metadata.name}')
    [ -z "$garagePod" ] && { echo "ERROR: no garage pod in ns=$NAMESPACE"; exit 1; }
    [ "$(kubectl get pod "$garagePod" -n "$NAMESPACE" -o jsonpath='{.status.phase}')" = "Running" ] \
        || { echo "ERROR: garage pod not Running"; exit 1; }

    kubectl exec -n "$NAMESPACE" "$garagePod" -c garage -- ./garage bucket create "$bucketName" || true
    kubectl exec -n "$NAMESPACE" "$garagePod" -c garage -- ./garage key create "$bucketName-key" || true
    kubectl exec -n "$NAMESPACE" "$garagePod" -c garage -- ./garage bucket allow "$bucketName" --key "$bucketName-key" --read --write

    ACCESS_KEY_ID=$(kubectl exec -n "$NAMESPACE" "$garagePod" -c garage -- ./garage key info "$bucketName-key" | parse_field "Key ID")
    SECRET_KEY=$(kubectl exec -n "$NAMESPACE" "$garagePod" -c garage -- ./garage key info --show-secret "$bucketName-key" | parse_field "Secret key")

    [[ "$ACCESS_KEY_ID" =~ ^[A-Za-z0-9]+$ ]] || { echo "ERROR: parsed ACCESS_KEY_ID is empty or non-alphanumeric"; exit 1; }
    [[ "$SECRET_KEY"    =~ ^[A-Za-z0-9]+$ ]] || { echo "ERROR: parsed SECRET_KEY is empty or non-alphanumeric"; exit 1; }

    # Round-trip: confirm the parsed creds actually authenticate against Garage.
    # Uses a short-lived in-cluster pod talking to garage:3900 directly.
    if ! kubectl run -n "$NAMESPACE" --rm -i --quiet --restart=Never --image=python:3.12-slim \
            "s3verify-${bucketName}-$$" --env=AK="$ACCESS_KEY_ID" --env=SK="$SECRET_KEY" \
            --env=BKT="$bucketName" --env=NS="$NAMESPACE" -- \
            sh -c 'pip install -q boto3 botocore >/dev/null 2>&1 && python -c "
import os, boto3
from botocore.config import Config
s = boto3.client(\"s3\",
  endpoint_url=f\"http://garage.{os.environ[\"NS\"]}.svc.cluster.local:3900\",
  region_name=\"garage\",
  aws_access_key_id=os.environ[\"AK\"],
  aws_secret_access_key=os.environ[\"SK\"],
  config=Config(signature_version=\"s3v4\", s3={\"addressing_style\":\"path\"}))
s.list_objects_v2(Bucket=os.environ[\"BKT\"])
print(\"verified\")"' 2>&1 | grep -q "^verified$"; then
        echo "ERROR: round-trip auth failed — parsed creds do not authenticate against garage:3900"
        exit 1
    fi

    kubectl create secret generic "$bucketName-bucket-secret" -n "$NAMESPACE" \
        --from-literal=access-key-id="$ACCESS_KEY_ID" \
        --from-literal=secret-key="$SECRET_KEY" \
        --from-literal=key-name="$bucketName-key" \
        --from-literal=bucket-name="$bucketName" \
        --dry-run=client -o yaml | kubectl apply -f -

    echo "Bucket: $bucketName"
    echo "Key: $bucketName-key"
    echo "Secret: $bucketName-bucket-secret (ns=$NAMESPACE)"
    echo "S3 endpoint (in-cluster): http://garage.${NAMESPACE}.svc.cluster.local:3900"
}

createBucket "$BUCKET_NAME"
