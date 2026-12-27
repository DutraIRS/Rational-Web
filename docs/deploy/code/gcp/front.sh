#!/usr/bin/env bash
# Once: Firebase Hosting for the files. gcp/firebase.json sends /api to the Cloud Run service guestbook-api.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

gcloud services enable firebase.googleapis.com firebasehosting.googleapis.com
npx --yes firebase-tools@16 projects:addfirebase "$PROJECT"
