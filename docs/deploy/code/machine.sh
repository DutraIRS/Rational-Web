#!/bin/sh
# Runs once on a new Ubuntu machine, as root: Docker, and the right to use it for the user who signs in.
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install --yes docker.io
id ubuntu || useradd --create-home --shell /bin/bash ubuntu
usermod --append --groups docker ubuntu
