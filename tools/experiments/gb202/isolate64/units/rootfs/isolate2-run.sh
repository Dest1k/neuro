#!/bin/busybox sh
[ -f /etc/sol-isolate2 ] && [ -f /isolate2-pins.sha256 ] &&
    /bin/busybox grep -qw sol_isolate2=tcg-only /proc/cmdline &&
    [ "$(/bin/busybox cat /sys/class/dmi/id/sys_vendor)" = QEMU ] || exit 99
export PATH=/bin:/sbin:/usr/sbin:/usr/bin
/bin/busybox sh /isolate2-check.sh
rc=$?
echo "ISOLATE2_END rc=$rc"
/bin/busybox poweroff -f
