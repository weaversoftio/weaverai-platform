#!/bin/bash
# Helper script to get Garage S3 credentials and generate client configuration
# Usage: getS3Config.sh <bucketName> [endpoint]

set -e

help() {
    echo "Usage: getS3Config.sh <bucketName> [endpoint]"
    echo "  bucketName: Name of the bucket (e.g., my-bucket)"
    echo "  endpoint:   Optional Garage endpoint URL (default: http://192.0.2.10:3900)"
    echo ""
    echo "This script extracts credentials from Kubernetes secrets and displays"
    echo "configuration for various S3 clients."
}

if [ -z "$1" ]; then
    help
    exit 1
fi

BUCKET_NAME=$1
ENDPOINT=${2:-"http://192.0.2.10:3900"}
SECRET_NAME="${BUCKET_NAME}-bucket-secret"

# Check if secret exists
if ! kubectl get secret "$SECRET_NAME" &>/dev/null; then
    echo "Error: Secret '$SECRET_NAME' not found"
    echo "Available secrets:"
    kubectl get secrets | grep bucket-secret || echo "  (none found)"
    exit 1
fi

# Extract values
ACCESS_KEY=$(kubectl get secret "$SECRET_NAME" -o jsonpath='{.data.key-name}' | base64 -d)
SECRET_KEY=$(kubectl get secret "$SECRET_NAME" -o jsonpath='{.data.secret-key}' | base64 -d)
BUCKET=$(kubectl get secret "$SECRET_NAME" -o jsonpath='{.data.bucket-name}' | base64 -d)

echo "=========================================="
echo "Garage S3 Configuration for: $BUCKET_NAME"
echo "=========================================="
echo ""
echo "CREDENTIALS:"
echo "  Access Key ID:     $ACCESS_KEY"
echo "  Secret Access Key: $SECRET_KEY"
echo "  Bucket Name:       $BUCKET"
echo "  Endpoint:          $ENDPOINT"
echo "  Region:            garage ⚠️  (CRITICAL: must be 'garage', not 'us-east-1')"
echo ""
echo "=========================================="
echo "AWS CLI Configuration"
echo "=========================================="
echo ""
echo "Add to ~/.aws/credentials:"
echo "[garage-$BUCKET_NAME]"
echo "aws_access_key_id = $ACCESS_KEY"
echo "aws_secret_access_key = $SECRET_KEY"
echo ""
echo "Add to ~/.aws/config:"
echo "[profile garage-$BUCKET_NAME]"
echo "region = garage"
echo "s3 ="
echo "    endpoint_url = $ENDPOINT"
echo "    signature_version = s3v4"
echo ""
echo "Usage:"
echo "  aws --profile garage-$BUCKET_NAME s3 ls"
echo ""
echo "=========================================="
echo "Environment Variables"
echo "=========================================="
echo ""
echo "export AWS_ACCESS_KEY_ID=\"$ACCESS_KEY\""
echo "export AWS_SECRET_ACCESS_KEY=\"$SECRET_KEY\""
echo "export AWS_DEFAULT_REGION=\"garage\""
echo "export AWS_ENDPOINT_URL=\"$ENDPOINT\""
echo ""
echo "=========================================="
echo "S3 Browser Client Settings"
echo "=========================================="
echo ""
echo "Access Key ID:     $ACCESS_KEY"
echo "Secret Key:        $SECRET_KEY"
echo "Region:            garage ⚠️  (NOT us-east-1!)"
echo "Endpoint:          $ENDPOINT"
echo "Path Style:        Enabled (if available)"
echo ""
echo "=========================================="
echo "Python boto3 Example"
echo "=========================================="
echo ""
cat <<PYTHON
import boto3

s3_client = boto3.client(
    's3',
    endpoint_url='$ENDPOINT',
    aws_access_key_id='$ACCESS_KEY',
    aws_secret_access_key='$SECRET_KEY',
    region_name='garage'  # ⚠️ Must be "garage"
)

# List buckets
response = s3_client.list_buckets()
print(response)

# List objects in bucket
response = s3_client.list_objects_v2(Bucket='$BUCKET')
print(response)
PYTHON
echo ""
echo "=========================================="
echo "rclone Configuration"
echo "=========================================="
echo ""
echo "Add to ~/.config/rclone/rclone.conf:"
echo "[garage-$BUCKET_NAME]"
echo "type = s3"
echo "provider = Other"
echo "access_key_id = $ACCESS_KEY"
echo "secret_access_key = $SECRET_KEY"
echo "endpoint = $ENDPOINT"
echo "region = garage"
echo ""
echo "Usage:"
echo "  rclone lsd garage-$BUCKET_NAME:"
echo "  rclone ls garage-$BUCKET_NAME:$BUCKET"
echo ""
echo "=========================================="

