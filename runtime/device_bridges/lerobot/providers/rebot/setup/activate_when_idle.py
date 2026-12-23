"""Finish a staged import on the first idle session. No device commands."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from install import PROVIDER, activate, active_owners, resolve_paths, stopped_containers
import rebind_containers

RUNTIME = PROVIDER / "runtime"


def synchronize(old):
    # The staged import has the historical recordings. Refresh the mutable
    # session data, including deletions in the original task index.
    previous = old / ".runtime"
    staged = RUNTIME / ".runtime"
    if not previous.is_dir() or not staged.is_dir() or staged.is_symlink() or previous.samefile(staged):
        raise ValueError("Expected distinct source and staged session directories")
    for name in ("planning", "workcell-scene", "grasp-search", "task-console", "target-gateway",
                 "warehouse", "object-tasks", "isaac-execution"):
        source = previous / name
        if not source.is_dir():
            continue
        target = staged / name
        if target.is_symlink():
            raise ValueError(f"Unexpected linked session directory {name}")
        # The destination is the unactivated replica only, never the original.
        subprocess.run(["rsync", "-a", "--no-owner", "--no-group", "--delete-delay",
                        str(source) + "/", str(target) + "/"], check=True)
    for source in previous.glob("utm-live/domain-*.json"):
        if os.access(source, os.R_OK):
            subprocess.run(["rsync", "-t", str(source), str(staged / "utm-live/") + "/"], check=True)
    subprocess.run(["rsync", "-a", str(old / "config") + "/", str(RUNTIME / "config") + "/"], check=True)


def switch(profile_path, old, image, *, apply, planning_image=rebind_containers.DEFAULT_PLANNING_IMAGE):
    profile = json.loads(profile_path.read_text())
    paths = resolve_paths(environ={"AX4LAB_REBOT_PROFILE": str(profile_path)})
    if paths.runtime_root == RUNTIME:
        return True
    if paths.runtime_root != old:
        raise ValueError("Deployment changed since staging")
    if any(active_owners().values()):
        return False
    with (paths.state_root / "planning-cli.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if any(active_owners().values()):
            return False
        pending = []
        for row in stopped_containers():
            if row["State"]["Running"]:
                return False
            mounts = {m["Destination"]:Path(m["Source"]) for m in row["Mounts"]}
            source = mounts.get("/workspace")
            if source == RUNTIME:
                continue
            if source != old:
                raise ValueError("Unrelated workspace " + row["Name"])
            name = row["Name"].lstrip("/")
            config = rebind_containers.payload(row, RUNTIME, paths.state_root, image, planning_image=planning_image)
            pending.append((name, row["Id"], config))
        if not apply:
            print(json.dumps({"pending": [n for n, _, _ in pending]}))
            return True
        synchronize(old)
        if any(active_owners().values()):
            return False
        # Preserve all old containers for rollback. Never stop a running session.
        backups = {}
        try:
            for name, cid, config in pending:
                backup = name + "-pre-ax4lab-" + str(time.time_ns())
                rebind_containers.call("POST", f"/containers/{cid}/rename?name={backup}")
                backups[name] = [backup, None]
                created = rebind_containers.call("POST", "/containers/create?name=" + name, config)
                backups[name][1] = created["Id"]
            gpu = old / ".runtime/curobo-v2"
            if gpu.is_dir():
                profile["paths"].setdefault("REBOT_CUROBO_PYTHON", str(gpu.resolve() / "bin/python"))
            result = activate(profile_path, profile, staged=True)
        except Exception:
            if json.loads(profile_path.read_text())["paths"]["REBOT_RUNTIME_ROOT"] == str(old):
                for name, (backup, created) in reversed(list(backups.items())):
                    if created:
                        rebind_containers.call("POST", f"/containers/{created}/rename?name={backup}-staged")
                    rebind_containers.call("POST", f"/containers/{backup}/rename?name={name}")
            raise
        print(json.dumps(dict(**result, containers=backups)))
        return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--from-runtime", type=Path, required=True)
    parser.add_argument("--image", default="ax4lab-manipulation:jazzy")
    parser.add_argument("--planning-image", default=rebind_containers.DEFAULT_PLANNING_IMAGE)
    parser.add_argument("--wait", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    while not switch(args.profile, args.from_runtime.resolve(), args.image, apply=args.apply,
                     planning_image=args.planning_image):
        if not args.wait:
            sys.exit("An existing robot session still owns the previous deployment")
        # The initial owner PID normally lives much longer than its auxiliary
        # processes. Sleep on its exit without polling Docker or CAN.
        time.sleep(5)
        try:
            import select
            state = resolve_paths(environ={"AX4LAB_REBOT_PROFILE": str(args.profile)}).state_root
            last = json.loads((state / "hardware-sink-status.json").read_text())
            if last.get("controller_running") and last.get("pid", 0) > 1:
                fd = os.pidfd_open(last["pid"])
                try:
                    select.select([fd], [], [], 60)
                finally:
                    os.close(fd)
        except (OSError, AttributeError, ValueError, TypeError):
            pass
