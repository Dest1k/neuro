#!/bin/bash
# Called by the TCG image builder as the unprivileged user, before cpio.
set -euo pipefail
umask 077
root=$1
[[ $(id -u) != 0 && $root =~ ^$PWD/images/units[0-9]+$ && ! -L "$root" && -f "$root/etc/sol-isolate2" ]]
sha256sum --quiet --strict -c resume12/return7/inputs.sha256
deb=packages/linux-modules-6.8.0-155-generic_6.8.0-155.155_amd64.deb
echo "724188657b98fa17f6d7119d19bacdc51128865e01434a7578255f8a92d0fee8  $deb" | sha256sum --strict -c -
tmp=$(mktemp -d "$TMPDIR/mod.XXXXXXXX")
dpkg-deb -x "$deb" "$tmp"
for mod in libcrc32c nfnetlink nf_tables;do
  mapfile -t entries < <(find "$tmp" -type f -name "$mod.ko.zst")
  [[ ${#entries[@]} == 1 ]]
  zstd -qd "${entries[0]}" -o "$root/$mod.ko"
done
install -m755 /usr/sbin/nft "$root/usr/bin/nft"
lib=usr/lib/x86_64-linux-gnu
for f in libnftables.so.1 libmnl.so.0 libnftnl.so.11 libxtables.so.12 libjansson.so.4;do
  install -m755 "/$lib/$f" "$root/$lib/$f"
done
for f in libtinfo.so.6 libedit.so.2 libbsd.so.0 libmd.so.0;do
  if [[ ! -e "$root/$lib/$f" ]];then install -m755 "libstree/$lib/$f" "$root/$lib/$f";fi
done
install -m600 resume12/return7/gate.sh "$root/gate"
