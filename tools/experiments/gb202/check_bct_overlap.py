# SPDX-License-Identifier: MIT
"""Bounded local checks. No system commands, network, GPU or real service."""
import importlib.util
import statistics
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "bct_overlap", Path(__file__).with_name("bct_overlap.py")
)
overlap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlap)


class OverlapTests(unittest.TestCase):
    def test_owner_overlap_and_join(self):
        for slower in ("demand", "services"):
            with self.subTest(slower=slower):
                owner = threading.get_ident()
                workers = []
                barrier = threading.Barrier(2, timeout=2)

                def services():
                    workers.append(threading.current_thread())
                    barrier.wait()
                    if slower == "services":
                        time.sleep(0.005)

                def demand():
                    self.assertEqual(threading.get_ident(), owner)
                    barrier.wait()
                    if slower == "demand":
                        time.sleep(0.005)

                marks = overlap.check_services_and_demand(services, demand)
                self.assertEqual(len(workers), 1)
                self.assertNotEqual(workers[0].ident, owner)
                self.assertFalse(workers[0].is_alive())
                start = max(marks["services_start"], marks["demand_start"])
                end = min(marks["services_end"], marks["demand_end"])
                self.assertLess(start, end)
                self.assertGreaterEqual(marks["joined"], max(marks["services_end"], marks["demand_end"]))

    def test_failure_order_and_cleanup(self):
        for demand_fails, services_fail in [(True, False), (False, True), (True, True)]:
            with self.subTest(demand=demand_fails, services=services_fail):
                barrier = threading.Barrier(2, timeout=2)
                finished = threading.Event()
                workers = []

                def services():
                    workers.append(threading.current_thread())
                    barrier.wait()
                    try:
                        if services_fail:
                            raise TimeoutError("services")
                    finally:
                        finished.set()

                def demand():
                    barrier.wait()
                    if demand_fails:
                        raise RuntimeError("demand")

                error, reason = ((RuntimeError, "demand") if demand_fails
                                 else (TimeoutError, "services"))
                with self.assertRaisesRegex(error, reason):
                    overlap.check_services_and_demand(services, demand)
                self.assertTrue(finished.is_set())
                self.assertFalse(workers[0].is_alive())

    def test_worker_unavailable(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("start")):
            with self.assertRaisesRegex(RuntimeError, "start"):
                overlap.check_services_and_demand(self.fail, self.fail)


def compare():
    """Synthetic waits only. The two durations come from different snapshots."""
    def services():
        time.sleep(0.044984015)

    def demand():
        time.sleep(0.039371824)

    def run(parallel):
        start = time.monotonic_ns()
        if parallel:
            marks = overlap.check_services_and_demand(services, demand)
            common = min(marks["services_end"], marks["demand_end"]) - max(
                marks["services_start"], marks["demand_start"]
            )
        else:
            demand()
            services()
            common = 0
        return time.monotonic_ns() - start, max(common, 0)

    print("pair,first,serial_ns,parallel_ns,overlap_ns,saved_ns")
    saved = []
    for pair in range(16):
        order = (False, True) if pair % 2 == 0 else (True, False)
        result = {parallel: run(parallel) for parallel in order}
        serial, (parallel, common) = result[False][0], result[True]
        saved.append(serial - parallel)
        print(pair + 1, "parallel" if order[0] else "serial", serial, parallel,
              common, saved[-1], sep=",")
    print("Synthetic paired median saved (ns)", statistics.median(saved), file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1:] == ["--compare"]:
        compare()
    else:
        unittest.main()
