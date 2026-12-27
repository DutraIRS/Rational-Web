#!/usr/bin/env bash
# Every deploy to AWS Lambda. The first one also makes the function and its public address.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
docker build --platform linux/amd64 --tag guestbook .
docker build --platform linux/amd64 --provenance=false --tag "$IMAGE" --file aws/Dockerfile.lambda .
docker push "$IMAGE"
bash "$(dirname "$0")/migrate.sh" "$IMAGE"

# --query keeps the secrets, which are in the full answer, out of the log
if aws lambda get-function --function-name "$SERVICE" >/dev/null 2>&1; then
    aws lambda update-function-code --function-name "$SERVICE" --image-uri "$IMAGE" --query LastModified --output text
    aws lambda wait function-updated-v2 --function-name "$SERVICE"
    exit
fi

value() { aws secretsmanager get-secret-value --secret-id "guestbook/$1" --query SecretString --output text; }
aws iam create-role --role-name "$SERVICE-lambda" --assume-role-policy-document '{"Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name "$SERVICE-lambda" \
    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole
sleep 15 # a new role takes some seconds to be known everywhere
aws lambda create-function --function-name "$SERVICE" --package-type Image --code "ImageUri=$IMAGE" \
    --query FunctionArn --output text \
    --role "arn:aws:iam::$ACCOUNT:role/$SERVICE-lambda" --timeout 30 --memory-size 1024 \
    --image-config '{"Command": ["python", "'"$PROGRAM"'", "--prod"]}' \
    --vpc-config "$(printf '{"SubnetIds": ["%s", "%s"], "SecurityGroupIds": ["%s"]}' "${SUBNETS[0]}" "${SUBNETS[1]}" \
        "$(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=$VPC" Name=group-name,Values=default \
            --query "SecurityGroups[0].GroupId" --output text)")" \
    --environment '{"Variables": {"RATIONAL_SECRET_KEY": "'"$(value secret-key)"'",
        "DATABASE_URL": "'"$(value database-url)"'", "REDIS_URL": "'"$(value redis-url)"'"}}'
aws lambda wait function-active-v2 --function-name "$SERVICE"

aws lambda create-function-url-config --function-name "$SERVICE" --auth-type NONE
aws lambda add-permission --function-name "$SERVICE" --statement-id public-url --principal '*' \
    --action lambda:InvokeFunctionUrl --function-url-auth-type NONE
aws lambda add-permission --function-name "$SERVICE" --statement-id public-invoke --principal '*' \
    --action lambda:InvokeFunction --invoked-via-function-url
