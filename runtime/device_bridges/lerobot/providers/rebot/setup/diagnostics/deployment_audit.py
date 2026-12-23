"""Compare the release, packaging checkout and actual Rebot software without changing them."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
LEROBOT_BASE = "ca69a2068462a37f7cdcb74180927a2f863d2bf7"
ACTIVE_PATCHES = ("dds", "depth-meters", "quest-record-controls")


def git(root, *args, env=None, data=None):
    return subprocess.run(
        ["git", "-C", str(root), *args], input=data, check=True, capture_output=True,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", **(env or {})},
    ).stdout


def revision(root, ref):
    return git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def paths(raw):
    return [os.fsdecode(field) for field in raw.split(b"\0") if field]


def listed(root):
    return set(paths(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".")))


def tree(root, ref, env=None):
    entries = {}
    for row in paths(git(root, "ls-tree", "-rz", ref, env=env)):
        header, name = row.split("\t", 1)
        mode, kind, oid = header.split()
        if kind != "blob":
            raise ValueError(f"Unsupported Git entry {kind}: {name}")
        entries[name] = (mode, oid)
    return entries


def file_entry(path, hash_name):
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISDIR(info.st_mode):
        return None  # e.g. a tracked file replaced by a directory of new files
    if stat.S_ISLNK(info.st_mode):
        data = os.fsencode(os.readlink(path))
        mode = "120000"
    elif stat.S_ISREG(info.st_mode):
        data = path.read_bytes()
        mode = "100755" if info.st_mode & stat.S_IXUSR else "100644"
    else:
        raise ValueError(f"Cannot compare non-file entry: {path}")
    digest = hashlib.new(hash_name, f"blob {len(data)}\0".encode())
    digest.update(data)
    return mode, digest.hexdigest()


def working_tree(root, names, hash_name):
    result = {}
    for name in names:
        entry = file_entry(root / name, hash_name)
        if entry is not None:
            result[name] = entry
    return result


def fingerprint(entries):
    digest = hashlib.sha256()
    for path, (mode, oid) in sorted(entries.items()):
        digest.update(f"{mode} {oid} ".encode() + os.fsencode(path) + b"\0")
    return digest.hexdigest()


def compare(expected, actual):
    return {
        "missing": sorted(expected.keys() - actual.keys()),
        "extra": sorted(actual.keys() - expected.keys()),
        "changed": sorted(k for k in expected.keys() & actual.keys() if expected[k] != actual[k]),
    }


def lerobot_drift(repo, commit, source):
    # Build the published patch stack in a disposable Git object store and index.
    # The editable checkout only supplies the pinned upstream objects and local files.
    objects = git(source, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
    env = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}
    with tempfile.TemporaryDirectory() as scratch:
        git(scratch, "init", "-q")
        git(scratch, "read-tree", LEROBOT_BASE, env=env)
        for name in ACTIVE_PATCHES:
            patch = git(repo, "show", f"{commit}:patches/lerobot-main-{name}.patch")
            git(scratch, "apply", "--cached", "-", env=env, data=patch)
        patched = git(scratch, "write-tree", env=env).decode().strip()
        expected = tree(scratch, patched, env)
        changed_by_patches = paths(git(scratch, "diff", "--no-renames", "--name-only", "-z",
                                       LEROBOT_BASE, patched, "--", env=env))
    # Unchanged upstream blobs are already equal. Include untracked patch-created
    # files and all working differences, including changes committed after the pin.
    candidates = set(changed_by_patches)
    candidates.update(paths(git(source, "diff", "--no-renames", "--name-only", "-z", LEROBOT_BASE, "--")))
    candidates.update(paths(git(source, "ls-files", "-z", "--others", "--exclude-standard")))
    actual = working_tree(source, candidates, "sha1")
    changed = compare({p: expected[p] for p in candidates if p in expected}, actual)
    editable = expected.copy()
    for removed in changed["missing"]:
        del editable[removed]
    editable.update(actual)
    return patched, fingerprint(editable), changed


def binding(expected, actual, **details):
    matches = actual is not None and Path(actual).resolve() == expected.resolve()
    return {"expected": str(expected), "actual": actual, "matches": matches, **details}


def runtime_bindings(vr, source, entrypoint, container):
    resolved = str(entrypoint.resolve()) if entrypoint.is_file() else None
    cli = binding(vr / "tools/physical.py", resolved, entrypoint=str(entrypoint))
    spec = importlib.util.find_spec("lerobot")
    versions = {}
    for name in ("lerobot", "torch", "torchvision", "pyrealsense2", "numpy", "pytest"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    editable = binding(source / "src/lerobot/__init__.py", spec.origin if spec else None,
                       python=sys.executable, python_version=sys.version.split()[0], packages=versions)
    try:
        fields = '{"state":{{json .State.Status}},"image":{{json .Image}},"mounts":{{json .Mounts}}}'
        raw = subprocess.run(["docker", "inspect", "--type", "container", "--format", fields, container],
                             capture_output=True, check=True, timeout=8).stdout
        info = json.loads(raw)
        mount = next((m for m in info["mounts"] if m["Destination"] == "/workspace"), {})
        docker = binding(vr, mount.get("Source") if mount.get("Type") == "bind" else None,
                         image=info["image"], state=info["state"], container=container)
    except (OSError, subprocess.SubprocessError) as error:
        docker = binding(vr, None, container=container, error=str(error))
    return {"rebot-vr": cli, "lerobot": editable, "container_workspace": docker}


def audit(args):
    repo = REPO
    vr, source = args.vr_root.resolve(), args.lerobot_root.resolve()
    commit = revision(repo, args.revision)
    for path in (vr, source):
        if Path(os.fsdecode(git(path, "rev-parse", "--show-toplevel")).strip()).resolve() != path:
            raise ValueError(f"Expected a Git checkout root: {path}")
    published = tree(repo, commit + ":vr-moveit")
    packaging_root = repo / "vr-moveit"
    names = set(published) | listed(packaging_root) | listed(vr)
    hash_name = git(repo, "rev-parse", "--show-object-format").decode().strip()
    packaging = working_tree(packaging_root, names, hash_name)
    runtime = working_tree(vr, names, hash_name)
    patched, editable_id, lerobot = lerobot_drift(repo, commit, source)
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "revision": commit, "release_root": str(repo),
        "source_fingerprints_sha256": {
            "release_vr": fingerprint(published), "packaging_vr": fingerprint(packaging),
            "runtime_vr": fingerprint(runtime), "editable_lerobot": editable_id,
        },
        "vr_root": str(vr), "vr_head": revision(vr, "HEAD"),
        "lerobot_root": str(source), "lerobot_head": revision(source, "HEAD"),
        "lerobot_base": LEROBOT_BASE, "lerobot_patches": ACTIVE_PATCHES, "lerobot_patched_tree": patched,
        "bindings": runtime_bindings(vr, source, args.entrypoint, args.container),
        "differences": {
            "release_to_runtime_vr": compare(published, runtime),
            "release_to_packaging_vr": compare(published, packaging),
            "packaging_to_runtime_vr": compare(packaging, runtime),
            "patched_release_to_editable_lerobot": lerobot,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", "--vr-root", dest="vr_root", type=Path, default=REPO.parent / "runtime")
    parser.add_argument("--lerobot-root", type=Path, default=Path.home() / "rebot_lerobot/lerobot-main")
    parser.add_argument("--entrypoint", type=Path, default=shutil.which("rebot-vr") or Path.home() / ".local/bin/rebot-vr")
    parser.add_argument("--container", default="rebot-vr-physical")
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--json", action="store_true", help="print complete path lists and environment metadata")
    parser.add_argument("--check", action="store_true", help="exit 1 for any difference or unverified binding")
    args = parser.parse_args()
    try:
        report = audit(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = os.fsdecode(error.stderr).strip() if isinstance(error, subprocess.CalledProcessError) else ""
        print(f"audit failed: {error} {detail}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"Release {report['revision']}\nVR {report['vr_head']}\nLeRobot {report['lerobot_head']}")
        for name, target in report["bindings"].items():
            print(f"{name}: {'OK' if target['matches'] else 'CHECK'} {target['actual'] or 'unavailable'}")
        for label, diff in report["differences"].items():
            print(label, " ".join(f"{k}={len(v)}" for k, v in diff.items()))
            for kind, files in diff.items():
                if files:
                    print(f"  {kind}: " + ", ".join(files[:3]) + (" …" if len(files) > 3 else ""))
    different = any(any(diff.values()) for diff in report["differences"].values())
    return int(args.check and (different or not all(b["matches"] for b in report["bindings"].values())))


if __name__ == "__main__":
    sys.exit(main())
