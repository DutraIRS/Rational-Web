#!/usr/bin/env bash
# Once: an Ubuntu machine with Docker, a fixed address, and the ports 80 and 443 open (22 is open already).
set -euo pipefail
source "$(dirname "$0")/settings.sh"

gcloud services enable compute.googleapis.com
gcloud compute addresses create guestbook --region "$REGION"
address=$(gcloud compute addresses describe guestbook --region "$REGION" --format "value(address)")
gcloud compute firewall-rules create guestbook-web --allow tcp:80,tcp:443 --target-tags guestbook
gcloud compute instances create guestbook --zone "$REGION-a" --machine-type e2-small --boot-disk-size 20GB \
    --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud --address "$address" --tags guestbook \
    --metadata "ssh-keys=ubuntu:$(cat "$HOME/.ssh/id_ed25519.pub")" --metadata-from-file startup-script=machine.sh
echo "point your domain at $address"
