# Garage bucket bootstrap

Helpers for provisioning a Garage bucket + access key + Kubernetes Secret holding the creds. Used after `helm install garage` and before installing any app that needs S3 storage.

## createBucket.sh

```
./createBucket.sh <bucketName> <namespace>
```

- Idempotent: bucket / key creation use `|| true`; allow + secret apply are upserts.
- Validates parsed creds (alphanumeric) and round-trips through `s3:ListObjectsV2` against `garage.<namespace>.svc.cluster.local:3900` before writing the Secret. If the parser regresses (Garage output format change) the script aborts with a clear error.
- Writes Secret `<bucketName>-bucket-secret` with keys: `access-key-id`, `secret-key`, `key-name`, `bucket-name`.

## Reading creds (paste into installer form)

```
kubectl get secret <bucketName>-bucket-secret -n <ns> -o jsonpath='{.data.access-key-id}' | base64 -d
kubectl get secret <bucketName>-bucket-secret -n <ns> -o jsonpath='{.data.secret-key}'    | base64 -d
```

## Example: give an app its own bucket

- bucket name: the app's name, for example `my-app`
- namespace: same as the Garage release
- S3 endpoint (cluster-internal): `http://garage.<ns>.svc.cluster.local:3900`

End-to-end: install Garage → run `createBucket.sh my-app <ns>` → read the creds → install the app from the
platform UI and paste the endpoint, bucket name, access key and secret key into its S3 fields.

## Other helpers

- `getS3Config.sh` — print bucket-secret as a shell-source-able config block.
- `verifyKey.sh` — independent auth round-trip for an existing bucket-secret.
