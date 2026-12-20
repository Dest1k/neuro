#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin LC_ALL=C
[[ $# == 2 && $EUID -ne 0 ]]
base=$(cd -- "$(dirname -- "$0")" && pwd -P)
r=$(realpath -e -- "$1")
p=$(realpath -e -- "$2")
[[ "$r" != / && -d "$r" && -O "$r" && ! -L "$1" && -d "$p" && "$p" != "$r" ]]
[[ -f "$r/etc/sol-isolate2" && $(<"$r/etc/sol-isolate2") = TCG_ONLY ]]
cd "$r"
verify_base() {
    echo 'b72cc4b1bf699a426a17c0103d7cca53d9f32712a1b7d04de5790438fda0e6a9  isolate2-pins.sha256' | sha256sum --strict --quiet -c -
    sed 's@  /@  @' isolate2-pins.sha256 | sha256sum --strict --quiet -c -
    for n in chrony.service chronyd.service dbus-org.freedesktop.timesync1.service systemd-timesyncd.service; do
        [[ $(readlink "etc/systemd/system/$n") == /dev/null ]]
    done
    for f in usr/lib/systemd/systemd-timesyncd usr/sbin/chronyd usr/lib/systemd/scripts/chronyd-starter.sh; do
        [[ -f "$f" && ! -x "$f" ]]
    done
}
verify_base
(cd "$p"; sha256sum --strict --quiet -c "$base/timedated.sha256")
alias_path=usr/lib/systemd/system/dbus-org.freedesktop.timedate1.service
[[ $(readlink "$p/$alias_path") = systemd-timedated.service ]]
drop=etc/systemd/system/systemd-timedated.service.d
for d in usr/lib/systemd usr/lib/systemd/system usr/share/dbus-1/system.d usr/share/dbus-1/system-services etc/systemd/system var; do
    [[ -d "$d" && $(realpath -e "$d") = "$r/$d" ]]
done
for f in "$alias_path" "$drop" read-sync consumer.sha256 var/tmp; do
    [[ ! -e "$f" && ! -L "$f" ]]
done
while read -r _ f; do
    [[ "$f" == usr/* && $(realpath -m "$f") = "$r/$f" && ! -e "$f" && ! -L "$f" ]]
done < "$base/timedated.sha256"
while read -r _ f; do
    mode=0644
    if [[ "$f" == usr/lib/systemd/systemd-timedated ]]; then mode=0755; fi
    install -m "$mode" -- "$p/$f" "$f"
done < "$base/timedated.sha256"
ln -s systemd-timedated.service "$alias_path"
mkdir -m 0755 "$drop"
mkdir -m 1777 var/tmp
install -m 0644 "$base/consumer-only.conf" "$drop/99-consumer-only.conf"
install -m 0600 "$base/read-sync" read-sync
{
    sed 's@  @  /@' "$base/timedated.sha256"
    sha256sum "$drop/99-consumer-only.conf" read-sync | sed 's@  @  /@'
} > consumer.sha256
sha256sum --strict --quiet -c "$base/timedated.sha256"
verify_base
