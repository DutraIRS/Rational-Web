# The names every script uses. NAME is part of public addresses, so it must be unused in all of Azure: small letters
# and digits only. SERVICE and PROGRAM can be set from outside: the API of the static pages is
#   SERVICE=guestbook-api PROGRAM=api.py bash azure/release.sh
NAME=${NAME:-guestbook4711}
GROUP=guestbook
REGION=westeurope
SERVICE=${SERVICE:-guestbook}
PROGRAM=${PROGRAM:-app.py}
IMAGE=$NAME.azurecr.io/guestbook:$(git rev-parse --short HEAD)
