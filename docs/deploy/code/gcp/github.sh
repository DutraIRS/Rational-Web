#!/usr/bin/env bash
# Once: let the workflows on the branch main of one repository deploy, without a password stored at GitHub.
# The number is the repository's id, which stays the same when it gets another name:
#   bash gcp/github.sh "$(gh api repos/you/guestbook --jq .id)"
set -euo pipefail
source "$(dirname "$0")/settings.sh"
repository=$1
deployer=guestbook-deploy@$PROJECT.iam.gserviceaccount.com

gcloud iam service-accounts create guestbook-deploy
sleep 60 # a new account takes about a minute to be known everywhere
for role in run.admin artifactregistry.writer firebasehosting.admin; do
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$deployer" --role "roles/$role" \
        --condition None
done
# it may start programs as the app, and as no other account
gcloud iam service-accounts add-iam-policy-binding "$ACCOUNT" --member "serviceAccount:$deployer" \
    --role roles/iam.serviceAccountUser

gcloud iam workload-identity-pools create github --location global
gcloud iam workload-identity-pools providers create-oidc github --location global --workload-identity-pool github \
    --issuer-uri https://token.actions.githubusercontent.com \
    --attribute-mapping google.subject=assertion.sub,attribute.repository_id=assertion.repository_id \
    --attribute-condition "assertion.repository_id == '$repository' && assertion.ref == 'refs/heads/main'"
pool=$(gcloud iam workload-identity-pools describe github --location global --format "value(name)")
gcloud iam service-accounts add-iam-policy-binding "$deployer" --role roles/iam.workloadIdentityUser \
    --member "principalSet://iam.googleapis.com/$pool/attribute.repository_id/$repository"
echo "GCP_PROJECT=$PROJECT"
echo "GCP_SERVICE_ACCOUNT=$deployer"
echo "GCP_PROVIDER=$pool/providers/github"
