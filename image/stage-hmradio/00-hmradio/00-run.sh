#!/bin/bash -e
# pi-gen stage after stage2 (Lite): the same steps as install.sh, in the image chroot.
install -m 0755 ../../install.sh "${ROOTFS_DIR}/tmp/hmradio-install.sh"
on_chroot <<'CHROOT'
sh /tmp/hmradio-install.sh
rm /tmp/hmradio-install.sh
CHROOT
