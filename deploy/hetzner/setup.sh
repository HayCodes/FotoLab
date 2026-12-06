#!/usr/bin/env bash
# Run on a fresh Hetzner Ubuntu server as root:
#   bash setup.sh <API_DOMAIN> <CORS_ORIGINS>
# Installs Docker, a firewall and swap, fetches the code and starts the API.
# Re-run it to deploy the latest code from GitHub.
set -euo pipefail
API_DOMAIN=${1:?API domain, e.g. 203.0.113.7.sslip.io}
CORS_ORIGINS=${2:?allowed website(s), e.g. https://your-site.vercel.app}
REPO=${REPO:-https://github.com/HayCodes/FotoLab.git}
DIR=/opt/fotolab

if ! command -v docker >/dev/null; then
  apt-get update -q && apt-get install -yq ca-certificates curl git ufw
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -q && apt-get install -yq docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
# Only SSH and web traffic in.
ufw allow OpenSSH >/dev/null && ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ufw --force enable >/dev/null
# 2 GB swap as a cushion for the image models.
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q /swapfile /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

if [ -d "$DIR/.git" ]; then git -C "$DIR" pull -q; else git clone -q "$REPO" "$DIR"; fi
cd "$DIR/deploy/hetzner"
printf 'API_DOMAIN=%s\nCORS_ORIGINS=%s\n' "$API_DOMAIN" "$CORS_ORIGINS" > .env
docker compose up -d --build
echo "Started. Check: curl https://$API_DOMAIN/api/health"
