#!/usr/bin/env bash
# Every deploy of the static pages: write the files and send them.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

python front.py --export site/
cp azure/staticwebapp.config.json site/
SWA_CLI_DEPLOYMENT_TOKEN=$(az staticwebapp secrets list --resource-group "$GROUP" --name "$NAME" \
    --query properties.apiKey --output tsv)
export SWA_CLI_DEPLOYMENT_TOKEN
npx --yes @azure/static-web-apps-cli@2 deploy ./site --env production
