#!/usr/bin/env bash
# Once: PostgreSQL, Redis, the app's three secrets, and the account that may use them.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

gcloud services enable artifactregistry.googleapis.com cloudresourcemanager.googleapis.com compute.googleapis.com \
    iam.googleapis.com iamcredentials.googleapis.com redis.googleapis.com run.googleapis.com \
    secretmanager.googleapis.com sqladmin.googleapis.com sts.googleapis.com
gcloud iam service-accounts create guestbook
sleep 60 # a new account takes about a minute to be known everywhere
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$ACCOUNT" --role roles/cloudsql.client \
    --condition None

password=$(openssl rand -hex 24)
gcloud sql instances create guestbook --region "$REGION" --database-version POSTGRES_17 \
    --edition enterprise --tier db-f1-micro --backup-start-time 03:00
gcloud sql databases create guestbook --instance guestbook
gcloud sql users create guestbook --instance guestbook --password "$password"

# Redis gets an address of the default network and is not reachable from outside it
gcloud redis instances create guestbook --region "$REGION" --size 1 --redis-version redis_7_2 --network default
redis=$(gcloud redis instances describe guestbook --region "$REGION" --format "value(host)")

save() {
    printf %s "$2" | gcloud secrets create "guestbook-$1" --data-file -
    gcloud secrets add-iam-policy-binding "guestbook-$1" --member "serviceAccount:$ACCOUNT" \
        --role roles/secretmanager.secretAccessor
}
save secret-key "$(openssl rand -hex 32)"
save redis-url "redis://$redis:6379/0"
save database-url "postgresql+asyncpg://guestbook:$password@/guestbook?host=/cloudsql/$DATABASE"
