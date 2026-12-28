#!/bin/sh
# Build an initramfs with the HMRadio hook in Debian trixie and list what it carries.
# podman run --rm -v $PWD/packaging/root:/r:ro -v $PWD/packaging:/w:ro debian:trixie-slim sh /w/initramfs-test.sh
set -e
apt-get update -qq; apt-get install -y -qq initramfs-tools linux-image-amd64 fdisk e2fsprogs busybox >/dev/null 2>&1
mkdir -p /usr/lib/hmradio; cp /r/usr/lib/hmradio/hmradio-repart /usr/lib/hmradio/
cp /r/usr/share/initramfs-tools/hooks/hmradio /usr/share/initramfs-tools/hooks/
cp /r/usr/share/initramfs-tools/scripts/local-premount/hmradio /usr/share/initramfs-tools/scripts/local-premount/
k=$(ls /lib/modules | head -1)
mkinitramfs -o /tmp/i.img $k 2>&1 | tail -3; echo mkinitramfs_rc=$?
lsinitramfs /tmp/i.img | grep -E "hmradio|sbin/(e2fsck|resize2fs|mke2fs|mkfs.ext4|sfdisk|blkid|blockdev)$|bin/busybox$|etc/mke2fs.conf"
mkdir /x; cd /x; unmkinitramfs /tmp/i.img . ; ls -la main/sbin main/bin 2>/dev/null | head -2 || ls -la sbin bin | head -2
