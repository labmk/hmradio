#!/bin/sh
# Build hmradio_<v>_all.deb and hmradio-spotify_<v>_arm64.deb into $1 (default dist/).
# hmradio-airplay2_<v>_arm64.deb is compiled by build-airplay2.sh.
# HMRADIO_ARCHIVE names the directory with the package archive the radio updates from (url, key.asc),
# default archive. Runs in Debian trixie with dpkg-dev, curl and ca-certificates.
set -eu
here=$(cd "$(dirname "$0")" && pwd); top=$(dirname "$here")
out=${1:-$top/dist}; mkdir -p "$out"; out=$(cd "$out" && pwd)
v=$(cat "$top/VERSION")
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT

# hmradio (all)
r=$work/hmradio; mkdir -p "$r/DEBIAN" "$r/usr/lib/hmradio"
cp -a "$here/root/." "$r/"
rm -f "$r/lib/systemd/system/hmradio-spotify.service"
(cd "$top" && find hmradiod -name '__pycache__' -prune -o -type f -print | grep -v '/tests/' | cpio -pdm --quiet "$r/usr/lib/hmradio")
cp "$top/VERSION" "$r/usr/lib/hmradio/hmradiod/VERSION"
chmod 0440 "$r/etc/sudoers.d/hmradio"
archive=$here/${HMRADIO_ARCHIVE:-archive}; url=$(cat "$archive/url"); site=${url#https://}
sed -i "s#@ARCHIVE@#$url#" "$r/etc/apt/sources.list.d/hmradio.sources"
sed -i "s#@SITE@#${site%%/*}#" "$r/etc/apt/apt.conf.d/51hmradio-origins"
install -D -m 0644 "$archive/key.asc" "$r/usr/share/keyrings/hmradio-archive.asc"
sed "s/@VERSION@/$v/" "$here/debian/control.in" > "$r/DEBIAN/control"
cp "$here/debian/preinst" "$here/debian/postinst" "$here/debian/postrm" "$here/debian/triggers" "$r/DEBIAN/"
dpkg-deb --root-owner-group -Zxz --build "$r" "$out/hmradio_${v}_all.deb" >/dev/null

# hmradio-spotify (arm64): go-librespot, pinned and checked
read -r tag sum < "$here/go-librespot.pin"
s=$work/spotify; mkdir -p "$s/DEBIAN" "$s/usr/lib/hmradio" "$s/lib/systemd/system"
curl -fsSL "https://github.com/devgianlu/go-librespot/releases/download/$tag/go-librespot_linux_arm64.tar.gz" -o "$work/gl.tgz"
echo "${sum#sha256:}  $work/gl.tgz" | sha256sum -c - >/dev/null
tar -xzf "$work/gl.tgz" -C "$work" go-librespot
install -m 0755 "$work/go-librespot" "$s/usr/lib/hmradio/go-librespot"
cp "$here/root/lib/systemd/system/hmradio-spotify.service" "$s/lib/systemd/system/"
sed -e "s/@VERSION@/$v/g" -e "s/@GOLIB@/$tag/" "$here/debian/control-spotify.in" > "$s/DEBIAN/control"
cp "$here/debian/postinst-spotify" "$s/DEBIAN/postinst"
mkdir -p "$s/usr/share/doc/hmradio-spotify"
cat > "$s/usr/share/doc/hmradio-spotify/copyright" <<EOF
go-librespot $tag, unchanged: GPL-3.0, /usr/share/common-licenses/GPL-3
Source: https://github.com/devgianlu/go-librespot/tree/$tag
EOF
dpkg-deb --root-owner-group -Zxz --build "$s" "$out/hmradio-spotify_${v}_arm64.deb" >/dev/null
ls -l "$out"
