#!/usr/bin/env bash
# Once: let the workflows of one branch of one repository deploy, without a password stored at GitHub.
#   bash aws/github.sh repo:you/guestbook:ref:refs/heads/main
set -euo pipefail
source "$(dirname "$0")/settings.sh"

aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com \
    --client-id-list sts.amazonaws.com
aws iam create-role --role-name guestbook-deploy --assume-role-policy-document '{"Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity",
        "Principal": {"Federated": "arn:aws:iam::'"$ACCOUNT"':oidc-provider/token.actions.githubusercontent.com"},
        "Condition": {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
            "token.actions.githubusercontent.com:sub": "'"$1"'"}}}]}'
aws iam put-role-policy --role-name guestbook-deploy --policy-name deploy --policy-document file://aws/deploy-policy.json
echo "arn:aws:iam::$ACCOUNT:role/guestbook-deploy"
