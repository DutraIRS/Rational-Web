#!/usr/bin/env bash
# Once: a place for the image and the environment that Azure Container Apps runs in.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

registry=$(az acr create --resource-group "$GROUP" --name "$NAME" --sku Basic --query id --output tsv)
az role assignment create --role AcrPull --scope "$registry" --assignee-principal-type ServicePrincipal \
    --assignee-object-id "$(az identity show --resource-group "$GROUP" --name guestbook --query principalId --output tsv)"
az containerapp env create --resource-group "$GROUP" --name guestbook --location "$REGION" \
    --logs-destination log-analytics
