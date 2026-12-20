#!/bin/bash
set -euo pipefail
r=$1
[[ "$r" == "$PWD"/images/* && -f "$r/etc/sol-isolate2" && $(id -u) != 0 ]]
install -Dm755 chronypkg/usr/sbin/chronyd "$r/usr/sbin/chronyd"
mkdir -p "$r"/{lib64,usr/lib/x86_64-linux-gnu,var/lib/chrony}
cp -a libstree/usr/lib/x86_64-linux-gnu/. "$r/usr/lib/x86_64-linux-gnu/"
ln -s usr/lib "$r/lib"
cp libstree/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 "$r/lib64/"
install -m644 src/config "$r/etc/chrony-test.conf"
case "$direction" in
 plus|minus) install -m755 checked/supervisor-"$direction" "$r/supervisor";;
 *) exit 2;;
esac
printf 'root:x:0:0::/root:/bin/sh\n_chrony:x:101:101::/var/lib/chrony:/bin/false\n' > "$r/etc/passwd"
printf 'root:x:0:\n_chrony:x:101:\n' > "$r/etc/group"
cat > "$r/test-chrony" <<'GUEST'
mkdir -m 750 /run/chrony
chown 101:101 /run/chrony /var/lib/chrony
exec /supervisor "$scenario"
GUEST
chmod 755 "$r" "$r"/{bin,sbin,usr,usr/lib,usr/sbin,usr/lib/x86_64-linux-gnu,lib64,etc,var,var/lib,var/lib/chrony,run,dev,sys,proc}
chmod 1777 "$r/tmp"
case "$mode" in
 recover) install -m755 checked/recover "$r/probe";;
 flags) install -m755 checked/flags "$r/probe";;
 invalid) install -m755 checked/invalid "$r/probe";;
 nano) install -m755 checked/nano "$r/probe";;
 reference) install -m755 checked/reference "$r/probe";;
 control) install -m755 checked/control "$r/probe";;
 *) exit 2;;
esac
