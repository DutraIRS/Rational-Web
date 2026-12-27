#!/usr/bin/env bash
# Once: a place for the image, the two roles that Amazon ECS works with, and a log for the migrations.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

trust() { # who may take the role
    echo '{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "'"$1"'"},
           "Action": "sts:AssumeRole"}]}'
}
managed=arn:aws:iam::aws:policy/service-role

aws ecr create-repository --repository-name guestbook
aws ecs create-cluster --cluster-name default
aws logs create-log-group --log-group-name /guestbook/migrate

aws iam create-role --role-name guestbook-execution \
    --assume-role-policy-document "$(trust ecs-tasks.amazonaws.com)"
aws iam attach-role-policy --role-name guestbook-execution \
    --policy-arn "$managed/AmazonECSTaskExecutionRolePolicy"
aws iam put-role-policy --role-name guestbook-execution --policy-name read-secrets --policy-document '{
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Action": "secretsmanager:GetSecretValue",
        "Resource": "arn:aws:secretsmanager:'"$AWS_REGION:$ACCOUNT"':secret:guestbook/*"}]}'

aws iam create-role --role-name guestbook-infrastructure \
    --assume-role-policy-document "$(trust ecs.amazonaws.com)"
aws iam attach-role-policy --role-name guestbook-infrastructure \
    --policy-arn "$managed/AmazonECSInfrastructureRoleforExpressGatewayServices"
