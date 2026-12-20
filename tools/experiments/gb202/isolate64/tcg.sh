#!/bin/bash
set -euo pipefail
umask 077
set -C
cd "$(dirname "$0")"
base=$PWD
tag=$1
[[ "$tag" =~ ^[a-z0-9-]+$ && ! -e logs/$tag.log && ! -e images/$tag.cpio && $(id -u) != 0 ]]
[[ ! -e images/$tag && ! -L images/$tag ]]
sha256sum --strict --quiet -c units/inputs.sha256
kernel=$base/kernel/boot/vmlinuz-6.8.0-155-generic
echo "83c9ad01c3198d234cdf451e416bb10f969c369b04855be1b5bcf9133b0c13cd  $kernel" | sha256sum --strict -c -
root=$base/images/$tag
mkdir -p "$root"/{bin,sbin,usr/sbin,usr/bin,etc,proc,sys,run,dev,tmp,root,var,home}
install -m 755 /usr/bin/busybox "$root/bin/busybox"
ln -s busybox "$root/bin/sh"
echo TCG_ONLY > "$root/etc/sol-isolate2"
extra=''
case "$2" in
 tcp) install -m755 tcp_residue "$root/tcp";;
 selftest|selftest-minus|real|normal) install -m755 checked/control "$root/probe"; if [[ $2 = real || $2 = normal ]];then ./chronyroot.sh "$root";fi ;;
 units) extra='isolate2.units=1 systemd.unit=isolated.target systemd.show_status=false systemd.log_target=console systemd.default_timeout_start_sec=15s'; ./unitsroot.sh "$root" ;;
 *) exit 2;;
esac
install -m755 src/init "$root/init"
( cd "$root";find . -print0 | LC_ALL=C sort -z |cpio --null --reproducible --quiet -o -H newc --owner 0:0 ) > images/$tag.cpio
sha256sum images/$tag.cpio > logs/$tag.inputs
timeout -k 3 120 env -i HOME="$base/tmp" TMPDIR="$base/tmp" PATH=/usr/bin:/bin LC_ALL=C LD_LIBRARY_PATH="$base/local/usr/lib/x86_64-linux-gnu" QEMU_MODULE_DIR="$base/local/usr/lib/x86_64-linux-gnu/qemu" \
 "$base/local/usr/bin/qemu-system-x86_64" -L "$base/local/usr/share/qemu" -bios "$base/local/usr/share/seabios/bios-256k.bin" \
 -machine pc,accel=tcg -cpu max -smp 1 -m 640M -nodefaults -no-user-config -no-reboot -nic none -monitor none -display none -serial stdio \
 -kernel "$kernel" -initrd "$base/images/$tag.cpio" -append "console=ttyS0,115200 rdinit=/init quiet panic=1 oops=panic sol_isolate2=tcg-only scenario=$2 $extra" </dev/null > "logs/$tag.log" 2>&1 || { tail -18 "logs/$tag.log"; exit 1; }
tail -20 "logs/$tag.log"
grep -q -a 'ISOLATE2_END rc=0' "logs/$tag.log"
