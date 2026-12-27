#!/usr/bin/env bash
# Once: a Static Web App for the files, which sends /api to the container app guestbook-api.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

az staticwebapp create --resource-group "$GROUP" --name "$NAME" --location "$REGION" --sku Standard
az staticwebapp backends link --resource-group "$GROUP" --name "$NAME" --backend-region "$REGION" \
    --backend-resource-id "$(az containerapp show --resource-group "$GROUP" --name guestbook-api --query id --output tsv)"
az staticwebapp show --resource-group "$GROUP" --name "$NAME" --query defaultHostname --output tsv
