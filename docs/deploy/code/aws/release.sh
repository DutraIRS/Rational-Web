#!/usr/bin/env bash
# Every deploy: build the image, migrate the database, then start the new version in place of the old one.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
docker build --platform linux/amd64 --tag "$IMAGE" .
docker push "$IMAGE"
bash "$(dirname "$0")/migrate.sh" "$IMAGE"

container='{
    "image": "'"$IMAGE"'", "containerPort": 8000, "command": ["python", "'"$PROGRAM"'", "--prod"],
    "environment": [{"name": "FORWARDED_ALLOW_IPS", "value": "'"$NETWORK"'"}],
    "secrets": [
        {"name": "RATIONAL_SECRET_KEY", "valueFrom": "'"$(secret secret-key)"'"},
        {"name": "DATABASE_URL", "valueFrom": "'"$(secret database-url)"'"},
        {"name": "REDIS_URL", "valueFrom": "'"$(secret redis-url)"'"}]}'
service=arn:aws:ecs:$AWS_REGION:$ACCOUNT:service/default/$SERVICE

if aws ecs describe-express-gateway-service --service-arn "$service" >/dev/null 2>&1; then
    aws ecs update-express-gateway-service --service-arn "$service" --primary-container "$container"
else
    aws ecs create-express-gateway-service --service-name "$SERVICE" --primary-container "$container" \
        --cpu 512 --memory 1024 --health-check-path /_rational/ready \
        --scaling-target minTaskCount=1,maxTaskCount=1 \
        --execution-role-arn "arn:aws:iam::$ACCOUNT:role/guestbook-execution" \
        --infrastructure-role-arn "arn:aws:iam::$ACCOUNT:role/guestbook-infrastructure"
fi
echo "https://$SERVICE.ecs.$AWS_REGION.on.aws"
