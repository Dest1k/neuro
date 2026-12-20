"""Model the observed unit links only inside the guest, with no executable old client."""
from hashlib import sha256
from pathlib import Path

path = Path("boundlab/guest-check")
if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != (
    "ae2ae3e35799be00d05854766815bc5fa04e8a21ea0d42de9aa34a7ce957ec4d"
):
    raise SystemExit("unexpected base")
source = path.read_text()
old = " boot)"
new = r''' boot)
  bb=/bin/busybox
  bus(){ /usr/bin/busctl --system --no-pager --timeout=4s call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus "$@"; }
  unit=systemd-timesyncd.service
  alias=dbus-org.freedesktop.timesync1.service
  root=/etc/systemd/system
  real=/usr/lib/systemd/system/$unit
  check_old(){
    [ ! -x /usr/lib/systemd/systemd-timesyncd ] || exit 99
    [ "$($bb readlink "$root/$unit")" = /dev/null ] || exit 99
    [ "$(bus NameHasOwner s org.freedesktop.timesync1)" = "b false" ] || exit 99
    for target in "$unit" "$alias";do
      if result=$(ctl start "$target" 2>&1);then exit 99;fi
      echo "$result" | grep -q 'is masked' || { echo "unexpected $result";exit 99; }
      [ "$(ctl show "$target" -p MainPID --value)" = 0 ] || exit 99
    done
    if detail=$(bus StartServiceByName su org.freedesktop.timesync1 0 2>&1);then exit 99;fi
    echo "$detail" | grep -q 'is masked' || { echo "unexpected $detail";exit 99; }
    [ "$(bus NameHasOwner s org.freedesktop.timesync1)" = "b false" ] || exit 99
    echo "ACTIVE_CHECK phase=$1 direct=masked alias=masked dbus=masked owner=0"
  }
  [ ! -x /usr/lib/systemd/systemd-timesyncd ] && [ -f "$real" ] || exit 99
  [ "$($bb readlink "$root/$unit")" = /dev/null ] || exit 99
  [ "$($bb readlink "$root/$alias")" = /dev/null ] || exit 99
  mkdir "$root/isolated.target.wants"
  ln -s "$real" "$root/isolated.target.wants/$unit"
  $bb mv "$root/$alias" /run/alias-mask
  ln -s "$real" "$root/$alias"
  ctl daemon-reload
  check_old linked
  [ "$($bb readlink "$root/$alias")" = "$real" ] || exit 99
  $bb mv "$root/$alias" /run/alias-original
  $bb mv /run/alias-mask "$root/$alias"
  ctl daemon-reload
  check_old masked
  [ "$($bb readlink /run/alias-original)" = "$real" ] || exit 99
  [ "$($bb readlink "$root/isolated.target.wants/$unit")" = "$real" ] || exit 99
  echo 'ALIAS retained=1 wants=1'
'''
if source.count(old) != 1:
    raise SystemExit("unexpected template")
path.write_text(source.replace(old, new))
