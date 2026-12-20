#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
r=$1
[[ $(id -u) != 0 && "$r" == "$PWD"/images/units* && "${r##*/}" =~ ^units[0-9]+$ && "$(realpath "$r")" == "$r" && -f "$r/etc/sol-isolate2" && $(<"$r/etc/sol-isolate2") = TCG_ONLY ]]
[[ ! -e "$r/usr/lib" && ! -L "$r/usr/lib" ]]
sha256sum --strict --quiet -c units/inputs.sha256
release=payload18
p=units/$release
for n in usr/lib/systemd/systemd usr/lib/systemd/systemd-executor usr/bin/dbus-daemon usr/bin/systemctl usr/bin/busctl; do
    install -Dm755 "$p/$n" "$r/$n"
done
for n in usr/lib/systemd/systemd-timesyncd usr/lib/systemd/scripts/chronyd-starter.sh usr/sbin/chronyd; do
    install -Dm600 "$p/$n" "$r/$n"
done
for n in usr/lib/systemd/system/{chrony,systemd-timesyncd}.service usr/share/dbus-1/system.conf usr/share/dbus-1/system.d/{org.freedesktop.systemd1,org.freedesktop.timesync1}.conf usr/share/dbus-1/system-services/org.freedesktop.timesync1.service; do
    install -Dm644 "$p/$n" "$r/$n"
done
python3 -IBS units/deps.py "$r" "$release" > "logs/${r##*/}.libs"
ln -s usr/lib "$r/lib"
ln -s usr/lib/x86_64-linux-gnu "$r/lib64"
mkdir -p "$r"/{etc/dbus-1/system.d,etc/systemd/system,usr/lib/systemd/system,var/lib/dbus}
ln -s ../run "$r/var/run"
printf 'root:x:0:0:root:/root:/bin/sh\nmessagebus:x:100:100::/:/bin/false\nsystemd-timesync:x:101:101::/:/bin/false\n_chrony:x:102:102::/:/bin/false\n' >"$r/etc/passwd"
printf 'root:x:0:\nmessagebus:x:100:\nsystemd-timesync:x:101:\n_chrony:x:102:\ntty:x:5:\n' >"$r/etc/group"
printf 'passwd: files\ngroup: files\nhosts: files\n' > "$r/etc/nsswitch.conf"
echo 5d90749031944355aff96d8d105d3123 > "$r/etc/machine-id"
printf 'NAME=Isolate2\nID=ubuntu\nVERSION_ID=24.04\n' > "$r/etc/os-release"
cp -a units/rootfs/. "$r/"
for name in systemd-timesyncd.service dbus-org.freedesktop.timesync1.service chrony.service chronyd.service; do
    ln -s /dev/null "$r/etc/systemd/system/$name"
done
find "$r" -type d -exec chmod 0755 '{}' +
chmod 0644 "$r"/etc/{passwd,group,machine-id,nsswitch.conf,os-release} "$r"/etc/systemd/system/isolated.target "$r"/etc/systemd/system/{isolate2-test.service,dbus.service,dbus.socket}
chmod 1777 "$r/tmp"

chmod 0644 "$r"/etc/systemd/system/*.service.d/*.conf
cmp units/libs.ref "logs/${r##*/}.libs"
base=$PWD
(
    cd "$r"
    for u in systemd-timesyncd.service dbus-org.freedesktop.timesync1.service chrony.service chronyd.service; do
        [[ $(readlink "etc/systemd/system/$u") == /dev/null ]]
    done
    sed 's@  /@  @' "$base/units/rootfs/isolate2-pins.sha256" | sha256sum --strict --quiet -c -
    sha256sum --strict --quiet -c "$base/units/dbus.sha256"
)
