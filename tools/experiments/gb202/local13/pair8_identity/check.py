"""Reproduce the reviewed READY8 suite for READY10. Offline fixtures only."""
from hashlib import sha256
from pathlib import Path
import sys


def main():
    here = Path(__file__).resolve().parent
    original = (here.parent / "pair8_intake" / "check.py").read_bytes()
    assert sha256(original).hexdigest() == "6e2bb3432fe3dfda335a0c2a14436bf82434be663696f6a92a1b4ed86a15430c"
    source = original.decode()
    for before, after in (("pair8g/bundle", "pair8j/bundle"), ("READY7", "READY10"),
                          ('"pair8_intake/test_intake.py"', '"pair8_series/test_intake.py", "pair8_series/test_boundaries.py", "pair8_gate/test_gate.py", "pair8_identity/test_identity.py"'),
                          ('Path(__file__).with_name("test_intake.py")',
                           'Path(__file__).parent.parent / "pair8_intake" / "test_intake.py"')):
        assert source.count(before) == 1
        source = source.replace(before, after)
    exec(compile(source, "offline_fixtures", "exec"), dict(__name__="__main__", __file__=str(here / "check.py")))


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    main()
