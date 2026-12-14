#!/usr/bin/env bash
set -euo pipefail

if [ ! -f deploy/state.json ]; then
  echo "ERROR: deploy/state.json not found."
  exit 1
fi

read_json() { python3 -c "import json; print(json.load(open('deploy/state.json'))['$1'])"; }

REGION="$(read_json region)"
BUCKET="$(read_json bucket)"
KEY_NAME="$(read_json key_name)"
DB_ID="$(read_json db_id)"
SHOP_ID="$(read_json shop_id)"
WH_ID="$(read_json wh_id)"
BANK_ID="$(read_json bank_id)"
SG_SHOP="$(read_json sg_shop)"
SG_WH="$(read_json sg_wh)"
SG_BANK="$(read_json sg_bank)"
SG_RDS="$(read_json sg_rds)"

echo "==> 1. Terminating EC2 instances..."
aws ec2 terminate-instances --region "$REGION" --instance-ids "$SHOP_ID" "$WH_ID" "$BANK_ID" >/dev/null
aws ec2 wait instance-terminated --region "$REGION" --instance-ids "$SHOP_ID" "$WH_ID" "$BANK_ID"

echo "==> 2. Deleting RDS instance ($DB_ID)..."
aws rds delete-db-instance --region "$REGION" --db-instance-identifier "$DB_ID" \
  --skip-final-snapshot --delete-automated-backups >/dev/null
aws rds wait db-instance-deleted --region "$REGION" --db-instance-identifier "$DB_ID"

echo "==> 3. Emptying and deleting S3 bucket ($BUCKET)..."
aws s3 rm "s3://${BUCKET}" --recursive --region "$REGION" || true
aws s3api delete-bucket --bucket "$BUCKET" --region "$REGION"

echo "==> 4. Deleting Security Groups..."
for SG in "$SG_RDS" "$SG_WH" "$SG_BANK" "$SG_SHOP"; do
  for attempt in $(seq 1 12); do
    if aws ec2 delete-security-group --region "$REGION" --group-id "$SG" 2>/dev/null; then
      echo "Deleted $SG"
      break
    fi
    echo "Waiting for $SG ($attempt/12)..."
    sleep 5
  done
done

echo "==> 5. Deleting SSH key..."
aws ec2 delete-key-pair --region "$REGION" --key-name "$KEY_NAME" || true
rm -f "deploy/${KEY_NAME}.pem" deploy/state.json deploy/env.sh
echo "All resources removed."
