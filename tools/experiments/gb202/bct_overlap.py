# SPDX-License-Identifier: MIT
"""Overlap a read-only service check with the owner's demand check before handoff."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic_ns


def check_services_and_demand(services, demand):
    """Run only the fixed inventory in a worker. Propagate both failure paths.

    The caller retains the status request, local demand drain, guard and
    first freshness check. Later snapshots must follow a successful join.
    """
    def read_services():
        start = monotonic_ns()
        services()
        return start, monotonic_ns()

    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(read_services)
        begin = monotonic_ns()
        demand()
        end = monotonic_ns()
        start, finish = job.result()
    return dict(services_start=start, services_end=finish,
                demand_start=begin, demand_end=end, joined=monotonic_ns())
