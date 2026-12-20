"""Differentiate a linked unit load error from rejection of both masked names."""
from hashlib import sha256
from pathlib import Path

path = Path("boundlab/guest-check")
if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != (
    "75656d297f16fc00b013422c11257e5f9e984c8fc3f6b59ae46208f0afb703e9"
):
    raise SystemExit("unexpected base")

source = path.read_text()
a = source.index('    for target in "$unit" "$alias";do')
b = source.index('\n  }', a)
probe = r'''    for target in "$unit" "$alias";do
      if result=$(ctl start "$target" 2>&1);then exit 99;fi
      state=$(ctl show "$target" -p LoadState --value) || exit 99
      pid=$(ctl show "$target" -p MainPID --value) || exit 99
      echo "DETAIL phase=$1 name=$target state=$state pid=$pid result=$result"
      [ "$pid" = 0 ] || exit 99
      if [ "$1" = linked ] && [ "$target" = "$alias" ];then
        [ "$state" = error ] && echo "$result" | grep -q 'File exists' || exit 99
      else
        [ "$state" = masked ] && echo "$result" | grep -q 'is masked' || exit 99
      fi
    done
    if detail=$(bus StartServiceByName su org.freedesktop.timesync1 0 2>&1);then exit 99;fi
    echo "BUS phase=$1 result=$detail"
    if [ "$1" = masked ];then
      echo "$detail" | grep -q 'is masked' || exit 99
    fi
    [ "$(bus NameHasOwner s org.freedesktop.timesync1)" = "b false" ] || exit 99
    [ "$(ctl show "$unit" -p MainPID --value)" = 0 ] || exit 99
    [ "$(ctl show "$alias" -p MainPID --value)" = 0 ] || exit 99
    echo "ACTIVE_CHECK phase=$1 direct=masked owner=0"'''
path.write_text(source[:a] + probe + source[b:])
