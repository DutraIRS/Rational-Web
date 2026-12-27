# The names every script uses. SERVICE and PROGRAM can be set from outside: the API of the static pages is
#   SERVICE=guestbook-api PROGRAM=api.py bash gcp/release.sh
PROJECT=${PROJECT:-$(gcloud config get-value project)}
export CLOUDSDK_CORE_PROJECT=$PROJECT
REGION=us-central1 # gcp/firebase.json names it too
SERVICE=${SERVICE:-guestbook}
PROGRAM=${PROGRAM:-app.py}
REGISTRY=$REGION-docker.pkg.dev
IMAGE=$REGISTRY/$PROJECT/guestbook/guestbook:$(git rev-parse --short HEAD)
DATABASE=$PROJECT:$REGION:guestbook
ACCOUNT=guestbook@$PROJECT.iam.gserviceaccount.com # what the app runs as

# every network that is not on the internet: the cloud's proxy is in one of them, and a visitor never is
PROXIES=10.0.0.0/8,100.64.0.0/10,169.254.0.0/16,172.16.0.0/12,192.168.0.0/16
