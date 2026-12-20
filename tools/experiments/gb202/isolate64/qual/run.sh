#!/bin/bash
set -euo pipefail
set -C
umask 077
cd "$(dirname "$0")"/..
base=$PWD
tag=$1
[[ $(id -u) != 0 && "$tag" =~ ^units[0-9]+$ && ! -e logs/$tag.log && ! -e images/$tag && ! -L images/$tag && ! -e images/$tag.cpio ]]
case "$2" in loss|late|ack|uncertain|release) ;; *) exit 2;; esac
kernel=$base/kernel/boot/vmlinuz-6.8.0-155-generic
echo "83c9ad01c3198d234cdf451e416bb10f969c369b04855be1b5bcf9133b0c13cd  $kernel" | sha256sum --strict -c -
root=$base/images/$tag
mkdir -p "$root"/{bin,sbin,usr/sbin,usr/bin,etc,proc,sys,run,dev,tmp,root,var,home}
install -m 755 /usr/bin/busybox "$root/bin/busybox"
ln -s busybox "$root/bin/sh"
echo TCG_ONLY > "$root/etc/sol-isolate2"
./unitsroot.sh "$root"
./qual/consumer/add-consumer.sh "$root" "$base/units/payload18"
install -m755 src/init "$root/init"
for f in controller supervisor writer;do install -m755 qual/$f "$root/$f";done
install -m600 qual/guest-check "$root/guest-check"
install -m644 qual/isolate2-test.service "$root/etc/systemd/system/"
install -m644 qual/{qcontroller,qclock}.service "$root/usr/lib/systemd/system/"
echo 'CapabilityBoundingSet=~CAP_SYS_TIME' >> "$root/etc/systemd/system/dbus.service"
install -m755 "$root/usr/sbin/chronyd" "$root/qchronyd"
mkdir -p -m755 "$root/var/lib/chrony"
chmod 755 "$root/var/lib"
install -m644 src/config "$root/etc/chrony-test.conf"
for f in libnettle.so.8 libgnutls.so.30 libseccomp.so.2 libcap.so.2 libp11-kit.so.0 libidn2.so.0 libunistring.so.5 libtasn1.so.6 libhogweed.so.6 libgmp.so.10 libffi.so.8 libm.so.6;do
 t="$root/usr/lib/x86_64-linux-gnu/$f"
 if [[ ! -e "$t" ]];then install -m755 "libstree/usr/lib/x86_64-linux-gnu/$f" "$t";fi
done
( cd "$root";find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum ) > logs/$tag.files
( cd "$root";find . -print0 | LC_ALL=C sort -z |cpio --null --reproducible --quiet -o -H newc --owner 0:0 ) > images/$tag.cpio
sha256sum images/$tag.cpio > logs/$tag.inputs
extra="qual3=lab case=$2 systemd.unit=isolated.target systemd.show_status=false systemd.log_target=console systemd.default_timeout_start_sec=15s"
timeout -k 3 120 env -i HOME="$base/tmp" TMPDIR="$base/tmp" PATH=/usr/bin:/bin LC_ALL=C LD_LIBRARY_PATH="$base/local/usr/lib/x86_64-linux-gnu" QEMU_MODULE_DIR="$base/local/usr/lib/x86_64-linux-gnu/qemu" \
 "$base/local/usr/bin/qemu-system-x86_64" -L "$base/local/usr/share/qemu" -bios "$base/local/usr/share/seabios/bios-256k.bin" \
 -machine pc,accel=tcg -cpu max -smp 1 -m 640M -nodefaults -no-user-config -no-reboot -nic none -monitor none -display none -serial stdio \
 -kernel "$kernel" -initrd "$base/images/$tag.cpio" -append "console=ttyS0,115200 rdinit=/init quiet panic=1 oops=panic sol_isolate2=tcg-only scenario=units $extra" </dev/null > "logs/$tag.log" 2>&1 || { tail -18 "logs/$tag.log"; exit 1; }
tail -20 "logs/$tag.log"
grep -q -a 'QUAL3_END rc=0' "logs/$tag.log"
