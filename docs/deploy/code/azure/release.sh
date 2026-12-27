#!/usr/bin/env bash
# Every deploy: build the image, migrate the database, then start the new version in place of the old one.
# INSTANCES=0 lets Azure stop the last instance when nobody visits: the serverless way.
set -euo pipefail
source "$(dirname "$0")/settings.sh"
instances=${INSTANCES:-1}

az acr login --name "$NAME"
docker build --platform linux/amd64 --tag "$IMAGE" .
docker push "$IMAGE"

exists() { az containerapp "$@" --resource-group "$GROUP" --output none 2>/dev/null; }
identity=$(az identity show --resource-group "$GROUP" --name guestbook --query id --output tsv)
vault() { echo "$1=keyvaultref:https://$NAME.vault.azure.net/secrets/$1,identityref:$identity"; }
place=(--resource-group "$GROUP" --environment guestbook --image "$IMAGE" --cpu 0.5 --memory 1Gi
    --registry-server "$NAME.azurecr.io" --registry-identity "$identity")

# the migration runs as a job of its own, in the same network as the app
if exists job show --name guestbook-migrate; then
    az containerapp job update --resource-group "$GROUP" --name guestbook-migrate --image "$IMAGE" --output none
else
    az containerapp job create --name guestbook-migrate "${place[@]}" --mi-user-assigned "$identity" --output none \
        --trigger-type Manual --replica-timeout 600 --replica-retry-limit 0 \
        --secrets "$(vault database-url)" --env-vars DATABASE_URL=secretref:database-url \
        --command rational --args db upgrade app.py
fi
run=$(az containerapp job start --resource-group "$GROUP" --name guestbook-migrate --query name --output tsv)
status=
until [[ $status =~ ^(Succeeded|Failed|Stopped|Degraded)$ ]]; do
    sleep 5
    status=$(az containerapp job execution show --resource-group "$GROUP" --name guestbook-migrate \
        --job-execution-name "$run" --query properties.status --output tsv)
done
[ "$status" = Succeeded ] || { echo "the migration ended with: $status"; exit 1; }

if exists show --name "$SERVICE"; then
    az containerapp update --resource-group "$GROUP" --name "$SERVICE" --image "$IMAGE" --output none
else
    # 100.100.0.0/16 is where Azure's own proxy sits: the app believes its X-Forwarded-* headers
    az containerapp create --name "$SERVICE" "${place[@]}" --user-assigned "$identity" --output none \
        --ingress external --target-port 8000 --min-replicas "$instances" --max-replicas 1 \
        --secrets "$(vault secret-key)" "$(vault database-url)" "$(vault redis-url)" \
        --env-vars RATIONAL_SECRET_KEY=secretref:secret-key DATABASE_URL=secretref:database-url \
            REDIS_URL=secretref:redis-url FORWARDED_ALLOW_IPS=100.100.0.0/16 \
        --command python --args "$PROGRAM"
    az containerapp ingress sticky-sessions set --resource-group "$GROUP" --name "$SERVICE" --affinity sticky
fi
az containerapp show --resource-group "$GROUP" --name "$SERVICE" \
    --query properties.configuration.ingress.fqdn --output tsv
