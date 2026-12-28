#!/bin/sh
# In a clean Debian trixie: install the package with its dependencies, start the daemon, ask /api/health.
set -eu
deb=$1
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
printf 'PARTUUID=abcd-02  /  ext4  defaults,noatime  0  1\n' > /etc/fstab
mkdir -p /boot/firmware && printf 'dtparam=audio=on\n' > /boot/firmware/config.txt
apt-get install -y -qq "$deb" curl >/dev/null
dpkg -s hmradio | grep -E '^(Status|Version)'
test -f /etc/mpd.conf.distrib && grep -q hmradio /etc/mpd.conf
test -f /etc/alsa/conf.d/50-hmradio.conf && grep -q 'HMRadio' /etc/shairport-sync.conf
visudo -cf /etc/sudoers.d/hmradio
# the radio updates from one named archive, whose key it holds
grep -E '^URIs: https://' /etc/apt/sources.list.d/hmradio.sources && grep -E '"site=[a-z0-9.-]+"' /etc/apt/apt.conf.d/51hmradio-origins
test -s /usr/share/keyrings/hmradio-archive.asc
# read-only root: protection set in fstab, data partition asked for, initramfs parts, apt still works
grep -E '^\S+\s+/\s.*\bro\b' /etc/fstab && grep -q '^LABEL=hmdata /persist' /etc/fstab
test -e /etc/hmradio/repart && test -x /usr/share/initramfs-tools/hooks/hmradio
/usr/sbin/hmradio-rootfs status
test -f /lib/systemd/system/hmradio-update.service && grep -q "Unattended-Upgrade \"0\"" /etc/apt/apt.conf.d/52hmradio-auto && echo "update unit: ok"
apt-get install -y -qq less >/dev/null && echo "apt through the dpkg window: ok"
HMRADIO_STATE=/tmp/st PYTHONPATH=/usr/lib/hmradio python3 -m hmradiod.health
cd /tmp && HMRADIO_PORT=8080 HMRADIO_STATE=/tmp/st PYTHONPATH=/usr/lib/hmradio python3 -m hmradiod >/tmp/d.log 2>&1 &
for i in $(seq 1 30); do curl -fsS http://127.0.0.1:8080/api/health 2>/dev/null && break; sleep 1; done
echo
curl -fsS http://127.0.0.1:8080/ | grep -c -i hmradio || { tail -20 /tmp/d.log; exit 1; }
python3 -c 'import fastapi, gpiod; print("fastapi", fastapi.__version__, "gpiod", gpiod.__version__)'
