#!/usr/bin/env bash
set -euo pipefail

if [ -f deploy/state.json ]; then
  echo "ERROR: deploy/state.json already exists. Run ./deploy/down.sh first."
  exit 1
fi

if ! aws sts get-caller-identity --region us-east-1 >/dev/null 2>&1; then
  echo "ERROR: AWS credentials are missing or expired. Refresh Learner Lab credentials."
  exit 1
fi

: "${REPO_URL:?Set REPO_URL=https://github.com/<user>/distributed-shop-lab6.git}"
: "${DB_PASS:?Set DB_PASS='StrongPassword123!'}"

REGION="us-east-1"
PREFIX="lab6-shop"
SUFFIX="$(date +%s)"
BUCKET_NAME="${PREFIX}-receipts-${SUFFIX}"
KEY_NAME="${PREFIX}-key-${SUFFIX}"
DB_ID="${PREFIX}-db-${SUFFIX}"
DB_USER="admin"

MY_IP="$(curl -s https://checkip.amazonaws.com)/32"
VPC_ID="$(aws ec2 describe-vpcs --region "$REGION" --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)"
AMI_ID="$(aws ssm get-parameter --region "$REGION" \
  --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --query 'Parameter.Value' --output text)"

echo "==> 1. Creating SSH key ($KEY_NAME.pem)..."
mkdir -p deploy
aws ec2 create-key-pair --region "$REGION" --key-name "$KEY_NAME" \
  --query 'KeyMaterial' --output text > "deploy/${KEY_NAME}.pem"
chmod 400 "deploy/${KEY_NAME}.pem"

echo "==> 2. Creating S3 bucket ($BUCKET_NAME)..."
aws s3api create-bucket --bucket "$BUCKET_NAME" --region "$REGION" >/dev/null

echo "==> 3. Creating Security Groups..."
SG_SHOP="$(aws ec2 create-security-group --region "$REGION" --group-name "${PREFIX}-shop-sg-${SUFFIX}" \
  --description "Shop SG" --vpc-id "$VPC_ID" --query 'GroupId' --output text)"
SG_WH="$(aws ec2 create-security-group --region "$REGION" --group-name "${PREFIX}-wh-sg-${SUFFIX}" \
  --description "Warehouse SG" --vpc-id "$VPC_ID" --query 'GroupId' --output text)"
SG_BANK="$(aws ec2 create-security-group --region "$REGION" --group-name "${PREFIX}-bank-sg-${SUFFIX}" \
  --description "Bank SG" --vpc-id "$VPC_ID" --query 'GroupId' --output text)"
SG_RDS="$(aws ec2 create-security-group --region "$REGION" --group-name "${PREFIX}-rds-sg-${SUFFIX}" \
  --description "RDS SG" --vpc-id "$VPC_ID" --query 'GroupId' --output text)"

aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_SHOP" --protocol tcp --port 8080 --cidr 0.0.0.0/0 >/dev/null
aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_SHOP" --protocol tcp --port 22 --cidr "$MY_IP" >/dev/null

aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_WH" --protocol tcp --port 8081 --source-group "$SG_SHOP" >/dev/null
aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_WH" --protocol tcp --port 22 --cidr "$MY_IP" >/dev/null

aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_BANK" --protocol tcp --port 8082 --source-group "$SG_SHOP" >/dev/null
aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_BANK" --protocol tcp --port 22 --cidr "$MY_IP" >/dev/null

for SG in "$SG_SHOP" "$SG_WH" "$SG_BANK"; do
  aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_RDS" --protocol tcp --port 3306 --source-group "$SG" >/dev/null
done

echo "==> 4. Creating RDS MySQL Single-AZ ($DB_ID)..."
aws rds create-db-instance \
  --region "$REGION" \
  --db-instance-identifier "$DB_ID" \
  --db-instance-class db.t3.micro \
  --engine mysql \
  --allocated-storage 20 \
  --master-username "$DB_USER" \
  --master-user-password "$DB_PASS" \
  --vpc-security-group-ids "$SG_RDS" \
  --no-multi-az \
  --no-publicly-accessible \
  --backup-retention-period 0 >/dev/null

aws rds wait db-instance-available --region "$REGION" --db-instance-identifier "$DB_ID"
DB_HOST="$(aws rds describe-db-instances --region "$REGION" --db-instance-identifier "$DB_ID" \
  --query 'DBInstances[0].Endpoint.Address' --output text)"
echo "RDS ready: $DB_HOST"

make_userdata() {
  local SERVICE="$1"
  local ENV_CONTENT="$2"
  local OUT_FILE="$3"
  cat <<EOF > "$OUT_FILE"
#!/bin/bash
set -euxo pipefail
dnf update -y
dnf install -y python3 python3-pip git mariadb105
git clone "${REPO_URL}" /opt/app
pip3 install --ignore-installed -r /opt/app/services/${SERVICE}/requirements.txt
chmod +x /opt/app/deploy/backup.sh || true

cat <<'ENVEOF' > /etc/${SERVICE}.env
${ENV_CONTENT}
ENVEOF

cat <<'SVCEOF' > /etc/systemd/system/${SERVICE}.service
[Unit]
Description=${SERVICE} service
After=network.target

[Service]
EnvironmentFile=/etc/${SERVICE}.env
WorkingDirectory=/opt/app/services/${SERVICE}
ExecStart=/usr/bin/python3 /opt/app/services/${SERVICE}/app.py
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
SVCEOF

systemctl daemon-reload
systemctl enable --now ${SERVICE}
EOF
}

