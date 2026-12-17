"""Local process fixtures for the fleet supervisor. No CUDA, network or real profiles."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import neuro_fleet as fleet


def dummy():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--device", type=int, required=True)
    parser.add_argument("--stop-file", type=Path, required=True)
    parser.add_argument("--journal-per-device", action="store_true", required=True)
    parser.add_argument("--inference-state")
    parser.add_argument("--release-context", action="store_true")
    for flag in ("--wide", "--batch", "--compact"):
        parser.add_argument(flag, dest="panel", action="append_const", const=flag)
    args = parser.parse_args(sys.argv[2:])
    config = json.loads(args.config.read_text(encoding="utf-8"))
    directory = args.config.parent
    device = args.device
    with (directory / f"ready-{device}").open("x", encoding="utf-8") as record:
        json.dump({"release": args.release_context, "state": args.inference_state,
                   "stop": str(args.stop_file), "panel": args.panel or []}, record)
    sys.stdout.buffer.write((
        "\x1b[31m00:00:01  МАЙНИНГ  1.234 TH/s  5.0 попыток/с  заданий 1  отправлено 1"
        "  принято 1  отклонено 0\x1b[0m\n"
        f"wallet={config['wallet']}\n").encode())
    sys.stdout.flush()
    sys.stderr.buffer.write(("Вычисления остановлены. " + config["wallet"] + "\n").encode())
    sys.stderr.flush()
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if args.stop_file.is_file() and config.get("ignore") != device:
            (directory / f"stopped-{device}").touch()
            return 0
        if (device == config.get("leader")
                and all((directory / f"ready-{d}").is_file() for d in config["expected"])):
            return config["exit"]
        time.sleep(0.02)
    return 99


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="fleet test ")))
        self.profile = self.root / "test profile.json"
        self.output = io.StringIO()
        self.children = []
        self.extra = {}
        self.trigger = None
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(redirect_stderr(self.output))
        self.enterContext(patch.object(fleet, "GRACE_SECONDS", 2))
        real_launch = fleet.launch

        def launch(command):
            self.assertFalse(any("sensitive-example" in str(arg) for arg in command))
            if self.trigger and len(self.children) == 1:
                self.trigger()
            child = real_launch([command[0], "-I", "-B", Path(__file__).resolve(),
                                 "--dummy", *command[1:]])
            self.children.append(child)
            return child

        self.enterContext(patch.object(fleet, "launch", launch))

    def tearDown(self):
        for process in self.children:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
                self.fail("child outlived its supervisor")
        self.assertNotIn("sensitive-example", self.output.getvalue())

    def invoke(self, devices, *mode):
        profile = {"wallet": "sensitive-example", "backend": "cuda", **self.extra}
        self.profile.write_text(json.dumps(profile), encoding="utf-8")
        return fleet.main(["--miner", sys.executable, "--config", str(self.profile),
                           "--devices", devices, *mode])

    def record(self, device):
        return json.loads((self.root / f"ready-{device}").read_text(encoding="utf-8"))

    def test_device_mapping_and_clean_exit(self):
        self.extra = dict(leader=1, expected=[1, 3], exit=0)
        template = str(self.root / "GPU {device}.state")
        self.assertEqual(self.invoke("1,3,01, 3", "--state", template, "--release-context"), 0)
        self.assertEqual(len(self.children), 2)
        self.assertEqual(self.record(1)["stop"], self.record(3)["stop"])
        self.assertFalse(Path(self.record(1)["stop"]).exists())
        self.assertTrue((self.root / "stopped-3").is_file())
        for device in (1, 3):
            self.assertTrue(self.record(device)["release"])
            self.assertEqual(self.record(device)["panel"], [])
            self.assertEqual(self.record(device)["state"], str(self.root / f"GPU {device}.state"))
            self.assertIn(f"[GPU {device}] 00:00:01  МАЙНИНГ  1.234 TH/s", self.output.getvalue())
        self.assertNotIn("\x1b", self.output.getvalue())

    def test_one_failure_stops_rest_without_writing_shared_state(self):
        self.extra = dict(leader=2, expected=[0, 1, 2], exit=7)
        state = self.root / "tp.state"
        state.write_bytes(b"untouched")
        self.assertEqual(self.invoke("0,1,2", "--state", str(state)), 7)
        for device in (0, 1):
            self.assertEqual(self.record(device)["state"], str(state))
            self.assertFalse(self.record(device)["release"])
            self.assertEqual(self.record(device)["panel"], [])
            self.assertTrue((self.root / f"stopped-{device}").is_file())
        self.assertEqual(state.read_bytes(), b"untouched")

    def test_standalone_single_device(self):
        self.extra = dict(leader=4, expected=[4], exit=0)
        self.assertEqual(self.invoke("4,4", "--standalone"), 0)
        self.assertIsNone(self.record(4)["state"])
        self.assertEqual(self.record(4)["panel"], [])
        self.assertEqual(len(self.children), 1)

    def test_explicit_panel_flags_reach_each_device_once(self):
        cases = (
            ({}, ("--wide",)),
            ({"rows": 1024}, ("--wide", "--batch")),
            ({"rows": 1024, "cols": 1024}, ("--batch", "--compact")),
            ({"cols": 8192}, ("--batch",)),
            ({"rows": 1536, "cols": 5120}, ("--batch",)),
        )
        for i, (profile, flags) in enumerate(cases):
            with self.subTest(profile=profile, flags=flags):
                first, second = 2 * i, 2 * i + 1
                self.extra = dict(leader=first, expected=[first, second], exit=0, **profile)
                before = len(self.children)
                self.assertEqual(self.invoke(f"{first},{second},{first}", "--standalone", *flags), 0)
                self.assertEqual(len(self.children) - before, 2)
                for device in (first, second):
                    record = self.record(device)
                    self.assertCountEqual(record["panel"], flags)
                    self.assertIsNone(record["state"])
                    self.assertFalse(record["release"])
                original = json.dumps({"wallet": "sensitive-example", "backend": "cuda", **self.extra})
                self.assertTrue(self.profile.read_text(encoding="utf-8") == original, "profile changed")

    def test_wide_with_inference_keeps_context_warm_by_default(self):
        self.extra = dict(leader=2, expected=[2, 5], exit=0)
        template = str(self.root / "shared-{device}.state")
        self.assertEqual(self.invoke("2,5", "--state", template, "--wide"), 0)
        for device in (2, 5):
            record = self.record(device)
            self.assertEqual(record["panel"], ["--wide"])
            self.assertEqual(record["state"], template.format(device=device))
            self.assertFalse(record["release"])

    def test_controlled_compact_forwards_single_attempts_and_optional_reclaim(self):
        cases = (
            ({}, ["--compact"], False),
            ({"rows": 1024, "cols": 1024}, ["--compact"], True),
            ({"rows": 1536, "cols": 5120}, [], False),
            ({"rows": 1536, "cols": 5120}, [], True),
        )
        for i, (profile, flags, release) in enumerate(cases):
            with self.subTest(profile=profile, release=release):
                first, second = 2 * i, 2 * i + 1
                self.extra = dict(leader=first, expected=[first, second], exit=0, **profile)
                state = str(self.root / ("gpu-{device}.state" if flags else "shared.state"))
                reclaim = ["--release-context"] if release else []
                self.assertEqual(self.invoke(f"{first},{second}", "--state", state, *flags, *reclaim), 0)
                for device in (first, second):
                    record = self.record(device)
                    self.assertEqual(record["panel"], flags)
                    self.assertEqual(record["state"], state.format(device=device))
                    self.assertEqual(record["release"], release)
                original = json.dumps({"wallet": "sensitive-example", "backend": "cuda", **self.extra})
                self.assertTrue(self.profile.read_text(encoding="utf-8") == original, "profile changed")

    def test_incompatible_panels_rejected_before_launch(self):
        cases = (
            ({}, ("--standalone", "--compact")),
            ({}, ("--standalone", "--compact", "--wide", "--batch")),
            ({}, ("--standalone", "--batch")),
            ({}, ("--state", "shared", "--batch", "--wide")),
            ({}, ("--state", "shared", "--compact", "--batch")),
            ({}, ("--state", "shared", "--compact", "--batch", "--release-context")),
            ({}, ("--state", "shared", "--compact", "--wide")),
            ({}, ("--standalone", "--compact", "--batch", "--release-context")),
            ({"backend": "cpu"}, ("--state", "shared", "--compact")),
            ({"cols": 8192}, ("--state", "shared", "--compact")),
            ({"rows": 1536, "cols": 5120}, ("--state", "shared", "--compact")),
            ({"rows": 1536.0, "cols": 5120}, ("--state", "shared")),
            ({}, ("--standalone", "--wide", "--batch", "--release-context")),
            ({"backend": "cpu"}, ("--standalone", "--compact", "--batch")),
            ({"cols": 8192}, ("--standalone", "--wide")),
            ({"rows": 512}, ("--standalone", "--compact", "--batch")),
            ({"cols": 4096}, ("--standalone", "--batch")),
            ({"rows": 2048, "cols": 8192}, ("--standalone", "--batch")),
            ({"rows": 1536, "cols": 5120}, ("--standalone",)),
            ({"rows": 1536, "cols": 5120}, ("--standalone", "--compact", "--batch")),
            ({"rows": 1536, "cols": 5120}, ("--state", "shared", "--batch")),
            ({"cols": "8192"}, ("--standalone", "--batch")),
            ({"rows": 1024.0}, ("--standalone", "--wide")),
        )
        with patch.object(fleet, "launch", side_effect=AssertionError("unexpected child")) as launch:
            for profile, flags in cases:
                self.extra = profile
                with self.subTest(profile=profile, flags=flags):
                    with self.assertRaises(SystemExit) as exc:
                        self.invoke("0,1", *flags)
                    self.assertEqual(exc.exception.code, 2)
            launch.assert_not_called()

    def test_partial_launch_failure(self):
        def fail():
            raise OSError("sensitive-example")
        self.trigger = fail
        self.assertEqual(self.invoke("0,1", "--standalone"), 1)
        self.assertTrue((self.root / "stopped-0").is_file())

    def test_interrupt_during_launch(self):
        def interrupt():
            raise KeyboardInterrupt
        self.trigger = interrupt
        self.assertEqual(self.invoke("0,1", "--standalone"), 130)
        self.assertTrue((self.root / "stopped-0").is_file())

    def test_signal_is_deferred_until_process_registered(self):
        previous = signal.getsignal(signal.SIGINT)
        if os.name == "posix":
            self.trigger = lambda: signal.raise_signal(signal.SIGINT)
        else:
            self.trigger = lambda: signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        self.assertEqual(self.invoke("0,1,2", "--standalone"), 130)
        self.assertEqual(len(self.children), 2)
        for device in (0, 1):
            self.assertTrue((self.root / f"stopped-{device}").is_file())
        self.assertIs(signal.getsignal(signal.SIGINT), previous)

    def test_pipe_status_keeps_inference_telemetry_and_summary(self):
        lines = []
        for state in ("ПАУЗА / нет сигнала", "ПАУЗА / инференс", "МАЙНИНГ / допуск 42.0%"):
            lines.append(f"00:05:11  {state}  0.000 TH/s  0.0 попыток/с  заданий 4  сложность 256"
                         "  отправлено 2  принято 1  отклонено 0  GPU 5%   55 °C   89 Вт   "
                         "VRAM 0.5 / 16.0 ГиБ  wallet=sensitive-example")
        lines.append("Сеанс завершён. Заданий 4, попыток 80, тайлов 655360, найдено 2, отправлено 2, "
                     "принято 1, отклонено 0, устарело 0, без ответа 1.")
        fleet.relay(5, io.BytesIO("\n".join(lines).encode()))
        output = self.output.getvalue()
        self.assertEqual(output.count("[GPU 5]"), 4)
        self.assertEqual(output.count("VRAM 0.5 / 16.0 ГиБ"), 3)
        for value in ("ПАУЗА / нет сигнала", "ПАУЗА / инференс", "допуск 42.0%", "без ответа 1."):
            self.assertIn(value, output)

    def test_stalled_miner_is_reaped_without_harming_other_processes(self):
        self.extra = dict(leader=0, expected=[0, 1], exit=0, ignore=1)
        other = subprocess.Popen([sys.executable, "-I", "-B", "-c", "import time; time.sleep(10)"])
        try:
            with patch.object(fleet, "GRACE_SECONDS", .15):
                self.assertEqual(self.invoke("0,1", "--standalone"), 1)
            self.assertIn("принудительное завершение", self.output.getvalue())
            self.assertIsNone(other.poll())
        finally:
            other.kill()
            other.wait(timeout=2)

    def test_bad_arguments_never_start_a_process(self):
        for devices, mode in (("", ["--standalone"]), ("3,", ["--standalone"]),
                              ("-1", ["--standalone"]), ("0,2-3", ["--standalone"]),
                              ("0", []), ("0", ["--standalone", "--release-context"]), ("0", ["--standalone", "--state", "shared"]),
                              ("0", ["--state", "bad{index}"]), ("0", ["--state", ""])):
            with self.subTest(devices=devices, mode=mode), self.assertRaises(SystemExit):
                self.invoke(devices, *mode)
        self.extra = dict(backend="cpu")
        with self.assertRaises(SystemExit):
            self.invoke("0,1", "--standalone")
        self.assertFalse(self.children)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--dummy"]:
        sys.exit(dummy())
    unittest.main()
