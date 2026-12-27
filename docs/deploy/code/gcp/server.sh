#!/usr/bin/env bash
# Once: a place for the image.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

gcloud artifacts repositories create guestbook --repository-format docker --location "$REGION"
