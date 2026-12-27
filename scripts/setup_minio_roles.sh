#!/usr/bin/env bash
set -euo pipefail

# Provision MinIO buckets, 3 least-privilege IAM principals, and optional Bucket Notification
# for the local Toko Emulator + AIKOTO Cách B closed-loop sandbox.
#
# Usage:
#   MINIO_ENDPOINT=http://127.0.0.1:9000 \
#   MINIO_ROOT_USER=minioadmin \
#   MINIO_ROOT_PASSWORD=minioadmin \
#   bash scripts/setup_minio_roles.sh

MINIO_ENDPOINT="${MINIO_ENDPOINT:-http://127.0.0.1:9000}"
MINIO_ROOT_USER="${MINIO_ROOT_USER:-minioadmin}"
MINIO_ROOT_PASSWORD="${MINIO_ROOT_PASSWORD:-minioadmin}"
OUTBOUND_BUCKET="${OUTBOUND_BUCKET:-aitoko-outbound}"
INTERNAL_BUCKET="${INTERNAL_BUCKET:-aitoko-internal}"
READER_USER="${READER_USER:-toko-integration-reader}"
READER_SECRET="${READER_SECRET:-toko_reader_secret_local}"
REPORTER_USER="${REPORTER_USER:-toko-report-writer}"
REPORTER_SECRET="${REPORTER_SECRET:-toko_reporter_secret_local}"
WRITER_USER="${WRITER_USER:-aitoko-writer}"
WRITER_SECRET="${WRITER_SECRET:-aitoko_writer_secret_local}"
ALIAS="${MC_ALIAS:-tokolocal}"

if ! command -v mc >/dev/null 2>&1; then
  echo "ERROR: MinIO client 'mc' not found in PATH." >&2
  echo "Run inside the minio container or install mc from https://min.io/docs/minio/linux/reference/minio-mc.html" >&2
  exit 1
fi

mc alias set "${ALIAS}" "${MINIO_ENDPOINT}" "${MINIO_ROOT_USER}" "${MINIO_ROOT_PASSWORD}"
mc mb --ignore-existing "${ALIAS}/${INTERNAL_BUCKET}"
mc mb --ignore-existing "${ALIAS}/${OUTBOUND_BUCKET}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

cat <<EOF > "${TMP_DIR}/toko-reader-policy.json"
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": ["arn:aws:s3:::${OUTBOUND_BUCKET}"],
      "Condition": { "StringLike": { "s3:prefix": ["toko/*"] } }
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject"],
      "Resource": ["arn:aws:s3:::${OUTBOUND_BUCKET}/toko/*"]
    }
  ]
}
EOF

cat <<EOF > "${TMP_DIR}/toko-reporter-policy.json"
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject"],
      "Resource": ["arn:aws:s3:::${OUTBOUND_BUCKET}/toko-reports/*"]
    }
  ]
}
EOF

cat <<EOF > "${TMP_DIR}/aitoko-writer-policy.json"
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetObject", "s3:PutObject"],
      "Resource": [
        "arn:aws:s3:::${OUTBOUND_BUCKET}",
        "arn:aws:s3:::${OUTBOUND_BUCKET}/toko/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetObject"],
      "Resource": [
        "arn:aws:s3:::${OUTBOUND_BUCKET}",
        "arn:aws:s3:::${OUTBOUND_BUCKET}/toko-reports/*"
      ]
    }
  ]
}
EOF

mc admin policy create "${ALIAS}" toko-reader-only "${TMP_DIR}/toko-reader-policy.json"
mc admin policy create "${ALIAS}" toko-report-writer "${TMP_DIR}/toko-reporter-policy.json"
mc admin policy create "${ALIAS}" aitoko-writer-policy "${TMP_DIR}/aitoko-writer-policy.json"

mc admin user add "${ALIAS}" "${READER_USER}" "${READER_SECRET}" || true
mc admin user add "${ALIAS}" "${REPORTER_USER}" "${REPORTER_SECRET}" || true
mc admin user add "${ALIAS}" "${WRITER_USER}" "${WRITER_SECRET}" || true

mc admin policy attach "${ALIAS}" toko-reader-only --user "${READER_USER}"
mc admin policy attach "${ALIAS}" toko-report-writer --user "${REPORTER_USER}"
mc admin policy attach "${ALIAS}" aitoko-writer-policy --user "${WRITER_USER}"

echo "MinIO roles ready:"
echo "  - ${WRITER_USER} (put/get toko/*, get toko-reports/*)"
echo "  - ${READER_USER} (read-only toko/*; Put/Delete/internal denied)"
echo "  - ${REPORTER_USER} (put-only toko-reports/*)"
echo ""
echo "Optional Bucket Notification (requires MINIO_NOTIFY_WEBHOOK_ENABLE_TOKO=on on MinIO server):"
echo "  mc event add ${ALIAS}/${OUTBOUND_BUCKET} arn:minio:sqs::TOKO:webhook --event get --prefix toko/ --suffix .csv"
echo "  mc event add ${ALIAS}/${OUTBOUND_BUCKET} arn:minio:sqs::TOKO:webhook --event put --prefix toko-reports/ --suffix .json"
