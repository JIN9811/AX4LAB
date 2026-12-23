"""Exercise drift against real Git snapshots, including patch-created untracked files."""

import deployment_audit as audit


def repository(path):
    path.mkdir()
    audit.git(path, "init", "-q")
    audit.git(path, "config", "user.name", "Regression")
    audit.git(path, "config", "user.email", "regression@example.invalid")
    return path


def commit_all(path):
    audit.git(path, "add", "-A")
    audit.git(path, "commit", "-qm", "fixture")
    return audit.revision(path, "HEAD")


def test_snapshot_detects_changes_hidden_by_identical_dirty_copies(tmp_path):
    repo = repository(tmp_path / "release")
    for name in ("config", "removed", "executable"):
        (repo / name).write_text("original")
    (repo / "link").symlink_to("config")
    reference = audit.tree(repo, commit_all(repo))
    (repo / "config").write_text("local")
    (repo / "removed").unlink()
    (repo / "untracked").write_text("new")
    (repo / "executable").chmod(0o755)
    (repo / "link").unlink()
    (repo / "link").symlink_to("untracked")
    working = audit.working_tree(repo, reference.keys() | audit.listed(repo), "sha1")
    assert audit.compare(reference, working) == {
        "missing": ["removed"], "extra": ["untracked"], "changed": ["config", "executable", "link"],
    }
    assert not any(audit.compare(working, working).values())
    assert audit.fingerprint(reference) != audit.fingerprint(working)


def test_patched_index_matches_installed_files_and_leaves_source_index_alone(tmp_path, monkeypatch):
    source = repository(tmp_path / "editable")
    package = repository(tmp_path / "packaging")
    (source / "camera.py").write_text("original\n")
    base = commit_all(source)
    monkeypatch.setattr(audit, "LEROBOT_BASE", base)
    patch_root = package / "patches"
    patch_root.mkdir()
    for name, text in zip(audit.ACTIVE_PATCHES, ("dds", "depth", "recording")):
        (source / "camera.py").write_text(f"{text}\n")
        if name == "dds":
            (source / "camera_test.py").write_text("patch-created\n")
        audit.git(source, "add", "-A")
        patch = audit.git(source, "diff", "--cached", "--binary")
        (patch_root / f"lerobot-main-{name}.patch").write_bytes(patch)
        commit_all(source)
    release = commit_all(package)
    audit.git(source, "reset", "--mixed", base)  # disposable fixture only
    index = (source / ".git/index").read_bytes()
    _, clean_hash, clean = audit.lerobot_drift(package, release, source)
    assert not any(clean.values())
    # Packaging edits outside the selected commit cannot redefine the baseline.
    (patch_root / "lerobot-main-dds.patch").write_bytes(b"invalid local edit")
    (source / "camera.py").write_text("another change\n")
    (source / "camera_test.py").unlink()
    (source / "new file.py").write_text("extra\n")
    _, dirty_hash, dirty = audit.lerobot_drift(package, release, source)
    assert dirty_hash != clean_hash
    assert dirty == {"missing": ["camera_test.py"], "extra": ["new file.py"], "changed": ["camera.py"]}
    assert (source / ".git/index").read_bytes() == index
