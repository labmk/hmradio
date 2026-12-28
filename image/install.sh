#!/bin/sh
# Turn a fresh Raspberry Pi OS Lite (trixie, 64-bit) into HMRadio. Run as root on the Pi:
#   curl -fsSL https://github.com/labmk/hmradio/releases/latest/download/install.sh | sudo sh
set -eu
[ "$(dpkg --print-architecture)" = arm64 ] || { echo "needs 64-bit Raspberry Pi OS"; exit 1; }
. /etc/os-release; [ "$VERSION_CODENAME" = trixie ] || { echo "needs Raspberry Pi OS trixie"; exit 1; }
REG=https://labmk.github.io/hmradio/debian
curl -fsSL "$REG/repository.key" -o /usr/share/keyrings/hmradio-archive.asc
printf 'Types: deb\nURIs: %s\nSuites: trixie\nComponents: main\nSigned-By: /usr/share/keyrings/hmradio-archive.asc\n' "$REG" \
  > /etc/apt/sources.list.d/hmradio.sources
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q hmradio hmradio-spotify hmradio-airplay2
systemctl disable --now moode-worker 2>/dev/null || true
echo "HMRadio installed. Reboot (the first boot also makes the data partition), then open http://$(hostname).local/"
