#!/usr/bin/env bash
# Every deploy of the static pages: write the files and send them.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

python front.py --export site/
cp gcp/firebase.json . # Firebase looks for the files next to it
npx --yes firebase-tools@16 deploy --only hosting --project "$PROJECT" --non-interactive
