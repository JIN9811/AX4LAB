import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from workspaces.design.planning_archive import SEAL, write_archive


def fixture_spec():
    def sha(data):
        return hashlib.sha256(data).hexdigest()
    return {"geometry_receipt":{"artifacts":{"stl":{"sha256":sha(b"mesh")}}},
            "geometry_result":{"render_receipt":{"image_sha256":sha(b"preview")}}}


def write_files(folder, spec):
    folder.mkdir(exist_ok=True)
    (folder / "specimen.stl").write_bytes(b"mesh")
    (folder / "specimen_preview.png").write_bytes(b"preview")
    (folder / "experiment_spec.json").write_text(json.dumps(spec))


def test_racing_software_publications_share_one_archive(tmp_path):
    spec = {**fixture_spec(), SEAL: {"approval_id":"fixture-1"}}
    folder = tmp_path / "planning" / "tire"
    seen, release = Event(), Event()
    writes = []

    def render(path):
        writes.append(path)
        seen.set()
        assert release.wait(timeout=5)
        write_files(path, spec)

    def publish():
        write_archive(folder, spec, render, publication=spec[SEAL])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(publish)
        assert seen.wait(5)
        second = pool.submit(publish)
        release.set()
        first.result()
        second.result()
    assert len(writes) == 1 and set(folder.parent.iterdir()) == {folder}
    original = (folder / "experiment_spec.json").stat().st_ino
    with pytest.raises(ValueError):
        write_archive(folder, {**spec, SEAL:{"approval_id":"different"}}, render, publication={"approval_id":"different"})
    assert (folder / "experiment_spec.json").stat().st_ino == original
    with pytest.raises(ValueError):
        write_archive(folder, fixture_spec(), render)
    with pytest.raises(ValueError):
        write_archive(tmp_path / "new", spec, render)


def test_incomplete_or_corrupt_publication_is_never_promoted(tmp_path):
    folder = tmp_path / "planning" / "sample"
    seal = {"approval_id":"fixture"}
    spec = {**fixture_spec(), SEAL:seal}
    def damaged(path):
        write_files(path, spec)
        (path / "specimen.stl").write_bytes(b"changed")
    with pytest.raises(ValueError):
        write_archive(folder, spec, damaged, publication=seal)
    assert not folder.exists()
    write_archive(folder, spec, lambda path: write_files(path, spec), publication=seal)
    (folder / "specimen.stl").write_bytes(b"damaged after publication")
    with pytest.raises(ValueError):
        write_archive(folder, spec, lambda _: pytest.fail("Existing evidence was rewritten"), publication=seal)


def test_fresh_process_reuses_existing_publication(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    folder = tmp_path / "planning" / "sample"
    seal = {"approval_id":"fixture"}
    spec = {**fixture_spec(), SEAL:seal}
    write_archive(folder, spec, lambda path: write_files(path, spec), publication=seal)
    proof = folder / "experiment_spec.json"
    identity = (proof.stat().st_ino, proof.stat().st_mtime_ns)
    program = """
import json, sys
from pathlib import Path
from workspaces.design.planning_archive import SEAL, write_archive
folder = Path(sys.argv[1])
spec = json.loads((folder / "experiment_spec.json").read_text())
def forbidden(_):
    raise AssertionError("A second process must not write a published result")
write_archive(folder, spec, forbidden, publication=spec[SEAL])
"""
    subprocess.run([sys.executable, "-c", program, str(folder)], check=True, timeout=10)
    assert (proof.stat().st_ino, proof.stat().st_mtime_ns) == identity
