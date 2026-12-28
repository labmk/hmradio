#!/bin/sh
# hmradio-airplay2 (arm64): Shairport Sync built for AirPlay 2, and NQPTP, its timing companion.
# Debian ships Shairport Sync for classic AirPlay only. Cross-compiled from the pinned sources in a
# Debian trixie with the arm64 architecture added; the libraries it links come from trixie, and
# dpkg-shlibdeps names them, so the package asks for exactly what the Pi must have.
#   packaging/build-airplay2.sh OUTDIR       (needs root: installs the build tools first)
set -eu
here=$(cd "$(dirname "$0")" && pwd); top=$(dirname "$here")
out=$(mkdir -p "$1" && cd "$1" && pwd)
v=$(cat "$top/VERSION")
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
export DEBIAN_FRONTEND=noninteractive

dpkg --add-architecture arm64
apt-get update -qq
apt-get install -y -qq --no-install-recommends crossbuild-essential-arm64 autoconf automake libtool pkg-config \
  xxd libplist-utils dpkg-dev curl ca-certificates \
  libpopt-dev:arm64 libconfig-dev:arm64 libasound2-dev:arm64 libavahi-client-dev:arm64 libssl-dev:arm64 \
  libsoxr-dev:arm64 libplist-dev:arm64 libsodium-dev:arm64 uuid-dev:arm64 libgcrypt20-dev:arm64 \
  libavutil-dev:arm64 libavcodec-dev:arm64 libavformat-dev:arm64 libswresample-dev:arm64 >/dev/null

fetch() {  # name -> unpacked source directory
  set -- $(grep "^$1 " "$here/airplay2.pin")
  repo=mikebrady/$1; tag=$2; sum=${3#sha256:}
  curl -fsSL "https://github.com/$repo/archive/refs/tags/$tag.tar.gz" -o "$work/$1.tgz"
  echo "$sum  $work/$1.tgz" | sha256sum -c - >/dev/null
  mkdir -p "$work/$1" && tar -xzf "$work/$1.tgz" -C "$work/$1" --strip-components=1
  echo "$tag"
}
host=aarch64-linux-gnu
export PKG_CONFIG_LIBDIR=/usr/lib/$host/pkgconfig:/usr/share/pkgconfig

nq=$(fetch nqptp)
(cd "$work/nqptp" && autoreconf -fi >/dev/null 2>&1 && ./configure -q --host=$host >/dev/null && make -s >/dev/null)
ss=$(fetch shairport-sync)
(cd "$work/shairport-sync" && autoreconf -fi >/dev/null 2>&1 \
  && ./configure -q --host=$host --sysconfdir=/etc --with-alsa --with-soxr --with-avahi --with-ssl=openssl \
       --with-airplay-2 --with-metadata >/dev/null \
  && make -s >/dev/null)

p=$work/pkg; mkdir -p "$p/DEBIAN" "$p/usr/lib/hmradio/airplay2" "$p/lib/systemd/system/shairport-sync.service.d"
install -m 0755 "$work/nqptp/nqptp" "$p/usr/lib/hmradio/airplay2/nqptp"
install -m 0755 "$work/shairport-sync/shairport-sync" "$p/usr/lib/hmradio/airplay2/shairport-sync"
$host-strip "$p/usr/lib/hmradio/airplay2/nqptp" "$p/usr/lib/hmradio/airplay2/shairport-sync"
cp "$here/airplay2/hmradio-nqptp.service" "$p/lib/systemd/system/"
cp "$here/airplay2/hmradio-airplay2.conf" "$p/lib/systemd/system/shairport-sync.service.d/"
cp "$here/debian/postinst-airplay2" "$p/DEBIAN/postinst"; cp "$here/debian/postrm-airplay2" "$p/DEBIAN/postrm"
chmod 0755 "$p/DEBIAN/postinst" "$p/DEBIAN/postrm"

mkdir -p "$p/usr/share/doc/hmradio-airplay2"
cat > "$p/usr/share/doc/hmradio-airplay2/copyright" <<EOF
NQPTP $nq, unchanged: GPL-2.0, /usr/share/common-licenses/GPL-2
Source: https://github.com/mikebrady/nqptp/tree/$nq
Shairport Sync $ss, unchanged: the licences in its LICENSES file
Source: https://github.com/mikebrady/shairport-sync/tree/$ss
EOF

# The libraries, as dpkg-shlibdeps sees them for arm64.
mkdir -p "$work/shl/debian"; printf 'Source: x\n\nPackage: x\nArchitecture: arm64\n' > "$work/shl/debian/control"
libs=$(cd "$work/shl" && DEB_HOST_ARCH=arm64 DEB_HOST_MULTIARCH=$host dpkg-shlibdeps -O \
  "$p/usr/lib/hmradio/airplay2/nqptp" "$p/usr/lib/hmradio/airplay2/shairport-sync" 2>/dev/null | sed -n 's/^shlibs:Depends=//p')
test -n "$libs"
sed -e "s/@VERSION@/$v/g" -e "s/@SS@/$ss/" -e "s/@NQ@/$nq/" -e "s/@LIBS@/$libs/" "$here/debian/control-airplay2.in" > "$p/DEBIAN/control"
dpkg-deb --root-owner-group -Zxz --build "$p" "$out/hmradio-airplay2_${v}_arm64.deb" >/dev/null
ls -l "$out/hmradio-airplay2_${v}_arm64.deb"
