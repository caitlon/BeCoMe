#!/usr/bin/env bash
set -euo pipefail

# Gives the runner's Docker daemon a second source for the images of Docker Hub.
#
# The daemon then asks Google's public mirror of Docker Hub first and Docker Hub itself when
# the mirror fails or does not have the image. This covers every later `docker pull`,
# `docker run` and `docker build` of the job, base images included. Image names and digests
# stay as they are written. A digest is checked whichever source answered; a tag that has just
# moved can arrive from the mirror a little later than from Docker Hub. Images of other
# registries are not affected.
#
# GitHub starts `services:` and `container:` images before the first step, so they never see
# this setting. A job that needs a Docker Hub image starts it from a step after this one.
#
# The setting is applied by a reload, not a restart, so running containers survive it.
#
# Usage:
#   scripts/ci/docker-mirror.sh

MIRROR="https://mirror.gcr.io"
CONFIG="${DOCKER_DAEMON_CONFIG:-/etc/docker/daemon.json}"

current="{}"
if [ -s "$CONFIG" ]; then current="$(sudo cat "$CONFIG")"; fi
updated="$(jq --arg mirror "$MIRROR" \
  '."registry-mirrors" = [$mirror] + (."registry-mirrors" // [] | map(select(. != $mirror)))' \
  <<< "$current")"
sudo mkdir -p "$(dirname "$CONFIG")"
sudo tee "$CONFIG" <<< "$updated" > /dev/null
sudo systemctl reload docker

# The reload returns before the daemon has read the file.
for _ in $(seq 1 10); do
  if docker info --format '{{json .RegistryConfig.Mirrors}}' | grep -qF "$MIRROR"; then
    echo "Docker reads Docker Hub images from $MIRROR first"
    exit 0
  fi
  sleep 1
done
echo "ERROR: the Docker daemon did not take the registry mirror." >&2
exit 1
