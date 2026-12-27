#!/usr/bin/env bash
# Once: PostgreSQL, Redis and the app's three secrets. Only the default network can reach the two servers.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

group=$(aws ec2 create-security-group --group-name guestbook-data --description "PostgreSQL and Redis" \
    --vpc-id "$VPC" --query GroupId --output text)
for port in 5432 6379; do
    aws ec2 authorize-security-group-ingress --group-id "$group" --protocol tcp --port "$port" --cidr "$NETWORK"
done

password=$(openssl rand -hex 24)
aws rds create-db-instance --db-instance-identifier guestbook --engine postgres \
    --db-instance-class db.t4g.micro --allocated-storage 20 --storage-encrypted --backup-retention-period 7 \
    --db-name guestbook --master-username guestbook --master-user-password "$password" \
    --vpc-security-group-ids "$group" --no-publicly-accessible

aws elasticache create-cache-subnet-group --cache-subnet-group-name guestbook \
    --cache-subnet-group-description "The default network" --subnet-ids "${SUBNETS[@]}"
aws elasticache create-replication-group --replication-group-id guestbook \
    --replication-group-description "Sessions and pages" --engine valkey --cache-node-type cache.t4g.micro \
    --num-cache-clusters 1 --transit-encryption-enabled --cache-subnet-group-name guestbook \
    --security-group-ids "$group"

aws rds wait db-instance-available --db-instance-identifier guestbook
aws elasticache wait replication-group-available --replication-group-id guestbook
database=$(aws rds describe-db-instances --db-instance-identifier guestbook \
    --query "DBInstances[0].Endpoint.Address" --output text)
redis=$(aws elasticache describe-replication-groups --replication-group-id guestbook \
    --query "ReplicationGroups[0].NodeGroups[0].PrimaryEndpoint.Address" --output text)

aws secretsmanager create-secret --name guestbook/secret-key --secret-string "$(openssl rand -hex 32)"
aws secretsmanager create-secret --name guestbook/redis-url --secret-string "rediss://$redis:6379/0"
aws secretsmanager create-secret --name guestbook/database-url \
    --secret-string "postgresql+asyncpg://guestbook:$password@$database:5432/guestbook?ssl=require"
