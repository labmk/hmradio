#!/bin/sh
# Make an archive of the packages in $1 with a throwaway key, and let apt read it as a radio does.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -qq apt-utils gnupg >/dev/null
work=$(mktemp -d); chmod 755 "$work"
export GNUPGHOME="$work/gnupg"; mkdir -m 700 "$GNUPGHOME"
gpg --batch -q --passphrase '' --quick-gen-key 'HMRadio test' ed25519 sign never
HMRADIO_ARCHIVE_KEY=$(gpg --batch --armor --export-secret-keys) "$here/build-archive.sh" "$1" "$work/site"
(cd "$work/site" && exec python3 -m http.server 8099 --bind 127.0.0.1 >/dev/null 2>&1) & server=$!
trap 'kill $server; rm -rf "$work"' EXIT
sleep 1
mkdir -p "$work/apt/lists/partial" "$work/apt/cache/archives/partial"
printf 'Types: deb\nURIs: http://127.0.0.1:8099\nSuites: trixie\nComponents: main\nArchitectures: arm64\nSigned-By: %s\n' \
  "$work/site/repository.key" > "$work/hmradio.sources"
apt_() { "$@" -o Dir::Etc::sourcelist="$work/hmradio.sources" -o Dir::Etc::sourceparts=/dev/null \
  -o Dir::State::lists="$work/apt/lists" -o Dir::Cache="$work/apt/cache" -o APT::Architecture=arm64; }
apt_ apt-get update -q --error-on=any
for p in hmradio hmradio-spotify hmradio-airplay2; do
  apt_ apt-cache policy "$p" | grep -q "Candidate: [0-9]" || { echo "$p is not in the archive"; exit 1; }
done
(cd "$work/apt" && apt_ apt-get download -q hmradio)
# a changed list must be refused
sed -i 's/^Version: .*/Version: 99/' "$work/site/dists/trixie/main/binary-arm64/Packages"
gzip -9nkf "$work/site/dists/trixie/main/binary-arm64/Packages"
rm -rf "$work/apt/lists"; mkdir -p "$work/apt/lists/partial"
if apt_ apt-get update -q --error-on=any >/dev/null 2>&1; then echo "a changed archive was accepted"; exit 1; fi
echo "archive: ok"
