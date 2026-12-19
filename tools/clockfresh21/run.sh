#!/bin/bash
# CLOCKFRESH21: no installation, external clock or live traffic.
# Pass the three Ubuntu source files in one directory and the stock .deb.
set -euo pipefail
umask 077
test "$#" -eq 2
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
patch --dry-run -d src -p1 --fuzz=0 --batch --forward <"$tool/chrony-4.5-fresh.patch" >&2
patch -d src -p1 --fuzz=0 --batch --forward <"$tool/chrony-4.5-fresh.patch" >&2
bash "$tool/sandbox.sh" --bind "$PWD/src" /src --ro-bind "$tool/build.sh" /build.sh -- /bin/bash /build.sh >&2
sha256sum src/chronyd >&2
run_group(){
    local case_name
    for case_name in "$@"; do
        bash "$tool/sandbox.sh" --ro-bind "$PWD/src/chronyd" /test/usr/sbin/chronyd \
          --ro-bind "$PWD/stock/usr/bin/chronyc" /test/usr/bin/chronyc \
          --ro-bind "$PWD/base.py" /base.py --ro-bind "$tool/check.py" /lab.py \
          -- /usr/bin/python3 -IBS -u /lab.py "$case_name" >"$case_name.json"
    done
}
run_group before after selected age-filter brief & a=$!
run_group positive negative steady overlap & b=$!
run_group reject narrow & c=$!
run_group spaced silence limits & d=$!
rc=0
for worker in "$a" "$b" "$c" "$d"; do wait "$worker" || rc=1; done
test "$rc" = 0
for case_name in before after selected age-filter brief positive negative steady overlap reject narrow spaced silence limits; do
    test -s "$case_name.json"
    cat "$case_name.json"
done
