#!/bin/bash
# Assemble once in a new private copy of isolate64, never install on the host.
set -euo pipefail
umask 077
cd "$(dirname "$0")"/..
[[ $(id -u) != 0 && ! -L bound5 && ! -L qual && ! -e boundlab && ! -L boundlab ]]
sha256sum --strict --quiet -c bound5/inputs.sha256
mkdir -m 700 boundlab
while read -r hash path;do
    [[ "$path" == qual/* && ! -L "$path" && -f "$path" ]]
    cp -p --parents "$path" boundlab
done < bound5/inputs.sha256
(cd boundlab && sha256sum --strict --quiet -c ../bound5/inputs.sha256)
mv boundlab/qual/* boundlab/
rmdir boundlab/qual
cp bound5/watch.inc bound5/wire.h boundlab/
patch --batch --forward --fuzz=0 -s -d boundlab -p1 < bound5/guest.patch
sha256sum --strict --quiet -c bound5/assembled.sha256
./boundlab/compile.sh