echo "==> 5. Launching EC2 for warehouse..."
make_userdata "warehouse" "DB_HOST=${DB_HOST}
DB_PORT=3306
DB_USER=${DB_USER}
DB_PASSWORD=${DB_PASS}
DB_NAME=warehouse
NAIVE_MODE=0" "/tmp/ud_warehouse.sh"

WH_ID="$(aws ec2 run-instances --region "$REGION" --image-id "$AMI_ID" --instance-type t3.micro \
  --key-name "$KEY_NAME" --security-group-ids "$SG_WH" \
  --iam-instance-profile Name=LabInstanceProfile \
  --user-data file:///tmp/ud_warehouse.sh \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${PREFIX}-warehouse}]" \
  --query 'Instances[0].InstanceId' --output text)"

echo "==> 6. Launching EC2 for bank..."
make_userdata "bank" "DB_HOST=${DB_HOST}
DB_PORT=3306
DB_USER=${DB_USER}
DB_PASSWORD=${DB_PASS}
DB_NAME=bank" "/tmp/ud_bank.sh"

BANK_ID="$(aws ec2 run-instances --region "$REGION" --image-id "$AMI_ID" --instance-type t3.micro \
  --key-name "$KEY_NAME" --security-group-ids "$SG_BANK" \
  --iam-instance-profile Name=LabInstanceProfile \
  --user-data file:///tmp/ud_bank.sh \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${PREFIX}-bank}]" \
  --query 'Instances[0].InstanceId' --output text)"

aws ec2 wait instance-running --region "$REGION" --instance-ids "$WH_ID" "$BANK_ID"
WH_PRIV_IP="$(aws ec2 describe-instances --region "$REGION" --instance-ids "$WH_ID" \
  --query 'Reservations[0].Instances[0].PrivateIpAddress' --output text)"
BANK_PRIV_IP="$(aws ec2 describe-instances --region "$REGION" --instance-ids "$BANK_ID" \
  --query 'Reservations[0].Instances[0].PrivateIpAddress' --output text)"

echo "==> 7. Launching EC2 for shop..."
make_userdata "shop" "DB_HOST=${DB_HOST}
DB_PORT=3306
DB_USER=${DB_USER}
DB_PASSWORD=${DB_PASS}
DB_NAME=shop
WAREHOUSE_URL=http://${WH_PRIV_IP}:8081
BANK_URL=http://${BANK_PRIV_IP}:8082
S3_BUCKET=${BUCKET_NAME}
AWS_REGION=${REGION}
USE_2PC=0
DECISION_DELAY=0" "/tmp/ud_shop.sh"

SHOP_ID="$(aws ec2 run-instances --region "$REGION" --image-id "$AMI_ID" --instance-type t3.micro \
  --key-name "$KEY_NAME" --security-group-ids "$SG_SHOP" \
  --iam-instance-profile Name=LabInstanceProfile \
  --user-data file:///tmp/ud_shop.sh \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${PREFIX}-shop}]" \
  --query 'Instances[0].InstanceId' --output text)"

aws ec2 wait instance-running --region "$REGION" --instance-ids "$SHOP_ID"

get_pub_ip() {
  aws ec2 describe-instances --region "$REGION" --instance-ids "$1" \
    --query 'Reservations[0].Instances[0].PublicIpAddress' --output text
}
SHOP_PUB_IP="$(get_pub_ip "$SHOP_ID")"
WH_PUB_IP="$(get_pub_ip "$WH_ID")"
BANK_PUB_IP="$(get_pub_ip "$BANK_ID")"

cat <<EOF > deploy/state.json
{
  "region": "${REGION}",
  "bucket": "${BUCKET_NAME}",
  "key_name": "${KEY_NAME}",
  "db_id": "${DB_ID}",
  "db_host": "${DB_HOST}",
  "shop_id": "${SHOP_ID}",
  "wh_id": "${WH_ID}",
  "bank_id": "${BANK_ID}",
  "sg_shop": "${SG_SHOP}",
  "sg_wh": "${SG_WH}",
  "sg_bank": "${SG_BANK}",
  "sg_rds": "${SG_RDS}",
  "shop_ip": "${SHOP_PUB_IP}",
  "wh_ip": "${WH_PUB_IP}",
  "bank_ip": "${BANK_PUB_IP}",
  "wh_priv_ip": "${WH_PRIV_IP}",
  "bank_priv_ip": "${BANK_PRIV_IP}"
}
EOF

cat <<EOF > deploy/env.sh
export SHOP_IP="${SHOP_PUB_IP}"
export WH_IP="${WH_PUB_IP}"
export BANK_IP="${BANK_PUB_IP}"
export WH_PRIV_IP="${WH_PRIV_IP}"
export BANK_PRIV_IP="${BANK_PRIV_IP}"
export KEY_FILE="deploy/${KEY_NAME}.pem"
export BUCKET_NAME="${BUCKET_NAME}"
EOF

echo "DONE. Wait ~1-2 min for user-data to finish."
echo "Shop API: http://${SHOP_PUB_IP}:8080/state"
echo "S3 Bucket: ${BUCKET_NAME}"