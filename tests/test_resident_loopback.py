"""Real local sockets, four synthetic subprocesses and real private permit pipes."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_resident_loopback as probe
from verify_fleet_window import verify_window


# No CUDA or external address. One completed grid per granted heartbeat.
WORKER = r'''#!/usr/bin/env python3
import json
from pathlib import Path
import socket
import sys
from time import perf_counter_ns as now
config = json.loads(Path(sys.argv[2]).read_text())
assert sys.argv[3:7] == ["--progress", "--drain-events", "--inference-pipe", "--stop-file"]
assert sys.argv.count("--proof-worker") == 0
generation = sys.argv[sys.argv.index("--drain-tiles") + 1] if "--drain-tiles" in sys.argv else None
assert config["pool_host"] == "127.0.0.1" and config["wallet"].startswith("fixture-")
with socket.create_connection(("127.0.0.1", config["pool_port"]), timeout=2) as sock:
    auth = dict(jsonrpc="2.0", method="mining.authorize", id=1,
                params=dict(wallet=config["wallet"], type="v2"))
    sock.sendall((json.dumps(auth)+"\n").encode())
    stream = sock.makefile("rb")
    assert json.loads(stream.readline())["result"]
    assert json.loads(stream.readline())["params"]["job_id"] == "bench-214"
    admit = done = tiles = attempts = active = 0
    for line in sys.stdin:
        tag, stamp, seq, duty, trim = line.split()
        assert tag == "NIF1" and duty in ("0", "1000")
        if duty == "0":
            active = 0
            if generation is None:
                print("NDRAIN1", seq, now(), admit, admit, done, now())
            else:
                print("NDRAIN2", seq, now(), admit, admit, done, now(), tiles, generation)
        else:
            previous, admit, done = done, now(), now()
            if not active:
                print("NRESUME1", seq, done, admit, previous)
            active = 1
            attempts += 1
            tiles += config["rows"] * config["cols"] // 128
        print("NPROG1", now(), tiles, duty, flush=True)
    print("NPIPE1 CLOSED", now())
    print(f"Сеанс завершён. Заданий 1, попыток {attempts}, тайлов {tiles}, найдено 0, "
          "отправлено 0, принято 0, отклонено 0, устарело 0, без ответа 0.")
'''


@unittest.skipUnless(sys.platform == "linux", "Linux-only subprocess protocol")
class ResidentTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = base / "simulator"
        self.exe.write_text(WORKER, encoding="utf-8")
        self.exe.chmod(0o700)
        self.root = base / "capture"
        self.devices = [3, 0, 1, 2]
        self.enterContext(patch.object(os, "geteuid", return_value=1000))

    def result(self):
        data = json.loads((self.root / "result.json").read_text())
        self.assertTrue((self.root / "stop").exists())
        self.assertEqual(len(set(w["pid"] for w in data["workers"].values())), 4)
        pids = json.loads((self.root / "workers.json").read_text())
        self.assertEqual(pids, {d: {"pid": w["pid"]} for d, w in data["workers"].items()})
        for w in data["workers"].values():
            self.assertEqual(w["exit"], 0)
            with self.assertRaises(ChildProcessError):
                os.waitpid(w["pid"], os.WNOHANG)
        return data

    def test_no_resume_after_marker(self):
        marker = self.root / "zero.json"
        snapshots = []
        def check():
            if marker.exists():
                snapshots.append((time.perf_counter_ns(), json.loads(marker.read_text())))
        probe.run(self.root, self.exe, self.devices, zero_seconds=1, available=check)
        data = self.result()
        self.assertTrue(data["finished"] and snapshots)
        self.assertFalse(marker.exists())
        z = data["zero"]
        self.assertTrue(all(value == z for _, value in snapshots))
        self.assertTrue(z["ack_ns"] < z["ready_ns"] <= snapshots[0][0] < z["until_ns"])
        self.assertEqual(z["until_ns"] - z["ready_ns"], 1_000_000_000)
        self.assertEqual([x["name"] for x in data["phases"]], ["cold", "warmup", "warm_hold"])
        for f in data["frames"][data["phases"][2]["frame"]:]:
            self.assertEqual(f["duty"], [0] * 4)
        for key, w in z["workers"].items():
            self.assertEqual(w["last_tiles"], data["workers"][key]["counters"][2])
            self.assertGreater(w["done_ns"], 0)

    def test_zero_snapshot_per_worker_generation(self):
        probe.run(self.root, self.exe, self.devices, zero_seconds=1, drain_tiles=True)
        data = self.result()
        self.assertTrue(data["finished"])
        ids = data["drain_generations"]
        self.assertEqual(len(set(ids.values())), 4)
        for key, row in data["zero"]["workers"].items():
            self.assertEqual(row["ack_tiles"], data["workers"][key]["counters"][2])
            self.assertGreater(row["ack_tiles"], 0)
        ids["0"], ids["1"] = ids["1"], ids["0"]
        with self.assertRaises(ValueError):
            probe._audit(self.root, data)

    def _expect_proof_worker(self):
        flag = 'sys.argv.count("--proof-worker") == '
        self.exe.write_text(WORKER.replace(flag + "0", flag + "1"), encoding="utf-8")

    def test_proof_worker_opt_in_cli(self):
        self._expect_proof_worker()
        argv = ["bench", "--root", str(self.root), "--miner", str(self.exe),
                "--panel", "compact", "--drain-tiles", "--proof-worker"]
        with patch.object(sys, "argv", argv), patch.object(sys, "stdout", io.StringIO()) as out:
            probe.main()
        self.assertIs(json.loads(out.getvalue())["proof_worker_requested"], True)
        data = self.result()
        self.assertTrue(data["finished"])
        self.assertIs(data["proof_worker_requested"], True)
        self.assertEqual(len(set(data["drain_generations"].values())), 4)
        self.assertIsNone(data["proof_ok"])
        self.assertFalse(data["pool_acceptance_checked"])

    def test_proof_worker_opt_in_direct_call(self):
        self._expect_proof_worker()
        data = probe.run(self.root, self.exe, self.devices, drain_tiles=True, proof_worker=True)
        self.assertTrue(data["finished"])
        self.assertIs(data["proof_worker_requested"], True)
        self.assertIsNone(data["proof_ok"])
        self.assertFalse(data["pool_acceptance_checked"])

    def test_proof_worker_requires_tiles_and_no_timing(self):
        argv = ["bench", "--root", str(self.root), "--miner", str(self.exe), "--proof-worker"]
        for options, flags in (({}, []), ({"drain_tiles": True, "attempt_timing": True},
                                          ["--drain-tiles", "--attempt-timing"])):
            with self.subTest(options=options):
                with self.assertRaisesRegex(RuntimeError, "proof worker requires drain tiles and no attempt timing"):
                    probe.run(self.root, self.exe, self.devices, proof_worker=True, **options)
                with patch.object(sys, "argv", argv + flags), patch.object(sys, "stderr", io.StringIO()) as err:
                    with self.assertRaises(SystemExit) as raised:
                        probe.main()
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("--proof-worker requires", err.getvalue())
                self.assertFalse(self.root.exists())
        with self.assertRaisesRegex(RuntimeError, "invalid proof worker mode"):
            probe.run(self.root, self.exe, self.devices, drain_tiles=True, proof_worker=1)
        self.assertFalse(self.root.exists())

    def test_proof_worker_failure_is_not_an_acceptance(self):
        # A binary that rejects the option must not be retried without it.
        self.exe.write_text("""#!/usr/bin/env python3
