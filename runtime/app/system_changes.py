"""Review-only UI work: server-owned paths, scratch tests and expiring one-use diffs."""
from __future__ import annotations

import difflib
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

from fastapi import HTTPException

from knowledge.credential_guard import admit_credential_free_text

# Only non-device presentation modules with a fixed regression suite are editable.
# Every dependency is copied from the same Git tree, never from the running server.
SUITES = {
    "live_boot": ("live_boot", []),
    "live_presentation": ("live_presentation", ["experimental_setup", "planning", "run_review"]),
    "loop_chat_history": ("loop_chat_history", ["planning"]),
    "bo_posterior_surface": ("bo_posterior_surface", ["bo_visualization"]),
    "bo_visualization": ("bo_posterior_surface", ["bo_posterior_surface"]),
}
READ_ONLY = ("agents/core/guardian/module.py", "policies/guardian_gate.py", "web/static/planning.js",
             "web/templates/planning.html", "web/static/live_conversation.js")
TARGETS = {f"web/static/{name}.js": suite for name, suite in SUITES.items()}
CATALOG = [*TARGETS, *READ_ONLY]
SOURCE_INDEX = {
    "web/templates/planning.html": "Live layout and message composer. Search for conversation-text.",
    "web/static/live_conversation.js": "Browser conversation handlers and message routing.",
    "web/static/planning.js": "Live state updates and planning actions.",
    "policies/guardian_gate.py": "Guardian decisions and policy.",
}


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True,
                          timeout=5, env={"PATH": "/usr/bin:/bin", "GIT_OPTIONAL_LOCKS": "0"}).stdout


def snapshot(root: Path) -> tuple[str, bool]:
    if Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel").strip())) != root:
        raise HTTPException(409, "System requires the source checkout root.")
    return git(root, "rev-parse", "HEAD").decode().strip(), git(root, "branch", "--show-current").strip() == b"main"


def checkout(root: Path) -> str:
    commit, writable = snapshot(root)
    if not writable:
        raise HTTPException(409, "System requires the main source checkout.")
    return commit


def source(root: Path, commit: str, path: str) -> bytes:
    return git(root, "show", f"{commit}:runtime/{path}")


def snippet(root: Path, commit: str, path: str, search: str, question: str):
    if path not in CATALOG:
        raise HTTPException(422, "The requested source is outside the System catalog.")
    # The installed composer can differ from HEAD while a UI rollout is in progress.
    # Only this read-only template can use the local version. Edit diffs stay pinned.
    revision = {"source_revision": commit}
    file = root / "runtime" / path
    if path == "web/templates/planning.html" and file.resolve() == file and file.is_file():
        raw = file.read_bytes()
        revision = {"source_sha256": hashlib.sha256(raw).hexdigest()}
    else:
        raw = source(root, commit, path)
    content = raw.decode()
    if not search and path.endswith(".html"):
        # A named form control is more specific than a word in a page heading.
        identifiers = re.findall(r"[A-Za-z_][A-Za-z0-9_:-]*", question)
        search = next((f'id="{key}"' for key in identifiers if f'id="{key}"' in content), "")
    if not search and len(content) > 8500:
        terms = re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}|#[0-9a-fA-F]{6}", question.replace(Path(path).name, ""))
        for term in sorted(terms, key=len, reverse=True):
            definition = re.search(r"\b(?:function|class|def|const)\s+" + re.escape(term) + r"\b", content)
            if definition:
                search = definition.group()
                break
            if term in content and not search:
                search = term
    match = content.lower().find(search.lower()) if search else 0
    if match < 0:
        raise HTTPException(422, "No match in the selected file. Try an exact function name.")
    start = max(0, match - 2700)
    end = start + 8500
    if path.endswith(".html"):
        # Do not mix controls from adjoining forms into a single source answer.
        form = content.rfind("<form ", 0, match + 1)
        close = content.find("</form>", form) if form >= 0 else -1
        if form <= match < close:
            start, end = max(form, start), min(close + len("</form>"), end)
    excerpt = content[start:end]
    admit_credential_free_text(excerpt)
    return {**revision, "file": path, "editable": path in TARGETS, "source": excerpt,
            "line": content.count("\n", 0, start) + 1, "match": match >= 0}


def check_target(root, commit, path, original):
    target = root / "runtime" / path
    if (checkout(root) != commit or target.resolve() != target or not target.is_file()
            or target.stat().st_nlink != 1 or target.read_bytes() != original):
        raise HTTPException(409, "The checkout or file changed. Request a fresh diff.")
    return target


