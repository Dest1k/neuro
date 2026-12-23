"""Wait for the one owned client after its complete response report."""


def wait_client(proc, deadline, clock):
    """Wait for exit and reap. The caller still checks status and cleans up."""
    import os
    import select
    import subprocess

    end = min(deadline, clock() + 800_000_000)

    def left():
        ns = end - clock()
        if ns <= 0:
            raise subprocess.TimeoutExpired(proc.args, 0.8)
        return ns / 1e9

    left()
    try:
        fd = os.pidfd_open(proc.pid)
    except (AttributeError, OSError):
        # Older kernels or restricted runtimes retain the original bounded wait.
        status = proc.wait(timeout=left())
    else:
        try:
            poll = select.poll()
            poll.register(fd, select.POLLIN)
            events = poll.poll(left() * 1000)
            if not events:
                raise subprocess.TimeoutExpired(proc.args, 0.8)
            if events != [(fd, select.POLLIN)]:
                raise RuntimeError("unexpected child event")
            status = proc.wait(timeout=0)
        finally:
            os.close(fd)
    left()
    return status
