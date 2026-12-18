"""Synthetic negative ABI cases. Actual mixed CUDA/host build checked separately."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_sm120_kit import audit

HEADER = """Class: ELF64
Machine: Advanced Micro Devices X86-64
[Requesting program interpreter: /lib64/ld-linux-x86-64.so.2]
(NEEDED) Shared library: [libc.so.6]
(NEEDED) Shared library: [libssl.so.3]
(NEEDED) Shared library: [libcrypto.so.3]
(GLIBC_2.9) (GLIBC_2.38) (GLIBCXX_3.4.30)
"""
CUBIN = "ELF file    1: neuro_miner.1.sm_120.cubin"


class TestKit(unittest.TestCase):
    def test_numeric_version_order_and_boundaries(self):
        row = audit("neuro_miner", HEADER + " (GLIBC_2.39) (GLIBCXX_3.4.33)", CUBIN)
        self.assertEqual((row["GLIBC"], row["GLIBCXX"], row["sm120_images"]),
                         ("2.39", "3.4.33", 1))
        self.assertNotIn("sm120_images", audit("pearl-proof-check", HEADER, ""))

    def test_future_library_and_shared_cuda_rejected(self):
        for suffix in ("(GLIBC_2.40)", "(GLIBCXX_3.4.34)", "(RUNPATH)", "(RPATH)",
                       "(NEEDED) Shared library: [libcudart.so.13]"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                audit("neuro_miner", HEADER + suffix, CUBIN)

    def test_bad_host_or_tls_rejected(self):
        for token in ("ELF64", "X86-64", "/lib64/", "libssl.so.3", "libcrypto.so.3"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                audit("neuro_miner", HEADER.replace(token, ""), CUBIN)

    def test_missing_or_mixed_gpu_code_rejected(self):
        other = CUBIN.replace("sm_120", "sm_100")
        for text in ("", "ELF file    1: neuro_miner.1.compute_120.ptx", other, CUBIN + "\n" + other):
            with self.subTest(text=text), self.assertRaises(ValueError):
                audit("neuro_miner", HEADER, text)


if __name__ == "__main__":
    unittest.main()
