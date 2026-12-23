"""Exercise the compiled duration check before device access, offline."""

from pathlib import Path
import hashlib
import os
import subprocess
import sys
import tempfile


OLD = "eb4898f28bcd597961bb4cd510e5e642a4c6713fab8a2382bd823c52f8095dc3"
NEW = "89068e40ae6c188b7a9f80124f34853a924c5e1434ae7bd89369a5d1ba64fca9"
PROFILE = b"expected controlled local compact fixture"
# The top-level handler deliberately hides the exception text.
NO_OBSERVER = "Запуск прерван. Проверьте конфигурацию и доступ к файлам.".encode()


def probe(binary, pin, cases):
    if hashlib.sha256(binary.read_bytes()).hexdigest() != pin:
        raise ValueError("unexpected worker")
    from bench_pearl_peer import Peer

    for seconds, expected in cases:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with Peer(root, 0, panel_mode="compact", stock_difficulty=True) as peer:
                # The native arm() requires a valid observer before GPU discovery.
                # This child gets no exit channel, no grants and no visible GPU.
                env = dict(PATH=os.defpath, CUDA_VISIBLE_DEVICES="", RAYON_NUM_THREADS="2",
                           NEURO_MAX_SECONDS=str(seconds))
                args = [binary, "--config", peer.profile, "--progress", "--drain-events",
                        "--inference-pipe", "--drain-tiles", "1" * 32, "--stop-file", root / "STOP"]
                p = subprocess.run(args, cwd=root, env=env, input=b"", stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=5)
            if p.returncode != 2 or p.stdout.strip() != expected or peer.receipts:
                raise RuntimeError((seconds, p.returncode, p.stdout[:120]))
            if set(root.iterdir()) != {peer.profile}:
                raise RuntimeError("unexpected ledger or proof")
            print(pin[:8], seconds, expected.decode())


if __name__ == "__main__":
    previous, candidate = [Path(p).resolve() for p in sys.argv[1:]]
    sys.path.insert(0, str(previous))
    probe(previous / "live19_miner", OLD, [(40, NO_OBSERVER), (41, PROFILE), (94, PROFILE)])
    probe(candidate, NEW, [(40, PROFILE), (93, PROFILE), (94, NO_OBSERVER), (95, PROFILE)])
