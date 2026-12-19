#!/bin/bash
# CLOCKMETER22: no installation, external clock or live traffic.
# Pass the three Ubuntu source files in one directory and the stock .deb.
set -euo pipefail
umask 077
test "$#" -ge 2
test "$(id -u)" -ne 0
test "$(uname -m)" = x86_64
tool=$(cd "$(dirname "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
cp -- "$1"/chrony_{4.5.orig.tar.gz,4.5-1ubuntu4.2.debian.tar.xz,4.5-1ubuntu4.2.dsc} "$scratch/"
cp -- "$2" "$scratch/stock.deb"
cp -- "$tool/../clockslew20/check.py" "$scratch/base.py"
cd "$scratch"
# SHA-256 from Ubuntu noble-updates Sources / Packages (verified offline).
sha256sum --strict -c --quiet - <<'END'
19fe1d9f4664d445a69a96c71e8fdb60bcd8df24c73d1386e02287f7366ad422  chrony_4.5.orig.tar.gz
ad09d3f40cfb28ce22cbc0e266d0a4818d8e4f98ee24634a8cc851065f37a29b  chrony_4.5-1ubuntu4.2.debian.tar.xz
a9a973483b17c9ffe21719a0d4f454d01383b9e8502c3adb094c02d2092a940b  chrony_4.5-1ubuntu4.2.dsc
434f9fda4bf0de2d0c89c132a0b2c1ddda2fdd50c2b0338e1422d015c45d72d2  stock.deb
1d1c611102d0b8c3533c28cc477f84e00c07943b2309801baa23f86ce1a67448  base.py
END
dpkg-deb --extract stock.deb stock
echo '271ea54c67206559437bd299d0e08c9e3d42ee6be322b1722e76311cd5d9df8d  stock/usr/bin/chronyc' | sha256sum --strict --quiet -c -
dpkg-source --no-check -x chrony_4.5-1ubuntu4.2.dsc src >&2
shift 2
cp -- "$tool/../clockfresh21/chrony-4.5-fresh.patch" initial.patch
cp -- "$tool/../clockfresh21/build.sh" build.sh
cp -- "$tool/../../docs/gb202-clockpath15-20261219.json" path.json
sha256sum --strict -c --quiet - <<'HASH'
224893e0b0e82528f182c360196bdda8fa30a6600b29641da09f8c9463590e44  initial.patch
95aba82d21957824c5a2ed188870c3f872cde40e8ab71cb0e9c935feb77fbf1d  build.sh
6db9f01fc32731507c5391374428ac9856cfb3fb2f7300f9202648315c5bf8ac  path.json
HASH
patch -d src -p1 --fuzz=0 --batch --forward < initial.patch >&2
echo '2594b88afd8df8d40d04b105001fbb7670832a54b6d76f66ef4020ca3cfa815b  src/fresh21.inc' | sha256sum --strict -c --quiet -
patch -d src -p1 --fuzz=0 --batch --forward <"$tool/margin.patch" >&2
bash "$tool/sandbox.sh" --bind "$PWD/src" /src --ro-bind "$PWD/build.sh" /build.sh -- /bin/bash /build.sh >&2
sha256sum src/chronyd >&2
if (( !$# )); then set -- slope limits restart model; fi
for key in "$@"; do
    case "$key" in slope|limits|restart|model) ;; *) exit 2 ;; esac
    bash "$tool/sandbox.sh" --ro-bind "$PWD/src/chronyd" /test/usr/sbin/chronyd \
        --ro-bind "$PWD/stock/usr/bin/chronyc" /test/usr/bin/chronyc \
        --ro-bind "$PWD/base.py" /base.py --ro-bind "$PWD/path.json" /path.json \
        --ro-bind "$tool/meter.py" /meter.py --ro-bind "$tool/$key.py" /check.py \
        -- /usr/bin/python3 -IBS -u /check.py
done
