#!/bin/bash
# Linux amd64. Only an unprivileged user in a separate loopback namespace.
set -euo pipefail
umask 077
test "$#" -eq 1
test "$(id -u)" -ne 0
test "$(uname -m)" = x86_64
tool=$(cd "$(dirname "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
cp -- "$1" "$scratch/chrony.deb"
cd "$scratch"
echo "434f9fda4bf0de2d0c89c132a0b2c1ddda2fdd50c2b0338e1422d015c45d72d2  chrony.deb" | sha256sum --strict -c --quiet -
dpkg-deb --extract chrony.deb unpacked
echo "7a834e478d8a904c39a348606a5d0ac58fd1ccbca24f333a8170c786af8ca508  unpacked/usr/sbin/chronyd" | sha256sum --strict -c --quiet -
echo "271ea54c67206559437bd299d0e08c9e3d42ee6be322b1722e76311cd5d9df8d  unpacked/usr/bin/chronyc" | sha256sum --strict -c --quiet -
echo "1d1c611102d0b8c3533c28cc477f84e00c07943b2309801baa23f86ce1a67448  $tool/../clockslew20/check.py" | sha256sum --strict -c --quiet -
timeout -k 2 265 bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL \
    --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
    --ro-bind /bin /bin --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --dev /dev --proc /proc --tmpfs /tmp --chdir /tmp --clearenv \
    --setenv PATH /usr/bin:/bin --setenv LC_ALL C --setenv HOME /tmp --ro-bind "$PWD/unpacked" /test --ro-bind "$tool/../clockslew20/check.py" /base.py \
    --ro-bind "$tool/observe.py" /lab.py -- /usr/bin/python3 -IBS -u /lab.py
