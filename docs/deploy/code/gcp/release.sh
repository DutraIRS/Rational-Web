#!/usr/bin/env bash
# Every deploy: build the image, migrate the database, then start the new version in place of the old one.
# INSTANCES=0 lets Google stop the last instance when nobody visits: the serverless way.
set -euo pipefail
source "$(dirname "$0")/settings.sh"
instances=${INSTANCES:-1}
if [ "$instances" = 0 ]; then processor=--cpu-throttling; else processor=--no-cpu-throttling; fi

gcloud auth configure-docker "$REGISTRY" --quiet
docker build --platform linux/amd64 --tag "$IMAGE" .
docker push "$IMAGE"

# the 1 is the version of the secret: after a change, name the new one
gcloud run jobs deploy guestbook-migrate --image "$IMAGE" --region "$REGION" --service-account "$ACCOUNT" \
    --set-cloudsql-instances "$DATABASE" --set-secrets DATABASE_URL=guestbook-database-url:1 \
    --command rational --args db,upgrade,app.py --max-retries 0 --execute-now --wait

# 169.254.0.0/16 is where Google's own proxy sits: the app believes its X-Forwarded-* headers
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --service-account "$ACCOUNT" \
    --allow-unauthenticated --command python --args "$PROGRAM" --cpu 1 --memory 1Gi "$processor" \
    --min "$instances" --max 1 --session-affinity --timeout 3600 \
    --startup-probe httpGet.path=/_rational/ready,periodSeconds=5,failureThreshold=24 \
    --liveness-probe httpGet.path=/_rational/live \
    --add-cloudsql-instances "$DATABASE" --network default --subnet default --vpc-egress private-ranges-only \
    --set-env-vars FORWARDED_ALLOW_IPS=169.254.0.0/16 \
    --set-secrets RATIONAL_SECRET_KEY=guestbook-secret-key:1 \
    --set-secrets DATABASE_URL=guestbook-database-url:1 --set-secrets REDIS_URL=guestbook-redis-url:1
