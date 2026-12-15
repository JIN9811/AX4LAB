"""Use shipped source and real Node suites in a throwaway checkout."""
import subprocess
from pathlib import Path
from shutil import copytree

import pytest

from app import system_changes


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    root = tmp_path_factory.mktemp("system-source")
    runtime = Path(__file__).resolve().parents[2]
    for part in ("web/static", "tests/js", "agents/design/frontend", "agents/manipulation/frontend"):
        copytree(runtime / part, root / "runtime" / part)
    for args in (["init", "-q", "-b", "main"], ["add", "runtime"],
                 ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "source"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


@pytest.mark.parametrize("target", list(system_changes.TARGETS))
def test_installed_system_targets_run_their_real_suite_without_applying(installed, target):
    commit = system_changes.checkout(installed)
    path = installed / "runtime" / target
    original = path.read_text()
    # Unique, behavior-preserving addition must not be mistaken for an installable color edit.
    fragment = next(line for line in original.splitlines() if line.strip() and original.count(line) == 1)
    proposal = system_changes.prepare(installed, ("test",), commit, target, fragment, fragment + " ")
    assert proposal.diff and not proposal.presentation_only()
    assert path.read_text() == original


def test_reviewed_bo_color_applies_once_to_an_isolated_main(installed, tmp_path):
    from fastapi import HTTPException
    root = copytree(installed, tmp_path / "checkout")
    scope = ("test-session", "test-run")
    target = "web/static/bo_visualization.js"
    path = root / "runtime" / target
    original = path.read_text()
    before = 'posteriorBand(3, "#dbeafe", 0.55)'
    after = before.replace("#dbeafe", "#dcf0ff")
    change = system_changes.prepare(root, scope, system_changes.checkout(root), target, before, after)
    reviews = system_changes.Reviews()
    review = reviews.publish(change)
    assert path.read_text() == original
    args = (root, scope, review["id"], review["digest"], lambda: None)
    assert reviews.apply(*args)["applied"]
    assert path.read_text() == original.replace(before, after)
    with pytest.raises(HTTPException) as expired:
        reviews.apply(*args)
    assert expired.value.status_code == 409
