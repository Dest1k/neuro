"""Exercise the actual CLI in a non-CUDA build. Never supply a compute grant."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

GENERATION = "0123456789abcdef0123456789abcdef"
REQUIRED = [
    "--inference-pipe",
    "--progress",
    "--drain-events",
    "--drain-tiles",
    GENERATION,
]
FLAG = "--proof-worker"


def check(exe, experimental):
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS="")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        profile = work / "miner.json"
        profile.write_text(
            json.dumps(
                {
                    "pool_host": "127.0.0.1",
                    "pool_port": 1,
                    "wallet": "fixture",
                    "worker": "local",
                    "backend": "cuda",
                    "rows": 1024,
                    "cols": 1024,
                    "journal": "journal.bin",
                }
            )
        )

        def expect(args, marker, *, stdin=subprocess.PIPE, absent=None):
            run = subprocess.run(
                [exe, "--config", str(profile), *args],
                cwd=work,
                env=env,
                stdin=stdin,
                capture_output=True,
                timeout=4,
                check=False,
            )
            if (
                run.returncode != 2
                or marker.encode() not in run.stderr
                or (absent and absent.encode() in run.stderr)
                or run.stdout
                or list(work.iterdir()) != [profile]
            ):
                raise RuntimeError(
                    f"unexpected startup for {args!r}: {run.returncode} {run.stderr!r}"
                )

        if not experimental:
            expect(["--help"], "--progress", absent=FLAG)
            expect([FLAG], "Неизвестный параметр")
            return

        expect(["--help"], FLAG)
        valid = [FLAG, *REQUIRED]
        # Both outcomes are read from the same EngineOptions used by run_miner.
        expect(REQUIRED, "В этой сборке нет CUDA", absent=FLAG)
        expect(valid, "В этой сборке нет CUDA для --proof-worker")
        expect([*valid, "--compact"], "В этой сборке нет CUDA для --proof-worker")
        expect(valid, "канал чтения на stdin", stdin=subprocess.DEVNULL)
        expect(valid[:-2], FLAG + " требует --inference-pipe")
        expect(valid[:-1] + [GENERATION[:-1]], "32 знаков")
        expect(valid[:-1] + ["g" * 32], "32 знаков")
        expect(valid + ["--drain-tiles", GENERATION], "Повтор --drain-tiles")
        for missing, marker in [
            ("--inference-pipe", "--drain-tiles требует"),
            ("--progress", "--inference-pipe требует"),
            ("--drain-events", "--inference-pipe требует"),
        ]:
            expect([arg for arg in valid if arg != missing], marker)
        expect(valid + [FLAG], "Повтор --proof-worker")
        expect(valid + ["--batch"], "--proof-worker несовместим")
        expect(valid + ["--cpu"], "--proof-worker требует CUDA")
        expect(valid + ["--attempt-timing"], "--proof-worker не сочетается")
        expect(valid + ["--inference-state", "probe.state"], "--inference-pipe требует")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True), sys.argv[2] == "1")
