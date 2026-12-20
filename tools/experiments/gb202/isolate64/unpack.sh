#!/bin/bash
# Fresh, private staging area only. Never install packages on the host.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ $(id -u) != 0 && ! -L units ]]
for d in local libstree kernel chronypkg units/payload18; do
    [[ ! -e $d && ! -L $d ]]
done
sha256sum --strict --quiet -c emulator.sha256 libs.sha256
# Check package files before any extraction. The full manifest is rechecked below.
grep -E '  (snap/)?packages/.+\.deb$' units/inputs.sha256 | sha256sum --strict --quiet -c -
mkdir -m 700 local libstree kernel chronypkg units/payload18
while read -r hash file; do
    dpkg-deb -x "$file" local
done < emulator.sha256
while read -r hash file; do
    dpkg-deb -x "$file" libstree
done < libs.sha256
while read -r hash file; do
    case "$file" in
      snap/packages/*8.18_amd64.deb|packages/dbus-*.deb|packages/libdbus-1-3_*.deb|packages/chrony_*.deb)
        dpkg-deb -x "$file" units/payload18 ;;
      packages/linux-image-*.deb)
        dpkg-deb -x "$file" kernel ;;
    esac
done < units/inputs.sha256
dpkg-deb -x packages/chrony_4.5-1ubuntu4.2_amd64.deb chronypkg
sha256sum --strict --quiet -c units/inputs.sha256
