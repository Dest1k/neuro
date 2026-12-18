"""Pure in-memory tests. No real procfs, framework, driver or device calls."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from uuid import UUID

from nvml_board import BoardReader, Identity, Unavailable
from test_tp_vram import Rig

_BOOT = str(UUID(int=999))


class Proc:
    def __init__(self, pid, ns, chain):
        self.nodes = {"1/ns/pid": ns, "self/ns/pid": 66, "self/ns/time": 88,
                      "self": 123, str(pid): 123}
        # Delimiters in comm must not shift the start-time column.
        self.info = {"sys/kernel/random/boot_id": _BOOT.encode() + b"\n",
                     "self/stat": str(pid).encode() + b" (test) with (space)) S " + b"0 " * 18 + b"5678 9\n",
                     "self/status": b"Name: x\nNSpid:\t" + chain + b"\n"}
        self.reads = 0

    def inode(self, name):
        return self.nodes[name]

    def read(self, name):
        self.reads += 1
        return self.info[name]


class NVML:
    def __init__(self, uuid):
        self.uuid = uuid
        self.mode = (0, 0)
        self.rows = [(20400, 700), (41, 120)]  # local PID collision on the host
        self.n = 0
        self.on_memory = lambda: None

    def nvmlDeviceGetHandleByUUID(self, name):
        self.requested = name
        return 12

    def nvmlDeviceGetUUID(self, handle):
        return self.uuid.encode()

    def nvmlDeviceGetMigMode(self, handle):
        return self.mode

    def nvmlDeviceGetComputeRunningProcesses(self, handle):
        self.n += 1
        return [SimpleNamespace(pid=p, usedGpuMemory=v) for p, v in self.rows]

    def nvmlDeviceGetMemoryInfo(self, handle):
        self.on_memory()
        return SimpleNamespace(total=1100, used=900, free=150)


class Tests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.pin = Identity(_BOOT, 55, 66, 88)
        self.host = Proc(20400, 55, b"20400 120 41")
        self.local = Proc(41, 66, b"41")
        self.nvml = NVML(self.r.plan.gpu_uuid)

    def sample(self):
        self.r.probe.read_board = BoardReader(
            self.r.plan, self.nvml, self.local, self.host, self.pin,
            clock=self.r.tick, getpid=lambda: self.r.local_pid)
        return self.r.public()

    def test_roundtrip(self):
        self.r.cuda.uuid = str(UUID(int=11))
        result = self.sample()
        self.assertTrue(result["ok"])
        self.assertEqual(self.nvml.requested, self.r.plan.gpu_uuid)
        self.assertEqual(self.nvml.n, 2)
        self.assertEqual(result["bytes"]["pid_used"], 700)
        self.assertEqual(result["bytes"]["other_processes"], 120)
        self.assertEqual(self.host.reads, 6)

    def test_wrong_namespace_same_number(self):
        self.host.nodes["1/ns/pid"] = 66
        self.assertFalse(self.sample()["ok"])
        self.assertEqual(self.nvml.n, 0)

    def test_mapping(self):
        for chain in (b"41", b"20400 42", b"30001 41", b"", b"20400 41\nNSpid: 20400 41"):
            self.host.info["self/status"] = b"NSpid: " + chain
            self.assertFalse(self.sample()["ok"])
        self.assertEqual(self.nvml.n, 0)

    def test_host_self_inode(self):
        self.host.nodes["20400"] += 1
        self.assertFalse(self.sample()["ok"])

    def test_boot_and_time_pins(self):
        self.pin = replace(self.pin, boot_id=str(UUID(int=1000)))
        self.assertFalse(self.sample()["ok"])
        self.pin = replace(self.pin, boot_id=_BOOT)
        self.local.nodes["self/ns/time"] += 1
        self.assertFalse(self.sample()["ok"])

    def test_changed_process_during_read(self):
        self.nvml.on_memory = lambda: self.host.info.update(
            {"self/stat": self.host.info["self/stat"].replace(b"5678", b"5679")})
        self.assertFalse(self.sample()["ok"])

    def test_different_usage_and_inconsistent_values(self):
        self.nvml.on_memory = lambda: self.nvml.rows.pop()
        self.assertFalse(self.sample()["ok"])
        self.nvml.on_memory = lambda: None
        for rows in ([(41, 700)], [(20400, 701), (20400, 5)], [(20400, 999)],
                     [(20400, 2**64 - 1)], [(20400, None)]):
            self.nvml.rows = rows
            self.assertFalse(self.sample()["ok"])

    def test_physical(self):
        self.nvml.mode = (0, 1)
        self.assertFalse(self.sample()["ok"])
        self.nvml.mode = (0, 0)
        self.nvml.uuid = "GPU-" + str(UUID(int=12))
        self.assertFalse(self.sample()["ok"])

    def test_no_exception_details(self):
        def fail():
            raise OSError("private-synthetic-detail")
        self.nvml.on_memory = fail
        self.assertFalse(self.sample()["ok"])
        with self.assertRaises(Unavailable) as cm:
            self.r.probe.read_board(self.r.plan.gpu_uuid)
        self.assertEqual(str(cm.exception), "board_unavailable")
        self.assertIsNone(cm.exception.__context__)

    def test_native_keys(self):
        self.r.cuda.stats["inactive_split_bytes.all.current"] = 53
        self.r.cuda.stats["inactive_split_bytes.all.peak"] = 67
        values = self.sample()["bytes"]
        self.assertEqual((values["inactive_split"], values["inactive_split_peak"]), (53, 67))


if __name__ == "__main__":
    unittest.main()
