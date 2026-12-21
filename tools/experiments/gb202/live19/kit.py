"""Pack only the operator's measured SM120 child and local client libraries."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import sys

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2]
MODULES = """bench_fleet_window bench_pearl_peer bench_resident_loopback
bench_vllm_residual client_impact drain_observation fleet_drain fleet_geometry
fleet_hit_timing fleet_qualification fleet_server_evidence inference_control
test_miner_loopback verify_fleet_window verify_panel_receipts vllm_signals""".split()


def pack(build, sdk, kit):
    check = runpy.run_path(str(TOOLS / "check_sm120_kit.py"))["check"]
    check.__globals__.update(CUDA=("live19_miner",), HOST=())
    result = check(build, sdk, sdk / "usr/local/cuda-13.0/bin/cuobjdump")["live19_miner"]
    if not check.__globals__["TLS"] <= set(result["needed"]):
        raise ValueError("incomplete dependencies")
    kit.mkdir(mode=0o700)
    files = [build / "live19_miner", HERE / "client_hold.py"]
    files.extend(TOOLS / (m + ".py") for m in MODULES)
    manifest = []
    for path in files:
        dest = kit / path.name
        shutil.copyfile(path, dest)
        dest.chmod(0o500 if dest.name == "live19_miner" else 0o400)
        sha = hashlib.sha256(dest.read_bytes()).hexdigest()
        if dest.name == "live19_miner" and sha != result["sha256"]:
            raise ValueError("changed executable")
        manifest.append(f"{sha}  {dest.name}\n")
    (kit / "SHA256SUMS").write_text("".join(manifest), encoding="ascii")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    pack(*(Path(arg).resolve() for arg in sys.argv[1:]))