from pathlib import Path
import sys
if "--proof-worker" in sys.argv:
    Path("rejected").touch(exist_ok=False)
    sys.exit(2)
Path("fallback").touch()
sys.exit(1)
""", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "worker or peer failed"):
            probe.run(self.root, self.exe, self.devices, drain_tiles=True, proof_worker=True)
        data = json.loads((self.root / "result.json").read_text())
        self.assertIs(data["proof_worker_requested"], True)
        self.assertFalse(data["finished"])
        self.assertIsNone(data["proof_ok"])
        self.assertTrue(list(self.root.glob("*/rejected")))
        self.assertFalse(list(self.root.glob("*/fallback")))

    def test_default_has_no_proof_worker_request(self):
        data = probe.run(self.root, self.exe, self.devices, drain_tiles=True)
        self.assertNotIn("proof_worker_requested", data)
        self.result()

    def test_zero_jump_at_marker(self):
        changed = WORKER.replace("            active = 0", """            active = 0
            if (Path.cwd().parent / "zero.json").exists() and not Path("jump").exists():
                Path("jump").touch()
                attempts += 1
                tiles += config["rows"] * config["cols"] // 128""")
        self.exe.write_text(changed, encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "work during HOLD"):
            probe.run(self.root, self.exe, self.devices, zero_seconds=1)
        self.assertFalse((self.root / "zero.json").exists())
        self.assertFalse(self.result()["finished"])

    def test_observe_drain_requires_generation(self):
        with self.assertRaisesRegex(RuntimeError, "requires tile snapshots"):
            probe.run(self.root, self.exe, self.devices, observe_drain=True)
        self.assertFalse(self.root.exists())

    def test_observed_reads_stay_fixed_through_zero(self):
        probe.run(self.root, self.exe, self.devices, zero_seconds=1,
                  drain_tiles=True, observe_drain=True)
        data = self.result()
        self.assertTrue(data["finished"])
        zero = data["zero"]
        warm = data["phases"][-1]
        self.assertEqual(zero["workers"], warm["workers"])
        for worker in zero["workers"].values():
            self.assertLessEqual(worker["ack_ns"], worker["read_ns"])
            self.assertLessEqual(worker["read_ns"], zero["ready_ns"])
        target = warm["reads"]["0"]
        target["read_ns"] = data["frames"][warm["frame"]]["end_ns"] - 1
        with self.assertRaisesRegex(ValueError, "wrong drain read time"):
            probe._audit(self.root, data)

    def test_missing_read_prevents_resume(self):
        from drain_observation import _Observer

        original = _Observer.wait

        def drop(observer, seconds, sequences, reads):
            original(observer, seconds, sequences, reads)
            reads.pop("2", None)

        with (
            patch.object(_Observer, "wait", drop),
            self.assertRaisesRegex(RuntimeError, "incomplete drain observations"),
        ):
            probe.run(self.root, self.exe, self.devices, drain_tiles=True, observe_drain=True)
        data = self.result()
        self.assertFalse(data["finished"])
        self.assertEqual([p["name"] for p in data["phases"]], ["cold", "warmup", "warm_hold"])
        for frame in data["frames"][data["phases"][-1]["frame"]:]:
            self.assertEqual(frame["duty"], [0] * 4)

    def test_read_follows_newline_without_changing_drain(self):
        # Device 2 writes an otherwise complete ACK during each request. Only
        # the next zero heartbeat releases its LF and the two progress lines.
        changed = WORKER.replace("    for line in sys.stdin:", """    partial = False
    for line in sys.stdin:
        if partial:
            print()
            print("NPROG1", now(), tiles, 0, flush=True)
            partial = False""").replace("            active = 0", """            if active and Path.cwd().name == "2":
                print("NDRAIN2", seq, now(), admit, admit, done, now(), tiles, generation, end="", flush=True)
                partial = True
                active = 0
                continue
            active = 0""")
        self.exe.write_text(changed, encoding="utf-8")
        probe.run(self.root, self.exe, self.devices, cycles=3, drain_tiles=True, observe_drain=True)
        data = self.result()
        self.assertTrue(data["finished"])
        requests = [p for p in data["phases"] if "request_in_ns" in p]
        self.assertEqual(len(requests), 3)
        for phase in requests:
            after = data["frames"][phase["frame"] + 1]["writes"]["2"][0]
            row = phase["workers"]["2"]
            self.assertGreaterEqual(row["read_ns"], after)
            for key, w in phase["workers"].items():
                self.assertEqual(w["read_ns"], phase["reads"][key]["read_ns"])
                self.assertEqual(w["stamp_to_read_ns"], w["read_ns"] - w["ack_ns"])
                self.assertGreaterEqual(w["stamp_to_read_ns"], 0)
            for latency, edge in (("drain_ns", "ack_ns"), ("arrival_to_read_ns", "read_ns")):
                self.assertEqual(phase[latency], max(w[edge] for w in phase["workers"].values())
                                 - phase["request_in_ns"])
        for summary, delay in (("synthetic_drain_ms", "drain_ns"),
                               ("synthetic_arrival_to_read_ms", "arrival_to_read_ns")):
            self.assertEqual(data[summary]["p99"], max(p[delay] for p in requests) / 1e6)
        probe._audit(self.root, data)
        del requests[0]["reads"]["2"]
        with self.assertRaisesRegex(RuntimeError, "incomplete drain observations"):
            probe._audit(self.root, data)

    def test_withdraw_zero(self):
        marker = self.root / "zero.json"
        def check():
            if marker.exists():
                raise RuntimeError("demand during zero")
        with self.assertRaisesRegex(RuntimeError, "demand during zero"):
            probe.run(self.root, self.exe, self.devices, zero_seconds=2, available=check)
        self.assertFalse(marker.exists())
        self.assertFalse(self.result()["finished"])

    def test_invalid_zero(self):
        for opt in (dict(cycles=4), dict(attempt_timing=True), dict(stock_difficulty=True), dict(zero_seconds=31),
                    dict(zero_seconds=False), dict(zero_seconds=0)):
            with self.assertRaisesRegex(RuntimeError, "invalid zero plan"):
                probe.run(self.root, self.exe, self.devices, **(dict(zero_seconds=3) | opt))
        self.assertFalse(self.root.exists())

    def test_stock_difficulty_without_receipts(self):
        job = dict(job_id="bench-203", target=f"{1 << 203:064x}", nbits="0x1a080000")
        offer = WORKER.replace('assert json.loads(stream.readline())["params"]["job_id"] == "bench-214"',
                               """params = json.loads(stream.readline())["params"]
    assert params["job_id"] == "bench-203" and int(params["target"], 16) == 1 << 203""")
        self.exe.write_text(offer)
        probe.run(self.root, self.exe, self.devices, panel="compact", stock_difficulty=True,
                  attempt_timing=True)
        data = self.result()
        self.assertEqual(data["stock_job"], job)
        for key in data["workers"]:
            self.assertEqual(json.loads((self.root / key / "stock-job.json").read_text()), job)
        with self.assertRaisesRegex(ValueError, "mode mismatch"):
            verify_window(self.root, __file__)
        result = verify_window(self.root, __file__, stock_difficulty=True)
        self.assertEqual(result["nbits"], job["nbits"])
        self.assertEqual(result["verified"], 0)
        self.assertFalse(result["ok"])
        self.assertFalse(result["qualified"])
        with self.assertRaises(ValueError):
            verify_window(self.root, __file__, stock_difficulty=True, limits=object())
        sidecar = self.root / "1" / "stock-job.json"
        for key in job:
            bad = dict(job, **{key: "wrong"})
            sidecar.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "stock job mismatch"):
                verify_window(self.root, __file__, stock_difficulty=True)
        sidecar.unlink()
        with self.assertRaises(ValueError):
            verify_window(self.root, __file__, stock_difficulty=True)
        data.pop("stock_job")
        (self.root / "result.json").write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "unexpected stock job"):
            verify_window(self.root, __file__)

    def test_exact_hit_with_reversed_worker_order(self):
        def row(done):
            return dict(done_ns=done, seen_ns=200, ack_ns=205)
        workers = {"1": row(95), "0": row(95), "2": row(94)}
        data = dict(phases=[dict(frame=0, workers=workers, request_in_ns=100)],
                    frames=[dict(start_ns=102, end_ns=115, writes={
                        "0": [103, 105], "1": [105, 110], "2": [111, 115]})])
        hit = {95: [95, 105, 178, 191, 205, 217, 240]}
        probe._attribute(data, {"0": hit, "1": {}, "2": hit})
        self.assertIsNone(workers["1"]["hit"])
        self.assertIsNone(workers["2"]["hit"])
        self.assertEqual(workers["0"]["observe_lower_bound_ns"], 95)
        self.assertEqual(workers["0"]["host_wait_ns"], 100)
        self.assertEqual(workers["0"]["hit"]["overlap_ns"]["proof"], 73)
        data["frames"][0]["writes"]["0"] = [106, 105]
        with self.assertRaises(RuntimeError):
            probe._attribute(data, {"0": hit, "1": {}, "2": hit})

    def test_synthetic_drains_and_negative_evidence(self):
        probe.run(self.root, self.exe, self.devices, attempt_timing=True)
        data = self.result()
        self.assertTrue(data["attempt_timing"])
        self.assertTrue(data["finished"])
        self.assertFalse(data["pool_acceptance_checked"])
        self.assertEqual(data["calls"], [])
        self.assertEqual(data["synthetic_drain_ms"]["n"], 3)
        samples = []
        end = 0
        for phase in data["phases"]:
            self.assertLess(end, phase["first_ns"])
            end = phase["last_ns"]
            self.assertLess(phase["first_ns"], end)
            if "drain_ns" in phase:
                last = max(w["ack_ns"] for w in phase["workers"].values())
                self.assertEqual(phase["drain_ns"], last - phase["request_in_ns"])
                samples.append(phase["drain_ns"])
        self.assertEqual(data["synthetic_drain_ms"]["p99"], max(samples) / 1e6)
        hold = data["phases"][2]
        self.assertEqual(hold["name"], "warm_hold")
        path = self.root / "0" / "output"
        original = path.read_bytes()
        rows = original.splitlines(keepends=True)
        early = next(row for row in rows if row.startswith(b"NPROG1 "))
        path.write_bytes(original.replace(early, early.rsplit(b" ", 1)[0] + b" -2\n", 1))
        with self.assertRaisesRegex(RuntimeError, "before first grant"):
            probe._audit(self.root, data)
        ack = next(i for i, row in enumerate(rows)
                   if row.startswith(f'NDRAIN1 {hold["workers"]["0"]["sequence"]} '.encode()))
        path.write_bytes(b"".join(rows[:ack] + rows[ack+1:]))
        with self.assertRaisesRegex(RuntimeError, "missing exact"):
            probe._audit(self.root, data)
        path.write_bytes(original)
        # One additional completed grid on a zero heartbeat. Retain monotonicity.
        for i in range(ack + 3, len(rows)):
            if rows[i].startswith(b"NPROG1 "):
                tag, stamp, tiles, duty = rows[i].split()
                rows[i] = b" ".join((tag, stamp, str(int(tiles) + 8192).encode(), duty)) + b"\n"
        path.write_bytes(b"".join(rows))
        with self.assertRaisesRegex(RuntimeError, "work during HOLD"):
            probe._audit(self.root, data)

    def test_partial_publication_closes_all_children(self):
        send = probe.InferencePipe.send
        grants = []

        def fault(writer, action):
            if action.permille:
                grants.append(writer)
                if len(grants) == 2:
                    raise BrokenPipeError()
            return send(writer, action)

        with patch.object(probe.InferencePipe, "send", fault):
            with self.assertRaisesRegex(RuntimeError, "permit channel"):
                probe.run(self.root, self.exe, self.devices, panel="compact")
        self.assertFalse(self.result()["finished"])
        self.assertEqual(len(grants), 2)
        self.assertFalse(any(w.active for w in grants))

    def test_revoke_during_cold_phase(self):
        def guard():
            if (self.root / "2" / "output").exists() and all(
                    b"NPROG1 " in (self.root / str(d) / "output").read_bytes() for d in self.devices):
                raise RuntimeError("lease lost")

        with self.assertRaisesRegex(RuntimeError, "lease lost"):
            probe.run(self.root, self.exe, self.devices, available=guard)
        self.assertFalse(self.result()["finished"])

    def test_idle_check_cannot_hide_work_after_ack(self):
        send = probe.InferencePipe.send
        grants = []

        def inject(writer, action):
            if action.permille:
                grants.append(writer)
            if action.reason == "idle-check":
                # Inject one unauthorized positive grant on the wire. The
                # command log still records a zero. The next grant must fail.
                return send(writer, probe.Decision(1000, False, "broken"))
            return send(writer, action)

        with patch.object(probe.InferencePipe, "send", inject):
            with self.assertRaisesRegex(RuntimeError, "permit channel"):
                probe.run(self.root, self.exe, self.devices)
        result = self.result()
        self.assertEqual(grants, [])
        self.assertFalse(result["finished"])
        self.assertTrue(all(not any(f["duty"]) for f in result["frames"]))

    def test_invalid_plans_before_spawn(self):
        with patch.object(probe.subprocess, "Popen", side_effect=AssertionError("unexpected worker")):
            for devices in ([0], [0, 1, 1, 3], [0, 1, 2, -1]):
                with self.assertRaises(RuntimeError):
                    probe.run(self.root, self.exe, devices)
            with patch.object(os, "geteuid", return_value=0), self.assertRaises(RuntimeError):
                probe.run(self.root, self.exe, self.devices)
            self.assertFalse(self.root.exists())

    def test_revocation_on_first_and_last_send(self):
        send = probe.InferencePipe.send
        for limit in (1, 4):
            with self.subTest(limit=limit):
                self.root = self.exe.parent / f"send-{limit}"
                grants = []

                def revoke(writer, action):
                    seq = send(writer, action)
                    if action.permille:
                        grants.append(writer)
                    return seq

                def guard():
                    if len(grants) >= limit:
                        raise RuntimeError("lease lost")

                with patch.object(probe.InferencePipe, "send", revoke):
                    with self.assertRaisesRegex(RuntimeError, "permit channel"):
                        probe.run(self.root, self.exe, self.devices, available=guard)
                self.assertEqual(len(grants), limit)
                self.assertFalse(self.result()["finished"])

    def test_expired_audit_prevents_first_grant(self):
        audit = probe._audit

        def delayed(*args, **kwargs):
            audit(*args, **kwargs)
            if "through_ns" in kwargs:
                time.sleep(.36)

        with patch.object(probe, "_audit", delayed), self.assertRaisesRegex(RuntimeError, "permit channel"):
            probe.run(self.root, self.exe, self.devices)
        self.assertFalse(self.result()["finished"])
        for device in self.devices:
            self.assertNotIn(b"NRESUME1", (self.root / str(device) / "output").read_bytes())

    def test_external_stop_in_final_audit(self):
        audit = probe._audit

        def final(root, report, **kwargs):
            audit(root, report, **kwargs)
            if report["phases"][-1]["name"] == "final" and "pipe_shutdown_ns" not in report:
                (root / "stop").touch()

        with patch.object(probe, "_audit", final), self.assertRaisesRegex(RuntimeError, "external stop"):
            probe.run(self.root, self.exe, self.devices)
        self.assertFalse(self.result()["finished"])

    def test_revocation_in_last_audit(self):
        audit = probe._audit
        revoked = False

        def final(root, report, **kwargs):
            nonlocal revoked
            audit(root, report, **kwargs)
            revoked = "pipe_shutdown_ns" in report

        def guard():
            if revoked:
                raise RuntimeError("lease lost after shutdown")

        with patch.object(probe, "_audit", final), self.assertRaisesRegex(RuntimeError, "after shutdown"):
            probe.run(self.root, self.exe, self.devices, available=guard)
        self.assertFalse(self.result()["finished"])


if __name__ == "__main__":
    unittest.main()
