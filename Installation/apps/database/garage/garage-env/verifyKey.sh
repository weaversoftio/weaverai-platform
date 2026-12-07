#!/bin/bash
# Verify Garage key and show correct configuration
# Usage: verifyKey.sh [keyNameOrId]

set -e

garagePod=$(kubectl get pods -l app.kubernetes.io/name=garage -o custom-columns=:metadata.name --no-headers | head -n1)
if [ -z "$garagePod" ]; then
    echo "Error: No garage pod found"
    exit 1
fi

if [ -n "$1" ]; then
    KEY_QUERY=$1
    echo "Looking up key: $KEY_QUERY"
    echo ""
    
    # Try to get key info - it might be a key name or key ID
    KEY_INFO=$(kubectl exec $garagePod -c garage -- ./garage key info "$KEY_QUERY" 2>&1 || true)
    
    if echo "$KEY_INFO" | grep -q "No such key"; then
        echo "Key not found. Listing all keys:"
        echo ""
        kubectl exec $garagePod -c garage -- ./garage key list
        exit 1
    fi
    
    echo "$KEY_INFO"
    echo ""
    
    # Extract key name and ID
    KEY_NAME=$(echo "$KEY_INFO" | grep "^Name:" | awk '{print $2}' || echo "")
    KEY_ID=$(echo "$KEY_INFO" | grep "^Key ID:" | awk '{print $3}' || echo "")
    
    if [ -z "$KEY_NAME" ]; then
        echo "Could not parse key information"
        exit 1
    fi
    
    echo "=========================================="
    echo "Key Information"
    echo "=========================================="
    echo "Key Name: $KEY_NAME"
    echo "Key ID:   $KEY_ID"
    echo ""
    echo "⚠️  IMPORTANT: Use the KEY NAME ($KEY_NAME) as Access Key ID, NOT the Key ID"
    echo ""
    
    # Get secret key
    SECRET_KEY=$(kubectl exec $garagePod -c garage -- ./garage key info --show-secret "$KEY_NAME" 2>/dev/null | awk -F': *' '/^Secret key/ {print $2}' || echo "Could not retrieve secret key")
    
    if [ "$SECRET_KEY" != "Could not retrieve secret key" ]; then
        echo "Secret Key: $SECRET_KEY"
        echo ""
        echo "=========================================="
        echo "S3 Client Configuration"
        echo "=========================================="
        echo ""
        echo "Access Key ID:     $KEY_NAME  ⚠️  (use KEY NAME, not Key ID)"
        echo "Secret Access Key: $SECRET_KEY"
        echo "Region:            garage"
        echo "Endpoint:          http://192.0.2.10:3900"
        echo ""
    fi
    
    # Check bucket permissions
    echo "=========================================="
    echo "Bucket Permissions"
    echo "=========================================="
    echo ""
    BUCKETS=$(kubectl exec $garagePod -c garage -- ./garage bucket list 2>/dev/null | awk '{print $1}' | tail -n +2 || echo "")
    
    if [ -n "$BUCKETS" ]; then
        for BUCKET in $BUCKETS; do
            PERMS=$(kubectl exec $garagePod -c garage -- ./garage bucket info "$BUCKET" 2>/dev/null | grep -A 10 "Key permissions" || echo "")
            if echo "$PERMS" | grep -q "$KEY_NAME"; then
                echo "✓ Key has permissions on bucket: $BUCKET"
                echo "$PERMS" | grep -A 5 "$KEY_NAME" || true
            fi
        done
    else
        echo "No buckets found or could not list buckets"
    fi
    
else
    echo "Listing all Garage keys:"
    echo ""
    kubectl exec $garagePod -c garage -- ./garage key list
    echo ""
    echo "Usage: verifyKey.sh <keyNameOrId>"
    echo "Example: verifyKey.sh my-bucket-key"
    echo "Example: verifyKey.sh GKc3e1c633f81ff57888df88e9"
fi

