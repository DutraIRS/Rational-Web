#!/usr/bin/env bash
# Once: let the workflows of one branch of one repository deploy, without a password stored at GitHub.
#   bash azure/github.sh repo:you/guestbook:ref:refs/heads/main
set -euo pipefail
source "$(dirname "$0")/settings.sh"

az identity create --resource-group "$GROUP" --name guestbook-deploy
az identity federated-credential create --resource-group "$GROUP" --identity-name guestbook-deploy --name github \
    --issuer https://token.actions.githubusercontent.com --audiences api://AzureADTokenExchange --subject "$1"
who=$(az identity show --resource-group "$GROUP" --name guestbook-deploy --query principalId --output tsv)
group=$(az group show --name "$GROUP" --query id --output tsv)
for role in Contributor AcrPush; do
    az role assignment create --role "$role" --scope "$group" --assignee-principal-type ServicePrincipal \
        --assignee-object-id "$who"
done
echo "AZURE_CLIENT_ID=$(az identity show --resource-group "$GROUP" --name guestbook-deploy --query clientId --output tsv)"
echo "AZURE_TENANT_ID=$(az account show --query tenantId --output tsv)"
echo "AZURE_SUBSCRIPTION_ID=$(az account show --query id --output tsv)"