def isolated_test(work: Path, path: str, test: str):
    node, wrap, limit = (shutil.which(name) for name in ("node", "bwrap", "prlimit"))
    if not node or not wrap or not limit:
        raise HTTPException(503, "System tests require Node, bubblewrap and prlimit.")
    launcher = [
        wrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--cap-drop", "ALL",
        "--ro-bind", limit, "/prlimit",
        "--ro-bind", "/usr/lib", "/usr/lib", "--symlink", "usr/lib", "/lib",
        "--ro-bind", node, "/node", "--ro-bind", str(work), "/work",
        "--dev", "/dev", "--proc", "/proc", "--size", "8388608", "--tmpfs", "/tmp", "--chdir", "/work",
    ]
    if Path("/lib64").exists():
        launcher.extend(["--ro-bind", "/lib64", "/lib64"])
    launcher.extend(["--", "/prlimit", "--cpu=8", "--nproc=128", "--fsize=1048576", "--nofile=128"])
    for args in (["--check", path], ["--test", test]):
        result = subprocess.run([*launcher, "--", "/node", "--max-old-space-size=128", *args],
                                env={}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=12)
        if result.returncode:
            raise HTTPException(422, f"Isolated check failed ({args[1]}). No changes applied.")


@dataclass(frozen=True)
class Change:
    scope: tuple
    commit: str
    path: str
    original: bytes
    updated: bytes
    diff: str
    test: str
    expires: float

    @property
    def digest(self):
        return hashlib.sha256(self.diff.encode()).hexdigest()

    def presentation_only(self):
        """Compare complete files, not the model's description of the replacement.

        Scratch JavaScript can be reviewed, but Live must never install new executable
        statements into a browser that holds experiment controls.
        """
        if self.path not in {"web/static/bo_visualization.js", "web/static/bo_posterior_surface.js"}:
            return False
        pattern = rb"""(?<=["'])#[0-9a-fA-F]{6}(?=["'])|(?<=stroke-width=")[0-9](?:\.\d)?(?=")|(?<=font-size=")[12][0-9](?=")"""
        original = re.split(b"(" + pattern + b")", self.original)
        updated = re.split(b"(" + pattern + b")", self.updated)
        return (original[::2] == updated[::2]
                and all(a.startswith(b"#") == b.startswith(b"#") for a, b in zip(original[1::2], updated[1::2])))


def prepare(root: Path, scope: tuple, commit: str, path: str, before: str, after: str) -> Change:
    if path not in TARGETS:
        raise HTTPException(403, "This source is read-only.")
    original = source(root, commit, path)
    check_target(root, commit, path, original)
    text = original.decode()
    if (not isinstance(before, str) or not before.strip() or not isinstance(after, str)
            or max(len(before), len(after)) > 3000 or text.count(before) != 1 or before == after
            or re.search(r"[\x00-\x08\x0b-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", after)):
        raise HTTPException(422, "Expected a unique, exact source replacement. No changes applied.")
    admit_credential_free_text(after)
    updated = text.replace(before, after, 1)
    diff = "".join(difflib.unified_diff(text.splitlines(True), updated.splitlines(True),
                                       f"a/runtime/{path}", f"b/runtime/{path}"))
    if len(diff) > 12000 or not updated.endswith("\n"):
        raise HTTPException(422, "Request a smaller diff with a final newline.")
    suite, imports = TARGETS[path]
    test = f"tests/js/{suite}.test.cjs"
    with tempfile.TemporaryDirectory(prefix="ax4lab-review-") as tmp:
        work = Path(tmp)
        fixtures = ("agents/manipulation/frontend/live_report.js", "agents/design/frontend/live_report.js"
                    ) if suite == "live_presentation" else ()
        for name in [test, *(f"web/static/{item}.js" for item in imports), *fixtures, path]:
            dest = work / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(updated.encode() if name == path else source(root, commit, name))
        isolated_test(work, path, test)
    return Change(scope, commit, path, original, updated.encode(), diff, test, time.monotonic() + 600)


class Reviews:
    def __init__(self):
        self.pending: dict[str, Change] = {}

    def publish(self, change: Change):
        result = {"diff": change.diff, "file": change.path, "test": change.test, "base": change.commit[:10]}
        if not change.presentation_only():
            return result
        self.pending = {k: v for k, v in self.pending.items() if v.expires > time.monotonic()}
        while len(self.pending) >= 8:
            self.pending.pop(next(iter(self.pending)))
        key = secrets.token_urlsafe(32)
        self.pending[key] = change
        return {**result, "id": key, "digest": change.digest}

    def apply(self, root: Path, scope: tuple, key: str, digest: str, check_idle):
        change = self.pending.get(key)
        if (not change or change.scope != scope or change.digest != digest
                or change.expires <= time.monotonic()):
            raise HTTPException(409, "Review expired or changed. Request a fresh diff.")
        target = check_target(root, change.commit, change.path, change.original)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(change.updated)
                f.flush()
                os.fchmod(f.fileno(), target.stat().st_mode & 0o777)
                check_target(root, change.commit, change.path, change.original)
                check_idle()
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
        del self.pending[key]
        return {"applied": True, "file": change.path, "digest": digest,
                "content_sha256": hashlib.sha256(change.updated).hexdigest()}
