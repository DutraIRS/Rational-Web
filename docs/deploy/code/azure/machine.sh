#!/usr/bin/env bash
# Once: an Ubuntu machine with Docker, a fixed address, and the ports 22, 80 and 443 open.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

az group create --name "$GROUP" --location "$REGION"
az vm create --resource-group "$GROUP" --name guestbook --image Ubuntu2404 --size Standard_B2s \
    --admin-username ubuntu --ssh-key-values "$HOME/.ssh/id_ed25519.pub" --custom-data machine.sh \
    --public-ip-sku Standard --public-ip-address-allocation static
az vm open-port --resource-group "$GROUP" --name guestbook --port 80,443
address=$(az vm show --show-details --resource-group "$GROUP" --name guestbook --query publicIps --output tsv)
echo "point your domain at $address"
