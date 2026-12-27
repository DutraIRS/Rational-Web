#!/usr/bin/env bash
# Run the migrations of an image once, inside the network, and fail if they fail: bash aws/migrate.sh IMAGE
set -euo pipefail
source "$(dirname "$0")/settings.sh"

task=$(aws ecs register-task-definition --family guestbook-migrate --requires-compatibilities FARGATE \
    --network-mode awsvpc --cpu 256 --memory 512 \
    --execution-role-arn "arn:aws:iam::$ACCOUNT:role/guestbook-execution" \
    --container-definitions '[{
        "name": "migrate", "image": "'"$1"'", "command": ["python", "-m", "rational", "db", "upgrade", "app.py"],
        "secrets": [{"name": "DATABASE_URL", "valueFrom": "'"$(secret database-url)"'"}],
        "logConfiguration": {"logDriver": "awslogs", "options": {"awslogs-group": "/guestbook/migrate",
            "awslogs-region": "'"$AWS_REGION"'", "awslogs-stream-prefix": "migrate"}}}]' \
    --query taskDefinition.taskDefinitionArn --output text)
run=$(aws ecs run-task --launch-type FARGATE --task-definition "$task" \
    --network-configuration "awsvpcConfiguration={subnets=[${SUBNETS[0]}],assignPublicIp=ENABLED}" \
    --query "tasks[0].taskArn" --output text)
aws ecs wait tasks-stopped --tasks "$run"
code=$(aws ecs describe-tasks --tasks "$run" --query "tasks[0].containers[0].exitCode" --output text)
[ "$code" = 0 ] || { echo "the migration failed: read the log group /guestbook/migrate"; exit 1; }
