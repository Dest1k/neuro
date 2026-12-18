#!/bin/bash
set -euo pipefail
umask 077
ulimit -c 0
tag=$1
shift
execbin(){ timeout 14s python3 -IBS -Werror isolate.py "$PWD/bin/$tag" "$@"; }
if [[ ! -e raw ]]; then
 mkdir raw
 execbin init raw/empty >raw/init
fi
mkdir -p raw/$tag
for mode in "$@"; do
 d=raw/$tag/$mode
 mkdir "$d"
 cp raw/empty "$d/test"
 gen=$(python3 -IBS -c 'import secrets; print(secrets.token_hex(16))')
 echo "$gen" > "$d/gen"
 execbin run "$d/test" "$mode" "$gen" > "$d/log" 2> "$d/err" || { cat "$d/log" "$d/err"; exit 1; }
 cp "$d/test" "$d/copy"
 execbin reopen "$d/copy" > "$d/recovered" 2>> "$d/err" || { cat "$d/err"; exit 1; }
 echo "$tag $mode"
 grep -E '^stats|^error' "$d/log"
done
