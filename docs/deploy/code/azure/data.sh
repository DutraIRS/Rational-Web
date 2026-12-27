#!/usr/bin/env bash
# Once: PostgreSQL, Redis, a vault with the app's three secrets, and the identity that may read them.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

for provider in App Cache ContainerRegistry DBforPostgreSQL KeyVault ManagedIdentity OperationalInsights; do
    az provider register --namespace "Microsoft.$provider" --wait
done
az group create --name "$GROUP" --location "$REGION"

password=$(openssl rand -hex 24)
az postgres flexible-server create --resource-group "$GROUP" --name "$NAME" --location "$REGION" --yes \
    --version 17 --tier Burstable --sku-name Standard_B1ms --storage-size 32 \
    --admin-user guestbook --admin-password "$password" --output none \
    --public-access 0.0.0.0 # this address stands for "any service inside Azure"
az postgres flexible-server db create --resource-group "$GROUP" --server-name "$NAME" --name guestbook

az extension add --name redisenterprise --upgrade --yes
az redisenterprise create --resource-group "$GROUP" --name "$NAME" --location "$REGION" --sku Balanced_B0 \
    --clustering-policy EnterpriseCluster --access-keys-auth Enabled \
    --public-network-access Enabled --high-availability Disabled
redis_key=$(az redisenterprise database list-keys --resource-group "$GROUP" --cluster-name "$NAME" \
    --query primaryKey --output tsv)

az identity create --resource-group "$GROUP" --name guestbook
vault=$(az keyvault create --resource-group "$GROUP" --name "$NAME" --location "$REGION" \
    --enable-rbac-authorization true --query id --output tsv)
az role assignment create --role "Key Vault Secrets User" --scope "$vault" --assignee-principal-type ServicePrincipal \
    --assignee-object-id "$(az identity show --resource-group "$GROUP" --name guestbook --query principalId --output tsv)"
az role assignment create --role "Key Vault Secrets Officer" --scope "$vault" --assignee-principal-type User \
    --assignee-object-id "$(az ad signed-in-user show --query id --output tsv)"
for _ in {1..60}; do # a new role can take ten minutes to be known everywhere
    az keyvault secret list --vault-name "$NAME" --output none 2>/dev/null && break
    sleep 10
done

save() { az keyvault secret set --vault-name "$NAME" --name "$1" --value "$2" --output none; }
save secret-key "$(openssl rand -hex 32)"
save redis-url "rediss://:${redis_key//\//%2F}@$NAME.$REGION.redis.azure.net:10000/0"
save database-url \
    "postgresql+asyncpg://guestbook:$password@$NAME.postgres.database.azure.com:5432/guestbook?ssl=require"
