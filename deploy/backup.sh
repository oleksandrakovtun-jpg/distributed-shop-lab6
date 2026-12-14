#!/usr/bin/env bash
set -euo pipefail

if [ -f /etc/shop.env ]; then
  set -a
  source /etc/shop.env
  set +a
fi

: "${DB_HOST:?DB_HOST is required}"
: "${DB_USER:?DB_USER is required}"
: "${DB_PASSWORD:?DB_PASSWORD is required}"
: "${S3_BUCKET:?S3_BUCKET is required}"
AWS_REGION="${AWS_REGION:-us-east-1}"

TS="$(date +%Y%m%d_%H%M%S)"
FILE="/tmp/db_backup_${TS}.sql"

mysqldump -h "$DB_HOST" -u "$DB_USER" -p"$DB_PASSWORD" \
  --databases shop warehouse bank --single-transaction --routines --triggers > "$FILE"

aws s3 cp "$FILE" "s3://${S3_BUCKET}/backups/db_backup_${TS}.sql" --region "$AWS_REGION"
rm -f "$FILE"
echo "Backup uploaded to s3://${S3_BUCKET}/backups/db_backup_${TS}.sql"
