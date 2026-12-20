#!/bin/busybox sh
# Disposable TCG initramfs only. No changes to masks, services or clocks.
set -eu
fail() {
    printf 'ISOLATE2_UNITS FAIL %s\n' "$*"
    exit 1
}
[ -f /isolate2-pins.sha256 ] || fail not-guest
IFS= read -r args </proc/cmdline || fail cmdline
case " $args " in *" isolate2.units=1 "*) ;; *) fail opt-in ;; esac
IFS= read -r rel </proc/sys/kernel/osrelease || fail release
[ "$rel" = 6.8.0-155-generic ] || fail kernel
IFS= read -r init </proc/1/comm || fail pid1
[ "$init" = systemd ] || fail pid1
set -- /sys/class/net/*
[ "$#" = 1 ] && [ "$1" = /sys/class/net/lo ] || fail network
[ ! -e /isolate2-never-enable ] || fail forbidden
BB=/bin/busybox
CTL=/usr/bin/systemctl
export LC_ALL=C SYSTEMD_COLORS=0 SYSTEMD_PAGER=cat
unset DBUS_SYSTEM_BUS_ADDRESS SYSTEMD_BUS_ADDRESS SYSTEMD_HOST SYSTEMD_MACHINE SYSTEMD_OFFLINE
[ "$("$BB" readlink /proc/1/exe)" = /usr/lib/systemd/systemd ] || fail pid1-exe
"$BB" sha256sum -c /isolate2-pins.sha256 || fail package
names='systemd-timesyncd.service dbus-org.freedesktop.timesync1.service chrony.service chronyd.service'
guard() {
    for f in /usr/lib/systemd/systemd-timesyncd /usr/sbin/chronyd /usr/lib/systemd/scripts/chronyd-starter.sh; do
        [ -f "$f" ] && [ ! -x "$f" ] || fail "executable $f"
    done
    for name in $names; do
        m=/etc/systemd/system/$name
        [ -L "$m" ] && [ "$("$BB" readlink "$m")" = /dev/null ] || fail "mask $name"
        [ -f "$m.d/99-isolate2.conf" ] || fail "guard $name"
    done
    for f in /run/systemd/timesync/synchronized /run/gooxi-clock23/status.json /run/chrony/chronyd.pid /run/chrony/chronyd.sock; do
        [ ! -e "$f" ] && [ ! -L "$f" ] || fail "marker $f"
    done
    for f in /proc/[0-9]*/comm; do
        [ -r "$f" ] || continue
        if IFS= read -r comm < "$f"; then
            case "$comm" in chronyd|systemd-timesyn*) fail clock-process ;; esac
        fi
    done
}
check() {
    props=$("$CTL" --system --no-pager show --all -p LoadState -p ActiveState -p SubState -p MainPID -p ControlPID -p Job "$1") || fail "show $1"
    for field in LoadState=masked ActiveState=inactive SubState=dead MainPID=0 ControlPID=0 Job=; do
        printf '%s\n' "$props" | "$BB" grep -Fxq "$field" || {
            printf '%s\n' "$props"
            fail "$1 $field"
        }
    done
}
guard
version=$("$CTL" --system --no-pager show --property=Version --value) || fail manager
case "$version" in 255.4-1ubuntu8.18) ;; *) fail manager-version ;; esac
printf 'ISOLATE2_UNITS manager=%s\n' "$version"
for u in $names; do check "$u"; done
printf 'ISOLATE2_BOOT guarded=4 owners=0 markers=0\n'
bus() {
    /usr/bin/busctl --system --no-pager --timeout=6s call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus "$@"
}
dbus_reject() {
    guard
    [ "$(bus NameHasOwner s org.freedesktop.systemd1)" = "b true" ] || fail dbus-systemd-unavailable
    [ "$(bus NameHasOwner s org.freedesktop.timesync1)" = "b false" ] || fail dbus-owner-before
    activatable=$(bus ListActivatableNames) || fail dbus-list
    case "$activatable" in *'"org.freedesktop.timesync1"'*) ;; *) fail dbus-name-not-registered ;; esac
    if detail=$(bus StartServiceByName su org.freedesktop.timesync1 0 2>&1); then
        fail dbus-activated
    fi
    printf 'ISOLATE2_DBUS round=%s result=%s\n' "$1" "$detail"
    case "$detail" in *timesync*"is masked"*) ;; *) fail dbus-not-mask ;; esac
    if detail=$(/usr/bin/busctl --system --no-pager --timeout=6s get-property org.freedesktop.timesync1 /org/freedesktop/timesync1 org.freedesktop.timesync1.Manager ServerName 2>&1); then
        fail dbus-property-activated
    fi
    printf 'ISOLATE2_PROPERTY round=%s result=%s\n' "$1" "$detail"
    case "$detail" in *timesync*"is masked"*) ;; *) fail dbus-property-not-mask ;; esac
    [ "$(bus NameHasOwner s org.freedesktop.timesync1)" = "b false" ] || fail dbus-owner-after
    guard
}
for round in 1 2; do
    dbus_reject "$round"
    for u in $names; do
        guard
        check "$u"
        if msg=$("$CTL" --system --no-pager --no-ask-password --no-block start "$u" 2>&1); then
            fail "unexpected-accept $u"
        fi
        case "$msg" in
            *"$u"*"is masked"*) ;;
            *) printf '%s\n' "$msg"; fail "not-mask $u" ;;
        esac
        check "$u"
        guard
        printf 'ISOLATE2_UNITS rejected round=%s unit=%s reason=masked\n' "$round" "$u"
    done
done
for u in $names; do check "$u"; done
guard
printf 'ISOLATE2_UNITS PASS rejections=8 dbus_masked=2 property_masked=2 utc=0 gpu=0\n'
