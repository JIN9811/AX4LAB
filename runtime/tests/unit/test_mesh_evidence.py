"""Archival of repeated STL inputs must preserve every attempt and producer."""
import hashlib
import os
from pathlib import Path

import pytest

from orchestrator.state import OrchestratorState
from utils.agent_artifact_archive import AgentArtifactExecution


def attempt(root, *, owner="design_agent", run="same-run", cycle=0):
    state = OrchestratorState(run_id=run, experiment_id="experiment", loop_count=cycle)
    return AgentArtifactExecution(root / "runs", state, owner)


def archived(execution, file):
    execution.capture({"mesh_path": str(file)})
    item = execution.manifest["artifacts"][-1]
    assert item["status"] == "copied"
    path = execution.run_dir / item["path"]
    assert path.parent == execution.directory / "files"
    data = file.read_bytes()
    assert item["sha256"] == hashlib.sha256(data).hexdigest()
    assert item["size_bytes"] == len(data)
    assert path.read_bytes() == data
    return path


@pytest.fixture
def mesh(tmp_path):
    path = tmp_path / "artifacts" / "print.stl"
    path.parent.mkdir()
    path.write_bytes(b"mesh:123")
    return path


async def test_same_mesh_shares_only_read_only_evidence_inside_the_run(tmp_path, mesh):
    a = archived(attempt(tmp_path), mesh)
    other = mesh.with_name("specimen.STL")
    other.write_bytes(mesh.read_bytes())
    b = archived(attempt(tmp_path, owner="specimen_agent"), other)
    c = archived(attempt(tmp_path, owner="vision_agent", cycle=1), mesh)
    assert len({a, b, c}) == 3 and a.samefile(b) and b.samefile(c)
    assert a.stat().st_mode & 0o222 == 0
    assert not a.samefile(other) and not a.samefile(mesh)
    assert not a.samefile(archived(attempt(tmp_path, run="other-run"), mesh))
    mesh.write_bytes(b"changed!")
    other.unlink()
    b.unlink()
    assert a.read_bytes() == c.read_bytes() == b"mesh:123"
    assert not a.samefile(archived(attempt(tmp_path), mesh))


async def test_same_size_changed_source_and_source_aliases_are_tracked(tmp_path, mesh):
    execution = attempt(tmp_path)
    original = mesh.stat()
    first = archived(execution, mesh)
    alias = mesh.with_name("duplicate.stl")
    alias.write_bytes(mesh.read_bytes())
    archived(execution, alias)
    mesh.write_bytes(b"replaced")
    os.utime(mesh, ns=(original.st_atime_ns, original.st_mtime_ns))
    second = archived(execution, mesh)
    assert first.read_bytes() == b"mesh:123" and not first.samefile(second)
    assert len(execution.manifest["artifacts"]) == 3


async def test_repeated_mesh_in_handoff_does_not_recopy_files(tmp_path, mesh, monkeypatch):
    execution = attempt(tmp_path)
    writes = []
    original = Path.open

    def observe(self, mode="r", *args, **kwargs):
        if mode == "xb" and self.parent.name == "files":
            writes.append(self)
        return original(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observe)
    execution.capture({"evidence": [str(mesh)] * 8})
    execution.capture({"path": str(mesh)})
    assert len(execution.manifest["artifacts"]) == 1
    assert len(writes) == 1


@pytest.mark.parametrize("change", ["missing", "writable", "tampered", "symlink", "link-denied"])
async def test_untrusted_or_unavailable_archive_falls_back_to_independent_copy(tmp_path, mesh, monkeypatch, change):
    first = archived(attempt(tmp_path), mesh)
    if change == "missing":
        first.unlink()
    elif change == "writable":
        first.chmod(0o600)
    elif change == "tampered":
        original = first.stat()
        first.chmod(0o600)
        first.write_bytes(b"corrupt!")
        os.utime(first, ns=(original.st_atime_ns, original.st_mtime_ns))
        first.chmod(0o400)
    elif change == "symlink":
        first.unlink()
        first.symlink_to(mesh)
    else:
        def unsupported(*args, **kwargs):
            raise OSError("links unavailable")
        monkeypatch.setattr(os, "link", unsupported)
    second = archived(attempt(tmp_path), mesh)
    assert not second.is_symlink() and not second.samefile(mesh)
    assert not first.exists() or not second.samefile(first)
    assert list(second.parent.iterdir()) == [second]


async def test_raw_measurement_remains_an_independent_copy(tmp_path, mesh):
    raw = mesh.with_suffix(".csv")
    raw.write_bytes(mesh.read_bytes())
    a = archived(attempt(tmp_path), mesh)
    b = archived(attempt(tmp_path), raw)
    c = archived(attempt(tmp_path), raw)
    assert not a.samefile(b) and not b.samefile(c) and not b.samefile(raw)


async def test_attempt_files_symlink_cannot_redirect_a_mesh_snapshot(tmp_path, mesh):
    execution = attempt(tmp_path)
    folder = tmp_path / "outside"
    folder.mkdir()
    (execution.directory / "files").symlink_to(folder, target_is_directory=True)
    execution.capture({"path": str(mesh)})
    assert list(folder.iterdir()) == []
    assert execution.manifest["archive_status"] == "incomplete"
