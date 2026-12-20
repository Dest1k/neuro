"""Qualify only explicit masks on both names, after preserving the observed link."""
from hashlib import sha256
from pathlib import Path

path = Path("boundlab/guest-check")
if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != (
    "585510ad3e0cf8af5a462ed032110b675c53784a2ee51f32fc95588bec56a81a"
):
    raise SystemExit("unexpected base")

source = path.read_text()
a = source.index('      if [ "$1" = linked ]')
b = source.index('    done', a)
source = source[:a] + '''      [ "$state" = masked ] && echo "$result" | grep -q 'is masked' || exit 99
''' + source[b:]
source = source.replace('  check_old linked', '''  [ "$(bus NameHasOwner s org.freedesktop.timesync1)" = "b false" ] || exit 99''')
source = source.replace('  check_old masked', '''  [ "$($bb readlink "$root/$alias")" = /dev/null ] || exit 99
  check_old masked''')
path.write_text(source)
