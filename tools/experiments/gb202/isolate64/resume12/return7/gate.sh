#!/bin/busybox sh
# Disposable QEMU guest with loopback only. No shell inputs from the network.
set -eu
export PATH=/bin:/usr/bin LC_ALL=C
bb=/bin/busybox
[ "$($bb cat /etc/sol-isolate2)" = TCG_ONLY ] && $bb grep -qw 'qual3=lab' /proc/cmdline || exit 99
[ "$($bb cat /sys/class/dmi/id/sys_vendor)" = QEMU ] && [ "$($bb ls /sys/class/net)" = lo ] || exit 99
owner(){
  t=$(nft -a list table ip r7)
  echo "$t" | $bb grep -q 'chain owner7 ' || exit 81
  h=$(echo "$t" | $bb awk '/^table ip r7 .*# handle [0-9]+$/ {print $NF}')
  case "$h" in ''|*[!0-9]*) exit 82;; esac
  [ "$h" -gt 0 ] || exit 83
}
enable(){
  # A late batch cannot recreate the prerequisite table or consumed witness.
  nft -f - <<'EOF'
delete chain ip r7 once7
add chain ip r7 limit7 { type filter hook input priority -5; policy accept; }
add rule ip r7 limit7 ip daddr 127.0.0.1 tcp dport @ports7 tcp flags & (syn | ack) == syn counter drop
EOF
}
case "$1" in
 prepare)
  for m in libcrc32c nfnetlink nf_tables;do "$bb" insmod "/$m.ko";done
  "$bb" ifconfig lo 127.0.0.1 up
  nft --version
  nft -f - <<'EOF'
create table ip r7
add set ip r7 ports7 { type inet_service; flags timeout; }
add element ip r7 ports7 { 18107 timeout 125000ms }
add chain ip r7 owner7
add chain ip r7 once7
EOF
  owner
  echo "$h" > /run/r7.handle
  echo "ACCESS inert=1 ttl_s=125 handle=$h" ;;
 apply)
  owner
  [ "$h" = "$($bb cat /run/r7.handle)" ] && [ ! -e /run/r7.revoked ] || exit 84
  enable ;;
 open)
  $bb mkdir /run/r7.revoked
  owner
  [ "$h" = "$($bb cat /run/r7.handle)" ] || exit 85
  nft delete table ip handle "$h"
  rows=$(nft list tables)
  [ -z "$rows" ] || exit 86
  echo "ACCESS revoked=1 removed=1" ;;
 late)
  [ -d /run/r7.revoked ] || exit 87
  if err=$(enable 2>&1);then exit 88;fi
  echo "$err" | $bb grep -q 'No such file or directory' || { echo "$err"; exit 89; }
  rows=$(nft list tables)
  [ -z "$rows" ] || exit 90
  echo "ACCESS delayed_activation=refused absent=1" ;;
 hits)
  nft list chain ip r7 limit7 | $bb grep -E 'counter packets [1-9][0-9]* bytes [1-9]' ;;
 *) exit 98 ;;
esac
