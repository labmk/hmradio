#!/bin/sh
# Make the signed apt archive a static web server can hold: <debs dir> <out dir>.
# The signing key is the ASCII-armoured private key in HMRADIO_ARCHIVE_KEY. Its public half is the
# archive's key.asc, which every radio holds: a new key reaches a radio only through a package
# signed with the old one. Runs in Debian trixie with apt-utils and gnupg.
set -eu
debs=$1; out=$2
[ -n "${HMRADIO_ARCHIVE_KEY:-}" ] || { echo "HMRADIO_ARCHIVE_KEY is empty" >&2; exit 1; }
GNUPGHOME=$(mktemp -d); export GNUPGHOME; trap 'gpgconf --kill all; rm -rf "$GNUPGHOME"' EXIT
printf '%s\n' "$HMRADIO_ARCHIVE_KEY" | gpg --batch -q --import
mkdir -p "$out/pool"; cp "$debs"/*.deb "$out/pool/"
gpg --batch --armor --export > "$out/repository.key"
cd "$out"
d=dists/trixie/main/binary-arm64; mkdir -p "$d"
# arm64 lists the packages for every architecture too
apt-ftparchive --arch arm64 packages pool > "$d/Packages"
gzip -9nk "$d/Packages"
apt-ftparchive -o APT::FTPArchive::Release::Origin=HMRadio -o APT::FTPArchive::Release::Label=HMRadio \
  -o APT::FTPArchive::Release::Suite=trixie -o APT::FTPArchive::Release::Codename=trixie \
  -o APT::FTPArchive::Release::Architectures=arm64 -o APT::FTPArchive::Release::Components=main \
  release dists/trixie > "$GNUPGHOME/Release"
mv "$GNUPGHOME/Release" dists/trixie/Release
gpg --batch -q --armor --detach-sign -o dists/trixie/Release.gpg dists/trixie/Release
gpg --batch -q --clearsign -o dists/trixie/InRelease dists/trixie/Release
grep -c '^Package:' "$d/Packages"
