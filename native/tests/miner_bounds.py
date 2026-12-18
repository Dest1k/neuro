"""Invalid bounds must stop startup, even when no profile exists."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check(exe):
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS="")
    with tempfile.TemporaryDirectory() as work:
        for name, upper in (("NEURO_MAX_SECONDS", 120), ("NEURO_MAX_ATTEMPTS", 100000)):
            for value in ("", "1", str(upper), "0", "-1", " 2", "7s", str(upper + 1), "9" * 24):
                run = subprocess.run([exe, "--config", "nonexistent.json"], cwd=work,
                                     env={**env, name: value}, stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=4)
                invalid = value not in ("", "1", str(upper))
                if run.returncode != 2 or (name.encode() in run.stderr) != invalid:
                    raise RuntimeError(f"incorrect startup validation for {name} with {value!r}")
        if list(Path(work).iterdir()):
            raise RuntimeError("an invalid launch created a file")

        # Snapshot mode needs a single well-formed generation and a permit pipe.
        for args in (["--drain-tiles", "1" * 32],
                     ["--inference-pipe", "--drain-tiles", "0" * 31],
                     ["--inference-pipe", "--drain-tiles", "z" * 32],
                     ["--inference-pipe", "--drain-tiles", "a" * 32, "--drain-tiles", "b" * 32]):
            run = subprocess.run([exe, "--config", "absent.json", *args], cwd=work, env=env,
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
            if run.returncode != 2 or b"--drain-tiles" not in run.stderr or list(Path(work).iterdir()):
                raise RuntimeError(f"invalid drain generation accepted {args!r}")

        # An incompatible fast path must stop before CUDA, journal or network.
        profile = Path(work) / "standalone.json"
        profile.write_text(json.dumps(dict(pool_host="127.0.0.1", pool_port=1, wallet="fixture",
                                           worker="local", backend="cuda", rows=1024, cols=1024)))
        for args in ([], ["--cpu"], ["--wide", "--inference-state", "probe.state"],
                     ["--wide", "--release-context"], ["--wide", "--inference-state", "probe.state",
                                                        "--release-context"]):
            run = subprocess.run([exe, "--config", str(profile), "--batch", *args], cwd=work,
                                 env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
            if run.returncode != 2 or b"--batch" not in run.stderr:
                raise RuntimeError(f"incompatible batch launch accepted {args!r}")
            if list(Path(work).iterdir()) != [profile]:
                raise RuntimeError("an invalid batch launch created a file")

        for args in (["--compact"], ["--compact", "--wide", "--batch"],
                     ["--compact", "--batch", "--cpu"],
                     ["--compact", "--inference-state", "probe.state", "--cpu"],
                     ["--compact", "--inference-state", "probe.state", "--wide"],
                     ["--compact", "--release-context"],
                     ["--compact", "--batch", "--release-context"],
                     ["--compact", "--batch", "--inference-state", "probe.state"]):
            run = subprocess.run([exe, "--config", str(profile), *args], cwd=work, env=env,
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
            if (run.returncode != 2 or not (b"--compact" in run.stderr or b"--batch" in run.stderr)
                    or list(Path(work).iterdir()) != [profile]):
                raise RuntimeError(f"incompatible compact launch accepted {args!r}")

        config = json.loads(profile.read_text())
        profile.write_text(json.dumps({**config, "rows": 1536, "cols": 5120}))
        run = subprocess.run([exe, "--config", str(profile)], cwd=work, env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
        if run.returncode != 2 or b"--batch" not in run.stderr or list(Path(work).iterdir()) != [profile]:
            raise RuntimeError("compact dimensions must require a gate or explicit batching")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
