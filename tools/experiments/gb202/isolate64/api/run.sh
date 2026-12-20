#!/bin/bash
set -euo pipefail
set -C
umask 077
cd "$(dirname "$0")"/..
base=$PWD
tag=$1
[[ $(id -u) != 0 && "$tag" =~ ^units[0-9]+$ && ! -e logs/$tag.log && ! -e images/$tag && ! -L images/$tag && ! -e images/$tag.cpio ]]
[[ $# == 2 && $2 == /* && -d $2 ]]
kernel=$base/kernel/boot/vmlinuz-6.8.0-155-generic
echo "83c9ad01c3198d234cdf451e416bb10f969c369b04855be1b5bcf9133b0c13cd  $kernel" | sha256sum --strict -c -
root=$base/images/$tag
mkdir -p "$root"/{bin,sbin,usr/sbin,usr/bin,etc,proc,sys,run,dev,tmp,root,var,home}
install -m 755 /usr/bin/busybox "$root/bin/busybox"
ln -s busybox "$root/bin/sh"
echo TCG_ONLY > "$root/etc/sol-isolate2"
./unitsroot.sh "$root"
./api/add-python.sh "$root"
install -m755 src/init "$root/init"
install -m644 api/isolate2-test.service "$root/etc/systemd/system/"
sed -i '/^Wants=/d' "$root/etc/systemd/system/isolated.target"
echo 'CapabilityBoundingSet=~CAP_SYS_TIME' >> "$root/etc/systemd/system/dbus.service"
install -m600 api/guest-check "$root/api-test"
install -Dm600 api/trial.py "$root/app/trial.py"
while read -r sha name; do
    [[ "$sha" =~ ^[0-9a-f]{64}$ && "$name" =~ ^[a-z_]+\.py$ && -f "$2/$name" && ! -L "$2/$name" ]]
    install -Dm600 "$2/$name" "$root/app/server_control/$name"
done < api/OUTPUT.sha256
(cd "$root/app/server_control" && sha256sum --strict -c --quiet "$base/api/OUTPUT.sha256")
( cd "$root";find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum ) > logs/$tag.files
( cd "$root";find . -print0 | LC_ALL=C sort -z |cpio --null --reproducible --quiet -o -H newc --owner 0:0 ) > images/$tag.cpio
sha256sum images/$tag.cpio > logs/$tag.inputs
extra="clockapi4=lab systemd.unit=isolated.target systemd.show_status=false systemd.log_target=console systemd.default_timeout_start_sec=15s"
timeout -k 3 120 env -i HOME="$base/tmp" TMPDIR="$base/tmp" PATH=/usr/bin:/bin LC_ALL=C LD_LIBRARY_PATH="$base/local/usr/lib/x86_64-linux-gnu" QEMU_MODULE_DIR="$base/local/usr/lib/x86_64-linux-gnu/qemu" \
 "$base/local/usr/bin/qemu-system-x86_64" -L "$base/local/usr/share/qemu" -bios "$base/local/usr/share/seabios/bios-256k.bin" \
 -machine pc,accel=tcg -cpu max -smp 1 -m 1024M -nodefaults -no-user-config -no-reboot -nic none -monitor none -display none -serial stdio \
 -kernel "$kernel" -initrd "$base/images/$tag.cpio" -append "console=ttyS0,115200 rdinit=/init quiet panic=1 oops=panic sol_isolate2=tcg-only scenario=units $extra" </dev/null > "logs/$tag.log" 2>&1 || { tail -18 "logs/$tag.log"; exit 1; }
tail -20 "logs/$tag.log"
grep -q -a 'CLOCKAPI4_END rc=0' "logs/$tag.log"
