"""Linux teardown of one camera launcher's private process group."""

import os
from pathlib import Path
import signal
import subprocess
import time


def _live_members(leader: int) -> list[int]:
    """A child can outlive its launch shell. Zombies no longer own any devices."""
    members = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        pid = int(entry.name)
        try:
            if os.getsid(pid) != leader:
                continue
            # comm may itself contain parentheses or spaces.
            fields = (entry / "stat").read_bytes().rpartition(b")")[2].split()
        except (ProcessLookupError, FileNotFoundError):
            continue
        if len(fields) < 4:
            raise OSError("Cannot verify camera process state.")
        if int(fields[3]) == leader and fields[0] not in (b"Z", b"X", b"x"):
            members.append(pid)
    return members


def _wait_until_empty(leader: int, timeout: float) -> list[int]:
    deadline = time.monotonic() + timeout
    while members := _live_members(leader):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return members
        time.sleep(min(remaining, 0.05))
    return []


def stop_owned_group(process: subprocess.Popen, timeout: float) -> None:
    """Call under the manager lock, once a live start_new_session child is verified.

    Keep the leader unreaped until all signals have been sent. Its PID cannot
    then be reused for a different group during the grace period. Never follow
    a subprocess into another session or signal by command-line similarity.
    """
    leader = process.pid
    if (
        leader <= 1
        or leader in (os.getpid(), os.getpgrp())
        or process.returncode is not None
        or os.getsid(leader) != leader
        or os.getpgid(leader) != leader
    ):
        raise OSError("Camera launcher does not own a private process group.")
    for sig, grace in ((signal.SIGTERM, timeout), (signal.SIGKILL, max(timeout, 0.5))):
        try:
            os.killpg(leader, sig)
        except ProcessLookupError:
            pass
        survivors = _wait_until_empty(leader, grace)
        if not survivors:
            process.wait(timeout=max(timeout, 0.5))
            return
    raise OSError(f"Camera session {leader} still has live processes {survivors}.")
